# Spec 4d: index, `search`, `recent`, backlinks, duplicate-title warning

## 0. Status

**LOCKED** (amendment 1: one listing per command, backlinks in SQL, atomic schema, test gaps). Context id: `aoast-search-2026-12-03`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Create `src/aoast/index.py`, `tests/test_index.py`, `tests/test_search.py`. Edit `src/aoast/cli.py`,
`src/aoast/commands.py`, `src/aoast/guide.py`, `tests/test_e2e.py`, `tests/test_commands.py`, `tests/test_cli.py` and `tests/test_cli_sync.py` (only where
existing assertions change), `tests/helpers.py` (only if a shared helper is needed), `README.md`, `docs/architecture.md`,
`docs/getting-started.md`, `docs/how-this-is-built.md`. Does not touch `repo.py` (reuse is through its public `list_note_ids` and `load_note`), `lock.py`, `sync.py`, `gitsync.py`, `notes.py`,
`config.py`, `timeutil.py`, `scaffold.py`, the template, `.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `index.refresh`, `index.search`, `index.recent`, `index.backlinks`, `index.same_title`, `commands.search_notes`, `commands.recent_notes`, `cli.main`, and the
launcher process (e2e).

## 1. Why

Notes can be stored and read by id but not found. An agent that cannot find what it wrote has no memory. Architecture
(`docs/architecture.md`, "Notes and search") fixes the design: a gitignored SQLite FTS5 cache, BM25 with title and tags above
body, rebuilt when missing or stale, default limits 5 and 10, snippets of about 160 characters, expired notes hidden,
backlinks and the duplicate-title warning waiting for the index. Rejected: embeddings (no dependency allowed, architecture
non-goal); scanning all files per query (fails the 5,000-note budget below); trusting raw FTS5 query syntax from the agent
(syntax errors and operator injection, see section 4); a table per tag (a `tag` table is enough).

## 2. `src/aoast/index.py` (new; one responsibility: the cache and its queries)

Constants: `INDEX_PATH = ".aoast/index.db"`, `SCHEMA_VERSION = 1` (stored with `PRAGMA user_version`), `MAX_LIMIT = 50`,
`MAX_QUERY_WORDS = 20`, `MAX_QUERY_CHARS = 1000`, `SNIPPET_CHARS = 160`, `SAME_TITLE_MAX = 3`.

Schema (created in one transaction, `BEGIN` .. `COMMIT` inside the script, with `rollback()` when it fails, so a failure leaves no table and `user_version` 0): `listed(id TEXT PRIMARY KEY, compact TEXT NOT NULL)` (every id that `repo.list_note_ids` returned at the last refresh, readable or not; `compact` is the id without hyphens, indexed), `note(id TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, title TEXT, title_key TEXT,
tags TEXT, updated TEXT, expiry TEXT)`, `tag(note_id TEXT, tag TEXT)` indexed on `tag`, `link(src TEXT, target TEXT)`
indexed on `target` (`target` = link text with hyphens removed), and `fts` = `fts5(title, tags, body, prefix='1 2 3')` whose
`rowid` equals `note.rowid`. `updated` and `expiry` are the stored `YYYY-MM-DDTHH:MM:SSZ` strings, so string order is time order.
A note is identified by `id`; its file is `memory/<id>.md`.

Data types: `Filter` (frozen dataclass: `limit: int`, `tag: str | None`, `include_expired: bool`, `now: datetime`) and `Hit`
(frozen dataclass: `id`, `short`, `title`, `tags: tuple[str, ...]`, `updated: str`, `snippet: str`). A `Hit` is final, cleaned data:
`title` went through `sync.clean_reason` at index time (every Cc, Zl, Zp character becomes a space, at most 300 characters; a title
longer than 120 characters can only come from the remote), `short` is `notes.short_id` computed over the `listed` table
(all listed files, readable or not, so a short id never disagrees with what `get` resolves; the query functions never touch the filesystem), and `snippet` is cleaned and clipped
(below). Functions (queries never refresh; the caller refreshes once per command):

- `refresh(root: Path) -> list[str]`: bring the cache in line with `memory/` and return warnings. Steps: validate the index
  files first (any of `index.db`, `index.db-journal`, `-wal`, `-shm` that exists and is not a regular file, including a symlink,
  is unlinked, so a symlink planted by a peer never lets `sqlite3.connect` write outside `.aoast`); connect; read `user_version`;
  on a mismatch or on a fresh file (0) create the schema, which with the empty `note` table makes the next steps a full
  build. List `repo.list_note_ids(root)` once per command (the only listing; it also refreshes the `listed` table by deleting vanished and inserting new ids; it already ignores, silently, anything that is not a regular `.md` file with a
  canonical id name: FIFOs, symlinks, odd names), `os.lstat` each `memory/<id>.md` for `(size, st_mtime_ns)` (a
  `FileNotFoundError` means the note vanished: skip it), compare with the `note` rows, delete rows of notes no longer listed,
  and for new or changed notes call `repo.load_note(root, id)`. A listed note that fails `load_note` (over the size cap, bad
  UTF-8, bad front matter, id mismatch, unreadable) is not indexed, any old row for it is deleted, and it yields one warning
  `warning: skipped unreadable note <id> (<sync.clean_reason of the error>)`; because it is not indexed it is re-parsed and
  re-warned on every command until fixed. Update rule for a changed note: delete the `fts` row by the old rowid, then the
  `note`, `tag`, `link` rows, then insert `note` (letting SQLite assign the rowid), then insert `fts` with that same rowid
  (never `INSERT OR REPLACE`, which would orphan the `fts` row). The whole refresh is one transaction. Rebuild-from-scratch
  (close the connection, remove the four files, create again, one full build) happens only when SQLite reports corruption or
  not-a-database (`sqlite3.DatabaseError.sqlite_errorcode` is `SQLITE_CORRUPT` 11 or `SQLITE_NOTADB` 26) or `user_version`
  is neither 0 nor `SCHEMA_VERSION`; an `OperationalError` `no such module: fts5` (raise `AoastError("search index failed: this Python's SQLite has no FTS5")` at once, no rebuild; unit test monkeypatches the schema creation), any other `sqlite3.Error` (locked, read-only, disk full) and any failure after the one
  rebuild raise `AoastError("search index failed: <reason>")` without deleting anything. Only notes directly in `memory/` are
  indexed (never `memory/archive/`).
- `search(root, text: str, filt: Filter) -> list[Hit]`: validate `filt` through one shared helper (`limit` 1..`MAX_LIMIT` else
  `AoastError("limit must be between 1 and 50")`; `tag` is `None` or matches `[a-z0-9-]{1,40}` else `AoastError`). `text` longer
  than `MAX_QUERY_CHARS` -> `AoastError("search takes at most 1000 characters")`. Words are `re.findall(r"[^\W_]+", text.lower())`
  (underscore separates words, matching the FTS tokenizer); none -> `AoastError("search needs at least one word")`; more than
  `MAX_QUERY_WORDS` -> `AoastError("search takes at most 20 words")`. The match string is `" ".join(f'"{w}"*' for w in words)`
  (every word quoted and prefix-matched, all required). Order: `bm25(fts, 10.0, 5.0, 1.0)` ascending, then `updated` descending,
  then `id`. The tag filter goes through the `tag` table; expired notes (`expiry IS NOT NULL AND expiry <= now`, `now`
  formatted like the stored strings) are excluded unless `filt.include_expired`. Snippet: `snippet(fts, 2, '', '', '...', 32)`
  (with no body match SQLite returns the start of the body), whitespace runs (so every Cc, Zl, Zp character as well) collapsed
  to one space, clipped to `SNIPPET_CHARS` (157 characters plus `...` when longer).
- `recent(root, filt: Filter) -> list[Hit]`: `updated` descending then `id` descending; the snippet is the body cleaned and
  clipped the same way.
- `backlinks(root, note_id: str) -> list[Hit]`: entirely in SQL, no per-source Python loop and no body fetch. A prefix `P` (the hyphen-free
  `note_id` cut to a length 8..32) resolves to `note_id` exactly when it is in the `listed` table as a prefix of no other id
  (`compact >= P AND compact < P || 'g'` counts one row, using the index); `SELECT DISTINCT` the sources whose `link.target` is one
  of those resolving prefixes (ambiguous or missing targets never produce a backlink; same id set that `get`'s `links:` lines use),
  excluding self-links; expired sources are included; ordered like `recent`. Hits from `backlinks` carry an empty `snippet`.
- `same_title(root, title: str) -> list[Hit]`: notes (expired included) whose `title_key` equals the key of `title`, at most
  `SAME_TITLE_MAX`, ordered like `recent`. The key is `unicodedata.normalize("NFKC", title).casefold()` with whitespace runs
  collapsed to one space and stripped; it is computed in `index.py`.

All SQL uses parameters; the match string is the only dynamic text and is built only from `[^\W_]+` tokens, so it carries no
quote, operator, or column filter. The index is a cache: deleting it never loses information.

## 3. `commands.py`, `cli.py`, `guide.py`

- One frozen dataclass `Output(text: str, warnings: tuple[str, ...])` in `commands.py` is the return type of `search_notes`,
  `recent_notes` and `get_note` (its return type changes from `str`; existing tests change accordingly), and
  `StoreResult.warnings` gains the duplicate-title warnings. A command calls `index.refresh(root)` exactly once and puts the
  refresh warnings (skipped unreadable notes) first in `warnings`; `get` prints them too.
- Output of one hit: `<short>  <title>  [<tag>, <tag>]  <YYYY-MM-DD of updated>` (brackets and the two spaces before them omitted
  with no tags) then, on the next line, four spaces and the snippet (omitted when empty). After the hits, one line
  `Next: ./aoast get <short of the first hit>`. No hits: `No notes found.` then `Next: ./aoast recent` for `search`, or
  `Next: ./aoast store "<title>" --body <text>` for `recent`. Formatting lives in `commands.py`.
- `cli`: `search <query> [--limit N] [--tag TAG] [--expired]` (`query` is one positional string, so the agent quotes it; a
  query starting with `-` needs `--`), `recent [--limit N] [--tag TAG]`; defaults 5 and 10; `--limit` is an int. Both run
  under `lock.hold` and `sync.pull` first (warning to stderr), like `get`; command output to stdout, warnings to stderr.
  An empty or whitespace-only query reaches the index and exits 1 with `error:`.
- `get`: after the `links:` lines add `linked from: <short> <title>` per backlink (at most 10, then `linked from: and N more`).
  Index failure -> warning `warning: backlinks unavailable (<reason>)` on stderr and `get` still succeeds.
- `store`: after validation and before writing, `index.refresh` then `index.same_title`; each match yields
  `warning: a note titled "<existing title>" already exists: <short>` on stderr in the existing warning position (with the
  link warnings, after `Stored`). An index failure yields `warning: duplicate-title check skipped (<reason>)` and the store
  proceeds. The new note is not in the index yet, so it never matches itself.
- `guide.py`: replace the line "Search, edit and archive are not available in this version." with lines for `search`
  and `recent`, and "Edit and archive are not available in this version."

## 4. Trust boundaries

Untrusted: the query text and tag from the agent; note files pulled from the remote (another agent or a compromised peer can
push any file into `memory/`). Paths and dispositions:
1. Query text reaching FTS5 syntax: constrained (only `[^\W_]+` tokens, each quoted, at most 20 words and 1,000 characters); abuse test: queries
   `"`, `a OR b`, `title:x`, `NEAR(a b)`, `*`, `_`, `foo_bar`, a 1,001-character query, a 21-word query, and (unit test only, argv cannot carry it) a NUL character behave as plain words or a clear `AoastError`, never a raw `sqlite3` error.
2. SQL injection through title, tags, link text, query, tag: removed (parameters only); abuse test: a note titled `x'); DROP TABLE note;--` is stored, indexed, found, and the index stays intact.
3. A hostile note file: FIFOs, symlinks and names that are not ids are ignored silently by `repo.list_note_ids`; an oversized or
   malformed listed note is skipped with the `skipped unreadable note` warning and never aborts the command; abuse test per kind (the first group asserts no warning and no hit, the second the warning).
4. The index file: gitignored but a peer can still commit `.aoast/index.db` or a symlink at that path with `git add -f`. Constrained: before
   connecting, `refresh` unlinks any of the four index paths that is not a regular file; corruption (SQLite codes 11 and 26) triggers one
   rebuild. `.aoast` itself being a symlink is refused by `lock.hold` (`O_NOFOLLOW`), which every command takes before `refresh`. Abuse tests: `index.db` as a symlink to a not-yet-existing path outside the repo, after `search` that target does not exist; random bytes in `index.db` -> rebuild and normal results; a read-only file or locked database raises the `search index failed` error and the database is not deleted.
5. Output injection: tags are validated, but titles are not validated by the note parser (a pulled note can carry any title), so titles are cleaned at index time with `sync.clean_reason` and snippets by the whitespace collapse (Cc, Zl, Zp become spaces); abuse tests: a pulled note whose title contains ESC and CR, and whose body contains ANSI escapes and newlines, yields no ESC or CR byte anywhere in the output of `search`, `recent`, `get` (`linked from:`) and the duplicate-title warning.
6. Resource bounds: limit 1..50, 20 words, 1,000 query characters, result text capped by limit times about 450 characters (300-character title, 160-character snippet, tags).

## 5. Performance (top priority, measured, not assumed)

Budgets, measured by the tester on 5,000 generated notes (about 1 KB body each, 8 tags), scratch only, Python 3.14 here:
cold full build under 5 s; refresh with nothing changed under 150 ms; the in-process query (`search`/`recent`/`backlinks`/`same_title`, typical two-word or
full-word queries; with the single listing per command they touch no files) under 50 ms warm, and `backlinks` of a note linked from 4,999
notes under 100 ms; one adversarial short-prefix query (`w`, one letter against a vocabulary where most words share
it) is measured and reported but has no budget. `prefix='1 2 3'` is in the schema for that reason (the consultant measured 220 ms
without it and 13 ms with it at 5,000 notes). `search` and `recent` end to end through the launcher (lock, fetch with no
change, refresh, query) are dominated by `git fetch` and are reported separately. If a budget is missed, the tester reports the numbers; the architect decides (no silent
relaxation). Numbers go into `docs/architecture.md` ("measured at 5,000 notes: ...") only as the tester's reported values.

## 6. Out of scope

`edit`, `archive`, `check`, archived-note handling beyond ignoring `memory/archive/`, a different meaning for `--expired` (it only includes expired notes in `search`), `upgrade`, ranking tuning, stemming, embeddings, `--json` output, a forced rebuild command (4e `check`), changing note
or lock or sync modules.

## 7. Acceptance

1. `env -u PYTHONPATH ./verify` exits 0; new unit tests cover every rule above: BM25 order (title beats tag beats body, using at least 10 non-matching filler notes, because FTS5 gives a term present in half the rows or more a weight near zero and every score becomes 0; a title-versus-body test alone does not kill a 1/1/1 weights mutant), prefix and
   multi-word AND, tag filter, expired hidden and shown, limits and their errors, snippet clipping, one-line snippet, stale
   detection (touch, edit, delete, add; mtime changes use `os.utime`, never a sleep), unreadable note skipped with the warning, corrupt and wrong-version database rebuilt,
   backlinks (exact, ambiguous, missing, self, archived ignored), duplicate title (case, NFKC, spacing), index failure degrading
   `get` and `store`, each abuse case of section 4.
2. e2e (`tests/test_e2e.py`, through the launcher): clone B finds clone A's note by `search` and sees it in `recent` after the
   command pulls; `get` shows `linked from:`; a second note with the same title prints the duplicate warning on stderr and still stores; offline `search` exits 0 with the
   sync warning and still returns local results; deleting `.aoast/index.db` then `search` still works; `search ""` exits 1 with `error:`; a pulled note with an ESC in its title prints no ESC byte.
3. Coverage of `index.py` is 100% (`coverage run -m pytest tests/ && coverage report -m`).
4. CodeScene limits hold (`cs check` 10.00 on changed source files; complexity at most 8, at most 4 parameters, ruff C901 at 6 passes).
5. Tester mutation pass (scratch copy): wrong bm25 weights, prefix `*` removed, AND turned into OR, expired filter removed, tag filter removed, backlink resolve check removed, title key without NFKC/casefold, stale detection ignoring size, stale detection ignoring mtime, deleted rows not removed, snippet clip removed, control-character collapse removed, wrong-version database accepted, limit bound removed, `sync.pull` removed from `search`, `prefix='1 2 3'` removed (only the performance measurement can show it; the tester confirms), the symlink-unlink removed, `INSERT OR REPLACE` instead of delete-then-insert, rebuild on any `sqlite3.Error`, title cleaning removed, shorts computed over indexed ids only. Each is killed by a named test.
6. Performance section measured and reported by the tester.
7. Amendment 1 additions: (a) a test injects a failing statement in the schema script and shows no table remains and a retry succeeds;
   (b) a test makes `refresh` fail midway and shows the cache holds no partial rows (single transaction); (c) tests that kill these
   survivors: tag matched as a prefix (note tag `abc`, filter `ab` finds nothing), result limit off by one (exactly `limit` hits), `same_title`
   cap (four equal titles give three), `INSERT OR REPLACE` without delete-first (after an edit the old text is no longer found), refresh in autocommit;
   (d) the operator-injection test asserts exact plain-word results, not only the result type; (e) durable tests for oversized query input and for no ESC
   or CR byte in `recent`, `get` (`linked from:`) and the duplicate-title warning; (f) the query functions open no note file (a test removes `memory/`
   after `refresh` and queries still work); (g) the tester repeats the section 5 measurement; the architecture page quotes only the tester's values.
8. `rg -n "sqlite3" src` matches only `index.py` (and `errors`/typing imports, none expected).
