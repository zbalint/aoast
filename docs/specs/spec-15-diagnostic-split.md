# Spec 15: diagnostic retrieval split

## 0. Status

LOCKED. It extends spec 12 (§2.2 classes, §3 runner); nothing there is removed.

**Scope.** Branch `develop`, main checkout, context `aoast-retrieval-holdout2`. New:
`scripts/retrieval_bench/diagnostic.py`, `benchmarks/retrieval/diagnostic-notes.json`,
`benchmarks/retrieval/diagnostic.json`, `tests/test_retrieval_bench_diagnostic.py`. Edited:
`scripts/retrieval_bench/__main__.py`, `scripts/retrieval_bench/data.py` (`load_corpus` only),
`benchmarks/retrieval/manifest.json`, `tests/test_retrieval_bench.py` (manifest test only),
`tests/retrieval_bench_fixtures.py`, `docs/retrieval-benchmark.md`. Does not touch: `src/`,
`corpus.json`, `tuning.json`, `holdout.json`. Public test seams: `diagnostic` functions and
`__main__.main`.

## 1. Why

Holdout 1 has been seen in aggregate and has 6 queries per class. Before any ranking idea, we want to
know how the current ranking does on paraphrases, current/history questions and questions with no
answer. This is a **diagnostic** set, not an acceptance holdout: a later ranking change needs its own
fresh holdout, written and frozen before implementation.

Rejected: adding notes to `corpus.json` (it would shift every earlier number); near-miss queries
chosen by shared words (partial search returns any note sharing two stems, so the result would be
fixed by construction); reporting why a note was missed (the runner sees only returned ids).

## 2. Extra notes (`diagnostic-notes.json`)

Each entry has the shape and per-entry rules of `corpus.json` (spec 12 §2.1); its corpus-wide minimums
(150 notes, 4 project tags, chains, expired notes) do not apply. 16 notes forming 8 pairs about 8
subjects no `corpus.json` note covers, keyed `<subject>-now` (the current operational note) and
`<subject>-earlier` (a dated planning or history note): no `superseded_by`, `expiry` or `archived`, written like the existing pairs, all content invented. Keys and titles are unique
across both files. They are loaded only for `--split diagnostic`, so other splits are unchanged.

`data.load_corpus(path, *extra: Path)` loads the files in order as one corpus: uniqueness and
supersession targets are checked, after all keys are read, across all of them in either direction; an
entry error names the file and the index inside it, a file error (oversize, malformed) the file; the
note limit applies to the total.

## 3. Queries (`diagnostic.json`)

The shape of spec 12 §2.2 without `include_expired`; gold keys from either notes file. Exactly 20
each of `paraphrase`, `current`, `history`, `no-answer`. `current` and `history` each hold exactly one
query per new pair (8, all gold in `diagnostic-notes.json`) and 12 on 12 different current/earlier
pairs of `corpus.json`, so no two queries of a class share a grade-2 key. For a new pair, `current`
grades `-now` 2 and `-earlier` 1; `history` the reverse. Every `family` is unique in the file.
Queries are written as a person would ask them, never chosen by shared words.

Class meanings: `paraphrase` same meaning, mostly other words; `current` a broad query with current
intent; `history` a broad query for the earlier plan or past state; `no-answer` nothing in either file
answers it, `gold` is `{}`. Grades: 2 = the answer, 1 = useful secondary context. Gold lists every
relevant note that a default search can show (not expired, not archived), at most 5.

**Order and blindness.**
1. The developer delivers code, tests and `diagnostic-notes.json`.
2. Labeller A (tester) writes the queries and gold from the two notes files, this spec and spec 12
   §2.2, then runs the committed-data tests (indexes only) and repairs collisions in its own file.
3. Labeller B (another model) gets the query texts in shuffled order under opaque ids, the two notes
   files, and the class meanings and grades above; no classes, families or A's gold. It marks gold.
4. A script lists the queries whose grade-2 set or grade-1 set differ, and their count. The
   consultant, who never tunes ranking, settles each from the notes alone.
5. A applies the decisions, reruns the data tests, and writes the file's hash into `manifest.json`.
   No search runs on the file before that.
No labeller opens `tuning.json`, `holdout.json` or ranking code, or runs a search or benchmark. The
architect and whoever later tunes ranking do not read the queries. The disagreement count is recorded
in `docs/retrieval-benchmark.md`.

## 4. `diagnostic.py` and `__main__.py`

`--split` accepts `diagnostic`. It loads `corpus.json` plus `diagnostic-notes.json` and
`diagnostic.json` from `--data`, and both notes files appear in `sha256`. The payload gains
`"diagnostic"`, a list of rows, only for this split; other splits print byte-identical output to
before.

Row: `{"class", "pairs", "overlap", "queries", "rank1", "rank2_5", "absent", "grade1_returned",
"grade1_total", "returned_any"}`, one per non-empty (class, pairs, overlap), ordered by the class
order in §3, then pairs (`corpus`, `new`), then overlap (`0-1`, `2+`). All values after `overlap` are
counts. A `no-answer` row has `rank1`, `rank2_5`, `absent` and both grade-1 counts 0.

For this split, a query of any other class is rejected by index before any search. The per-class
quotas are checked only by the committed-data tests, so fixtures can be small. The usage line names the
new split.

- `pairs`: `new` when every gold key is in `diagnostic-notes.json`, else `corpus`; `-` for no-answer.
- `overlap`: `0-1` or `2+`, the largest number of the query's distinct content-word stems that match
  one grade-2 note; `-` for no-answer. Stems are `queryterms.distinct_stems(queryterms.content_words(
  queryterms.parse_query(text)))`; a stem matches a note when the FTS5 query `"stem"*` matches its
  title, tags or body in an in-memory table with `tokenize='porter unicode61', prefix='1 2 3'`, the
  settings of the tool's index, with title, tags and body filled as `index.py:356-378` fills them.
Each stem returned counts once, as the tool counts it, even if two reduce to one Porter token.
- `rank1`, `rank2_5`, `absent`: position of the first grade-2 note among the returned ids.
- `grade1_returned` / `grade1_total`: grade-1 gold keys returned / listed.
- `returned_any`: no-answer queries with at least one result (0 in other rows).

The plain-text output prints the same rows as a table after the existing one.

## 5. Investigation triggers

Stated in `docs/retrieval-benchmark.md`, not enforced by code. Over the answerable rows only (60 queries): 11 or
more at `rank2_5` is a reason to investigate reranking; 11 or more `absent` is a reason to
investigate retrieval of that kind (note writing or another method). Both can apply. They are not
proof and oblige no change. Counts are reported by class and pairs. Synthetic class sizes say nothing
about how often a failure happens in real use.

## 6. Out of scope

Any change under `src/`, ranking, stopwords, the other query files, latency baselines for this split,
private mode, thresholds in `./verify`.

## 7. Acceptance

- `./verify` and `scripts/prepush-fast.sh` pass; `cs review` 10.0 on each changed or new Python file.
- Tests: `load_corpus` with two files (duplicate key, duplicate title, bad index attribution, total
  limit); a hand-built fixture whose rows are known exactly, covering each rank bucket, both overlap
  values including a porter-stemmed match, `new` against `corpus`, and `returned_any`; two runs print
  identical JSON; a tuning run has no `diagnostic` key.
- Committed data: the §2 pair keys; §3's per-class counts, one query per new pair with those grades,
  distinct grade-2 keys within `current` and `history`, no `include_expired`; families and normalized texts
  disjoint from `tuning.json` and `holdout.json` and unique within the file (failures name indexes
  only); the manifest lists exactly the five files with matching hashes. Before step 5 of §3 the
  tests that need `diagnostic.json`, and the manifest test, are expected to fail and are the only
  failures.
- Cross-file supersession is tested forward and backward. No `tests/test_e2e.py` scenario: this adds no
  `aoast` command.
- `--split tuning --json` and `--split holdout --json` are byte-identical to the same commands at
  `d498da9`.
- The architect runs `--split diagnostic` after the freeze and records the rows and counts in
  `docs/retrieval-benchmark.md`, with no query text.

## 8. Claims about existing code

| claim | where | verified |
|---|---|---|
| partial candidates are notes matching `"word"*` for 2 or more stems of a query with 3 or more (then filtered, capped, top five) | `src/aoast/index.py:31-32,615-650` | read |
| the index uses `tokenize='porter unicode61', prefix='1 2 3'` | `src/aoast/index.py:73` | read |
| `load_corpus(path)` checks keys, titles and supersession targets per file | `scripts/retrieval_bench/data.py` `load_corpus` | read |
| `--split` is limited to `tuning` and `holdout` | `scripts/retrieval_bench/__main__.py` `_validate_args` | read |
| the manifest test requires exactly `EXPECTED_FILES` | `tests/test_retrieval_bench.py:42-49`, `tests/retrieval_bench_fixtures.py:13` | read |

## Amendment 1 (2026-12-31): labeller files live in scratch

A tester role makes no durable test data. Steps 2 and 5 of §3 change: labeller A writes
`.tmp/spec15-labels/diagnostic.json` and runs the data tests in a scratch copy of the tree under
`.tmp/spec15-labels/` with the file placed there. After step 4, A applies the decisions to its
scratch file. The architect then copies it byte for byte to `benchmarks/retrieval/diagnostic.json`
without reading it, adds its SHA-256 to `manifest.json`, and runs the data tests. No search runs
before that. Everything else is unchanged.

## Amendment 2 (2026-12-31): loader helpers

§0 limits `data.py` edits to `load_corpus`. Multi-file loading also adds `load_corpus_groups` and
a per-file helper in `data.py`, which `load_corpus` delegates to, so the CLI can take the new-pair
keys from the second file without parsing it twice. Everything else is unchanged.
