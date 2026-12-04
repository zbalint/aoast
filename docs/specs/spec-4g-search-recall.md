# Spec 4g: search that finds paraphrased notes (stopwords, partial matches, stemming)

## 0. Status

**LOCKED**. Context id: `aoast-accuracy-2026-12-04`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Create `src/aoast/queryterms.py`, `tests/test_queryterms.py`. Edit `src/aoast/index.py`, `src/aoast/commands.py`, `src/aoast/guide.py`,
`tests/test_index.py`, `tests/test_search.py`, `tests/test_commands.py`, `tests/test_e2e.py` (only where assertions change or the new scenario is added), `README.md`,
`docs/architecture.md`, `docs/getting-started.md`, `docs/assumptions.md`. Does not touch `repo.py`, `notes.py`, `sync.py`, `gitsync.py`, `lock.py`,
`bridge.py`, `scope.py`, `cli.py`, `maintain.py`, the template, `.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `queryterms.parse_query`, `queryterms.content_words`, `index.search`, `index.search_partial`, `commands.search_notes`, the launcher process (e2e).

## 1. Why

Measured on a scratch corpus of 163 notes (141 answerable queries written from concept briefs, 55 no-answer queries, 30 one-typo queries; event `b8444a79`):
today's search (AND of prefix words) finds 0 of 101 natural-language questions and 60% of keyword phrases (recall@5 0.170 overall), and no typo query.
It never returns a wrong note, but an agent that asks "who keeps track of local processes?" gets "No notes found." and concludes it has no memory.

Round 3 (same corpus, offline) tested remedies. Adopted rule, with the measured result (recall@5 / no-answer false-match rate / typo recall@5):

| rule | recall@5 | false match | typo recall@5 |
|---|---:|---:|---:|
| today (AND, all words) | 0.170 | 0.000 | 0.000 |
| + OR fallback, min 2 words, no stopword removal | 0.950 | 0.982 | 0.933 |
| + stopword removal, min 2 content words | 0.908 | 0.073 | 0.867 |
| **+ stopword removal, min 2, porter stemming (adopted)** | **0.957** | **0.145** | **0.900** |
| same, min ceil(n/2) | 0.879 | 0.036 | n/a |

Rejected: a bm25 score floor (does not remove false hits, they are top-scored, only drops correct lower ranks); min ceil(n/2) or higher (recall falls to 0.79 or lower);
light hand-rolled suffix folding (porter is better and needs no code); embeddings and synonyms (no dependency allowed; a separate decision).
Performance and accuracy are the priorities, so this takes the recall-best rule under a 0.20 false-match ceiling, and makes partial matches visible so an agent can tell them from exact ones.

## 2. `src/aoast/queryterms.py` (new; one responsibility: turn query text into search terms)

Move the validation and word splitting out of `index._build_match_expr` (limits, messages and `_WORD_RE` unchanged: more than `MAX_QUERY_CHARS` = 1000 characters raises
`search takes at most 1000 characters`; no word raises `search needs at least one word`; more than `MAX_QUERY_WORDS` = 20 words raises `search takes at most 20 words`).
Move the two constants `MAX_QUERY_WORDS` and `MAX_QUERY_CHARS` here (update importers) and `_WORD_RE`.

- `STOPWORDS: frozenset[str]`: exactly these 140 lowercase words:
  `a an the and or but if then than so as of to in on at for from by with about into over under after before between during without within across per via is are was were be been being am do does did doing done have has had having can could should would will shall may might must i me my we us our you your he him his she her it its they them their this that these those there here what which who whom whose when where why how not no yes all any some each every both either neither more most less least very too also just only own same other such use used using make made get got give given take taken go goes going went keep keeps kept need needs want wants like likely`.
- `parse_query(text: str) -> list[str]`: lowercase words, validated as above, in query order, duplicates kept.
- `content_words(words: Sequence[str]) -> list[str]`: the words that are not in `STOPWORDS` and are longer than one character (`_WORD_RE` splits `what's` into `what` and `s`, and a one-letter prefix term matches most notes), duplicates removed, order kept; if that leaves nothing, the distinct words of the input (a query made only of stopwords or single letters still searches, through the AND search only, see section 3).
- `distinct_stems(words: Sequence[str]) -> list[str]`: the words with every word removed that is a proper prefix of another word in the list (`net network` becomes `network`; a prefix term `net*` already matches `network`, so counting both would let one word in a note count twice).

## 3. `src/aoast/index.py`

- `SCHEMA_VERSION = 2`; the `fts` table becomes `fts5(title, tags, body, tokenize='porter unicode61', prefix='1 2 3')` and the script ends `PRAGMA user_version = 2;`.
  Existing caches rebuild through the existing version-mismatch path (the index is gitignored and derived).
- `_build_match_expr(text)` is removed. One helper `_match_expr(words: Sequence[str], joiner: str) -> str` builds `joiner.join(f'"{word}"*' for word in words)` (quoting unchanged, so no FTS5 syntax injection); `search` calls it with `" "` (AND), `search_partial` with `" OR "`.
- `search(root, text, filt) -> list[Hit]`: same signature and ordering, but the words are `content_words(parse_query(text))` (AND of prefix words, bm25 10/5/1, ties by `updated` desc then `id`).
- New `search_partial(root, text, filt) -> list[Hit]`: let `parsed = parse_query(text)`. If no word of `parsed` is outside `STOPWORDS` or longer than one character (a stopword-only or single-letter query), return `[]`. Let `words = distinct_stems(content_words(parsed))`. If `len(words) < 3` return `[]` (with fewer than 3 words the 2-word minimum equals the AND search, which already failed).
  Otherwise two steps, each its own function: `_partial_rowids(conn, words) -> list[int]` runs, for each word, `SELECT rowid FROM fts WHERE fts MATCH '"<word>"*'` (one cheap index lookup each), counts per rowid how many words match, keeps rowids with count >= 2, and when more than 1,000 qualify keeps the 1,000 with the highest counts (ties broken by lower `rowid`; `# shortcut:` comment naming the 1,000 ceiling and the trigger: raise it, or join the tag and expiry filters into the lookups, if a store passes tens of thousands of notes);
  then rank those rowids with the existing bm25 query using the OR expression restricted by `AND note.rowid IN (SELECT value FROM json_each(:ids))` (ids passed as one JSON array parameter), same tag and expiry filters, same ordering, `LIMIT :limit`, reusing `_query_rows` and `_rows_to_hits`.
  Like `search` it does not refresh the index and never reads note files.

Both functions validate `filt` through the existing helper and raise the same `AoastError`s.

## 4. `src/aoast/commands.py`, `src/aoast/guide.py`

- `search_notes`: call `index.search`; when it returns no hits call `index.search_partial`; format the partial hits with a first line
  `No exact match; partial matches (each contains at least 2 of your words):` followed by the usual hit lines and the usual `Next:` line. Exact matches keep today's text; nothing found keeps `No notes found.` and its `Next:` line.
- `guide.py`: add one new line after the `check`/sync notes paragraph (not on the aligned command-table line 11): search ignores common words and single letters, stems words, and when nothing matches all words shows notes that contain at least 2 of them under "No exact match"; phrase a query with the distinctive words of the note (names, nouns). `_format_hits` takes a `header: str | None = None` third parameter.

## 5. Tests

- `tests/test_queryterms.py` (new): caps and messages unchanged; exactly the 140 stopwords (the test holds the literal list); all-stopword and single-letter queries keep their words for the AND search; `what's the server's port` gives `server port`; duplicates removed; order kept; `distinct_stems(['net','network','run'])` is `['network','run']`.
- `tests/test_search.py` / `tests/test_index.py`: stopword-only difference still hits (`"what is the needle"` finds the `needle` note); porter (`"running"` finds `run`); no hit for the same query on an `expired` note without `--expired`; `search_partial` rules: 2 of 3 words hits, 1 of 3 does not, fewer than 3 content words returns `[]`, tag and expiry filters apply, ranking by bm25, the 1,000 cap path, the rowid list reaches SQL only as one bound JSON parameter; a stopword-only query (`what is this about`) and a single-letter-contraction query return `[]` from `search_partial` (and the note that contains only `server` does not match `what's the server's port`); with a tag filter and more than 1,000 candidates the cap keeps the highest-count rowids (the cap constant is patched small in the test); the marker line appears together with `--tag`; `PRAGMA user_version` is 2 and an old version-1 cache rebuilds; all existing assertions keep passing unless they depended on stopwords (list each change in the report).
- `tests/test_commands.py`: marker line appears only for partial hits, not for exact or empty results.
- `tests/test_e2e.py` (spec rule: a spec that changes a command adds a launcher scenario): store the notes `Rate limits are enforced by the daemon` (body: `The daemon caps how many messages an agent may send per minute.`) and `Teams are private unless visibility is granted`; search `which process enforces caps on sending rates?`, assert the marker and the first note first; search `how do I prune an apple tree in winter?`, assert `No notes found.`. Existing assertions at `tests/test_e2e.py:353-354` (`unique_arch_body` on an archived note) now pass through the fallback and still find nothing: keep them. No other existing test changes (consultant walk of `tests/test_search.py:67,111,137,172,208`).
- A **benchmark script is not added to the repo.** The accuracy bar below is judged by the tester's scratch benchmark.

Complexity: `parse_query` CC about 4, `content_words` about 3, `distinct_stems` about 3, `_partial_rowids` and the ranking step each at most 4 (hand count by the consultant: margin to the limit of 8 at least 4).

## 6. Trust boundary

Query text comes from the agent (less trusted than the owner): it only reaches SQLite as quoted FTS5 terms and one JSON parameter, never as syntax; word and character caps unchanged; the rowid list is capped at 1,000.

## 7. Out of scope

Typo tolerance beyond what stemming gives, synonyms, non-English stopwords, a score floor, changes to `recent`, `check`, `get`, the `--limit` semantics, and the CLI argument surface.

## 8. Acceptance

- `./verify` and `scripts/prepush-fast.sh` exit 0 on the committed snapshot (CodeScene sees committed code only).
- `rg -n "_build_match_expr" src tests` matches nothing; `rg -n "MAX_QUERY_WORDS|MAX_QUERY_CHARS|_WORD_RE" src tests` matches only `src/aoast/queryterms.py` and `tests/test_queryterms.py`.
- Tester reruns the round 2 benchmark through the real launcher (corpus and queries from `/tmp/aoast-accuracy-2026-12-04/`, no rewrite) and reports: recall@5 >= 0.94, recall@1 >= 0.83, no-answer false-match rate <= 0.16, typo recall@5 >= 0.87, median `search` latency not more than 20 ms above the round 2 median (137.6 ms), and that no exact-match query changed its rank-1 hit. The corpus and queries live in the tester's session `/tmp/aoast-accuracy-2026-12-04/` (private, discarded when that session ends): the architect does not reset the tester before this check, and the tester records sha256 of the query files in its report.
- Tester measures at 5,000 notes (scratch store): median of a 20-word partial query, of an exact search, and of the first index build, against `docs/architecture.md` lines 70-77 (2-word search about 3 ms, full build about 1.0 s); report the numbers and the ratio; a partial query above 50 ms or a first build above 1.5x today's is a finding.
- Tester mutation checks (scratch copy): minimum-match 2 to 1 fails a test; fallback fires for fewer than 3 content words fails a test; stopword list changed fails a test; porter tokenizer removed fails a test; marker line shown for exact matches fails a test; ids interpolated into SQL instead of bound fails or is rejected in review.
- Docs: `docs/architecture.md` states the search rule and the measured numbers (with the corpus caveat: one author, 163 notes); the README status line is unchanged; `docs/assumptions.md` lists the English-only stopword list, the single-author benchmark, and that porter stemming widens matches unevenly (`organization` also matches `organic`, `deploying` matches `deploy` but not `deployment`).

## 9. Claims

| claim | where | verified |
|---|---|---|
| `_build_match_expr` is the only place that parses queries | `src/aoast/index.py` | read |
| `search` has one caller in src | `commands.py:299` | read, `rg "search\(" src` |
| schema version mismatch triggers rebuild | `index.py` `_open_db`, test_index.py:171 | read |
| porter plus prefix queries measured 0.957 recall@5 | tester round 3 `round3.py` | probed (scratch SQLite) |
| `json_each` available in CI SQLite | CI Python 3.12 | to be verified by the developer's test on CI |
