# Spec 10: opt-in local usage logging

## 0. Status

LOCKED. Branch `develop`, main checkout. Context id `aoast-spec10-usage`. Requested by Majel (the owner's assistant) under the owner's standing authorization.

**Scope (files that may change):** new `src/aoast/usage.py`, `src/aoast/commands.py` (only `Output` and the four `Output(...)` returns of `get_note`, `search_notes` (two) and `recent_notes`), `src/aoast/cli.py`, `src/aoast/guide.py`, `tests/helpers.py`, new `tests/test_usage.py`, new `tests/test_e2e_usage.py`, `README.md`, `docs/architecture.md`, `docs/how-this-is-built.md`.

**Does not touch:** `notes.py`, `index.py`, `config.py`, `repo.py`, `scope.py`, `sync.py`, `bridge.py`, `maintain.py`, `relations.py`, `tasks.py`, `scaffold.py` and the repo template, `tests/test_e2e.py`, search ranking.

Public test seams: `usage.enable`, `usage.disable`, `usage.status`, `usage.show`, `usage.clear`, `usage.record`, `commands.search_notes`/`recent_notes`/`get_note` (their `Output.ids`), and the CLI through the launcher.

## 1. Why

Majel wants to learn how retrieval is actually used (which queries return which notes, which notes get opened) without any telemetry. The log is local, off by default, time-limited, size-bounded and never leaves the machine.

Design decisions:
- Enablement is per clone with `./aoast usage on [--days N]` (default 7, 1 to 30), not in `.aoast/config.toml`: that file is synced and would switch logging on in every clone. Capture stops by itself when the window ends.
- Storage is `.aoast/usage/`, a directory that carries its own `.gitignore` containing `*`. Git then ignores the whole directory (including that `.gitignore`), in existing repositories too, with no edit to the repository's own `.gitignore` or the init template. Bridge folders publish only `memory/` and the config file (`scope.py`), so the log is never published there either.
- A `get` event means the note was opened, not that it was useful. The log records facts (the exact query, the ordered result ids, which id was opened); it draws no conclusion.

Rejected:
- A key in `.aoast/config.toml`: synced to every clone.
- A line added to the repository's `.gitignore` or the template: edits a repository file for an opt-in feature, and misses repositories that exist already.
- A SQLite table in the index: the index is a disposable cache that is rebuilt and deleted; a log must not vanish on `check`.
- Logging every command: only retrieval (search, recent, get) matters for the stated purpose; writes carry user data and add surface.
- Titles, snippets or bodies in the log: ids are enough; no note content is copied.

## 2. `usage.py`: the module

One responsibility: the usage log. Every function has at most 4 arguments. Constants: `DEFAULT_DAYS = 7`, `MAX_DAYS = 30`, `MAX_LOG_BYTES = 1_048_576`, `TRIM_TARGET_BYTES = 786_432`, `MAX_QUERY_CHARS = 1000`, `MAX_SHOW = 50`.

Paths: `<root>/.aoast/usage/` with `state.json` (`{"until": "<UTC timestamp as timeutil.format_utc>"}`), `events.jsonl`, `.gitignore` (exactly `*\n`). The directory, `state.json` and `events.jsonl` must not be symbolic links and must be regular files/directories (same guard style as `repo._dir_state`); otherwise `AoastError("usage path must not be a symbolic link: <path>")` (for `on`, `off`, `show`, `clear`) or, from `record`, a returned warning (see below). The directory is created with mode 0o700; files get whatever mode `repo.write_bytes_atomic` and `open` give them (no permission claim is made for files; the protection is that the directory is local, git-ignored and outside bridge scope). A path that exists but is not a regular file/directory (FIFO, a directory named `state.json`) is refused like a symlink with `AoastError("usage path is not a regular file: <path>")`. `status` never raises for these: it reports `Usage logging: off (unreadable state file; run ./aoast usage off)` and `Log: unreadable`. Reads of `state.json` are bounded to 4 KiB (larger is corrupt) and open with `O_NOFOLLOW` after an `lstat` of the directory, so a symlink is never followed even on the cheap off path.

Stale temporary files: `repo.write_bytes_atomic` opens its temp file with `O_EXCL`, so one leftover `.events.jsonl.tmp` or `.state.json.tmp` would block every later trim or `usage on`. `usage.py` removes a leftover temp file of its own (inside `.aoast/usage/`, under the command lock) immediately before each atomic write, through one helper `_write_atomic(path, data)`; no change to `repo.py`.

`@dataclass(frozen=True) class UsageEvent`: `kind: str` (`search`, `recent`, `get`), `ids: tuple[str, ...]`, `query: str | None = None`, `tag: str | None = None`, `limit: int | None = None`, `expired: bool = False`, `partial: bool = False`.

### 2.1 `enable(root, days, now) -> str`
`days` is a string from the CLI (`--days` has no `type=int`, so the message below is the only rejection text, also for non-integers); it must parse as an integer from 1 to `MAX_DAYS`, else `AoastError("days must be between 1 and 30")`. Creates the directory and its `.gitignore` if missing (the `.gitignore` is rewritten if its content differs), writes `state.json` atomically (`repo.write_bytes_atomic`) with `until = now + days`. Returns `Usage logging is on until <YYYY-MM-DD HH:MM> UTC (<days> days). Log: .aoast/usage/events.jsonl\n`. Turning it on again extends or shortens the window to the new value and keeps the log.

### 2.2 `disable(root) -> str`
Deletes `state.json` if present (the log stays). Returns `Usage logging is off. The log is kept; run ./aoast usage clear to delete it.\n`; when it was already off, `Usage logging is already off.\n`.

### 2.3 `status(root, now) -> str`
Three states, one line plus the log line: `Usage logging: off`, `Usage logging: on until <YYYY-MM-DD HH:MM> UTC`, or `Usage logging: expired at <YYYY-MM-DD HH:MM> UTC (run ./aoast usage on to resume)`; then `Log: <N> events, <B> bytes` (N counts valid event lines only) (`Log: empty` when there is no file or zero events). A corrupt `state.json` (not JSON, no `until`, bad timestamp) is reported as `Usage logging: off (unreadable state file; run ./aoast usage off)` and is never an exception; `usage off` deletes it.

### 2.4 `record(root, event, now) -> str | None`
Called by the CLI after a retrieval command, inside the command lock. Returns None when logging is off, expired, or the line was written; returns a one-line warning `warning: usage log not written: <reason>` on any `OSError`, `AoastError`, `UnicodeError` or symlink/shape problem (nothing else is caught; the command still exits 0 and the result is already printed) (the command still succeeds; no silent drop, the warning goes to stderr). Off means `state.json` absent (one failed `open`, no further work), unreadable, or `until <= now`.
Line: one JSON object, compact separators, `json.dumps(..., ensure_ascii=True)` (so lone surrogates from a non-UTF-8 argv cannot raise and every control character, DEL, C1 and U+2028/2029 is escaped; the file stays ASCII). Keys in this order and nothing else, built from a per-kind key table (CodeScene: no branch per key): `search`: `t`, `cmd`, `query` (truncated to `MAX_QUERY_CHARS` characters, then `query_truncated: true` directly after it only when truncated), `tag` (null when unset), `limit`, `expired` (bool), `partial` (bool), `ids`; `recent`: `t`, `cmd`, `tag` (null when unset), `limit`, `ids`; `get`: `t`, `cmd`, `ids` (exactly the one opened full id). `ids` are full canonical ids in result order. `partial` is true whenever `search_notes` returned through its partial branch, even with zero ids (that is what the user saw). A failed retrieval (error, ambiguous prefix) records nothing. Split `record` into helpers (read state, build line, append, trim) so no function exceeds complexity 9 and the module mean stays at or below 4.
Append with `O_APPEND` and a single write. After the append, if the file is larger than `MAX_LOG_BYTES`, rewrite it atomically keeping the newest whole lines whose total is at most `TRIM_TARGET_BYTES` (the hysteresis avoids rewriting on every event).

### 2.5 `show(root, limit) -> str`
`limit` 1 to `MAX_SHOW`, default 20, else `AoastError("limit must be between 1 and 50")`. Reads at most `MAX_LOG_BYTES` from the end of the file (when it starts reading mid-file it drops everything up to the first newline, so a cut first line is never counted as unreadable), parses the newest `limit` lines, skips lines that are not valid events (not JSON, `t` failing `timeutil.parse_utc`, `cmd` not one of the three kinds, an id failing `notes.is_canonical_id`) and appends `skipped <N> unreadable lines` when any. One line per event, oldest first: `<t>  search  "<query>"  tag=<tag> limit=<n> expired partial  -> <id13> <id13> ...` (tag/limit/expired/partial parts only when set; query and tag both rendered with `json.dumps`, so a hand-edited log cannot print terminal escapes), `<t>  recent  limit=<n> tag=<tag>  -> <ids>`, `<t>  get  <id13>`. `id13` is the first 13 characters of the id. Empty or missing log: `No usage events.\n`.

### 2.6 `clear(root) -> str`
Deletes `events.jsonl` if present. Returns `Usage log cleared.\n`, or `No usage log.\n`. Does not change `state.json`.

## 3. `commands.py` and `cli.py`

- `commands.Output` gets `ids: tuple[str, ...] = ()` and `partial: bool = False` (after `warnings`). `search_notes` (two returns: exact and partial) returns the ordered hit ids (`hit.id`) and `partial=True` on the partial return; `recent_notes` returns the ordered hit ids; `get_note` returns `ids=(note.id,)`. Nothing else in `commands.py` changes; output text is byte-identical to before.
- `cli.py`: `_run_search`, `_run_recent`, `_run_get` call a small `_record_usage(root, output, event_fields)` after `_emit_output` and still inside `lock.hold`, which builds a `UsageEvent` and calls `usage.record(root, event, timeutil.utcnow())`, passing a returned warning to `_emit_warning`. The record call happens after the result was written to stdout, so a logging failure never withholds results; the exit code stays 0. `partial` and `expired` come from the command options and `Output.partial`.
- New subparser `usage` (required subcommand): `on [--days N]`, `off`, `status`, `show [--limit N]`, `clear`, dispatched through a dict like `_run_task`. All five hold the lock (`lock.hold`), do not pull and do not publish, and print the string the `usage` function returned.
- `guide.py`: one line for `usage`, worded as an owner action ("the owner may run ./aoast usage on; off by default, local only, time-limited") so agents do not switch it on and add `usage` to nothing else (it is not a syncing command; do not add it to the "sync with the remote by themselves" line).

## 4. Docs

`README.md` and `docs/architecture.md` (README also says: a query is stored as typed, so a pasted secret in a query would be in the local log; `git add -f` and `git clean -X` can reach the ignored directory; the cap can drop the oldest events inside the window): what is logged and what never is, the three events, the self-ignoring directory, the window and the size cap, that nothing leaves the machine, that a `get` means opened not useful. `docs/how-this-is-built.md`: the spec 10 line. Measured overhead goes into `docs/architecture.md` at acceptance.

## 5. Tests (synthetic notes only; no real memory data)

`tests/test_usage.py`, `tests/test_e2e_usage.py` (`tests/test_e2e.py` is past CodeScene's growth limit; same precedent as specs 8 and 9, an accepted exception to the AGENTS.md rule), helpers in `tests/helpers.py`:
- off by default: after search/recent/get with no `usage on`, `.aoast/usage/` does not exist (contract test, passes on old code).
- `on`: creates the directory, a `.gitignore` with exactly `*\n`, `state.json`; `git status --porcelain` in a git clone shows nothing for it and `git check-ignore -q .aoast/usage/events.jsonl` succeeds; a second `on` changes the window and keeps the log; `days` 0, 31 and non-integers rejected with the exact message; messages pinned.
- events: `search` records the exact query (with quotes, unicode and a newline), tag, limit, expired, partial and the ordered full ids; a zero-result search records `ids: []`; `recent` and `get` record as in 2.4; key order and omitted keys pinned; query over 1,000 characters is truncated with `query_truncated`; no title, body or snippet text appears in the file (assert with a distinctive body word).
- expiry: with `now` past `until`, `record` writes nothing and `status` says expired; `off` removes the state and keeps the log; `clear` removes the log only.
- size cap: appending past 1 MiB trims to at most 786,432 bytes of newest whole lines, no partial line, newest event present, oldest dropped.
- failure paths: a symlinked `.aoast/usage`, `events.jsonl` or `state.json` (also a FIFO or a directory in their place) is refused by `on`/`clear`/`show` with the exact message, and reported without raising by `status` and gives the `warning: usage log not written` line from `record` (command output unchanged, exit code 0); a read-only log directory gives the same warning; a corrupt `state.json` is reported by `status` and treated as off by `record`; a corrupt log line is skipped by `show` with the count.
- `show`: limit, order, line format, `No usage events.`; an id shown as 13 characters.
- hostile input: a query with lone surrogates (non-UTF-8 argv) is logged escaped and does not crash; a leftover `.events.jsonl.tmp` and `.state.json.tmp` do not stop trimming or `usage on`; an oversized (over 4 KiB) `state.json` is treated as corrupt; a hand-edited log with ESC in a tag, a bad id or a bad `t` shows no raw escape and counts as skipped; a cut first line after reading mid-file is not counted.
- the result is printed before the record call: monkeypatch `usage.record` to capture the stdout seen at call time and assert the result text is already there.
- CLI/e2e through the launcher (split into two or three scenario functions, each under 70 lines): `usage on`, search with a hit, `get` the hit, `recent`, `usage show` lists the three events in order with the same query and ids; `usage status`; `usage off`; later commands add nothing; `usage clear`. In a git clone, `git status --porcelain` stays clean throughout. In a bridge folder, the bridge push plan contains no `.aoast/usage` path.
- `Output.ids` for search (hit order, partial flag on the partial path), recent and get; output text unchanged (byte-compare against the pre-change text in the existing tests, which must still pass untouched).
- Required mutation pass (message-only and literal-pin mutants included): `on` writing the window wrong, expiry comparison `<` for `<=`, off state not honoured, query not truncated, truncation limit off by one, ids reordered, `partial` not set, `get` recording a prefix instead of the full id, cap not enforced, trim keeping a partial line, trim keeping the oldest, `.gitignore` content changed, symlink guard dropped, a write failure raising instead of warning, record called before the result is written (killed by the stdout-at-call-time test), DEFAULT_DAYS and MAX_DAYS changed, `show` order reversed, `clear` deleting the state, `off` deleting the log.

## 6. Trust boundary

The log is local data created by the owner's own opt-in. Attack paths: (a) a symlink planted at `.aoast/usage`, `events.jsonl` or `state.json` (for example from a cloned repo; `.aoast/usage` is ignored by git so only a local actor can create it) so an append or `clear` writes or deletes elsewhere: constrained by the symlink and regular-file guards in 2 (abuse-case tests in 5); (b) an unbounded query or log growth filling the disk: constrained by `MAX_QUERY_CHARS` and `MAX_LOG_BYTES` (abuse-case tests in 5); (c) a corrupt or hostile `state.json`/`events.jsonl` crashing a retrieval command or `show`: constrained, never an exception (tests in 5); (d) leaking note content or queries off the machine: there is no network call, export or sync path; the directory is git-ignored and outside bridge scope (tests in 5). Standard library only; no subprocess.

## 7. Out of scope

Logging write commands, per-note usefulness scoring, aggregate reports, export, a retention setting beyond `--days` and the size cap, hashing or redacting queries, logging in other repositories, any change to `.aoast/config.toml`, the init template or `.gitignore`.

## 8. Acceptance

1. `./verify` passes (judge: its output; baseline 400 tests).
2. `scripts/prepush-fast.sh` passes after the commit (judge: exit code; includes CodeScene `cs delta`).
3. Tester runs the section 5 mutation pass in a scratch copy and reports every mutant killed by a named test; the architect spot-checks mutants too.
4. Tester measures at 5,000 notes whole-launcher warm `search`, `recent` and `get` with logging off (state file absent) against a HEAD snapshot: at most 3% slower; with logging on at most 10% slower. Numbers go into `docs/architecture.md`.
5. Tester confirms by hand in a git clone that `git status --porcelain` is clean and `git add -A` stages nothing under `.aoast/usage`, and that a bridge push plan has no usage path.
6. Placement: tester checks that `commands.py` changed only in `Output` and the four returns, no function in `usage.py` or the new CLI code has more than 4 arguments, and the output text of search/recent/get is unchanged.
7. Sonar gate OK and zero open issues on the pushed sha (architect reads `search_sonar_issues_in_projects`).

## 9. Claims about existing code (gate step 9)

| claim | where | verified how |
|---|---|---|
| The repo's `.gitignore` template ignores only the index and the lock, so a new `.aoast/usage/` is not ignored by it | `src/aoast/template/gitignore` | read |
| Bridge/git scope is `memory/<id>.md` and `.aoast/config.toml` only | `scope.py:12-35` | read |
| `repo.write_bytes_atomic` writes via an exclusive temp file and `os.replace` | `repo.py:173-184` | read |
| `lock.hold(root)` takes an exclusive lock on `.aoast` for a command | `lock.py:42-49` | read |
| `_run_get`, `_run_search`, `_run_recent` hold the lock, pull, call `commands.*`, then `_emit_output` | `cli.py:385-410` | read |
| `commands.Output(text, warnings)` is the return type of search/recent/get | `commands.py:15-20`, `get_note` 443-486, `search_notes` 514-534, `recent_notes` to 546 | read (consultant) |
| `search_notes` has an exact return (:528) and a partial return (:530, also used when nothing matches) | `commands.py:528-530` | read (consultant) |
| `write_bytes_atomic` opens its temp file with O_EXCL and uses mode 0o644, so a stale temp blocks writes | `repo.py:14,166-184` | read (consultant) |
| `config.py` is synced state (`.aoast/config.toml` is in scope) | `scope.py:8,30` | read |
| `tests/test_e2e.py` is 696 lines | spec 8 claim table | read |

## 10. Lock record

Baseline at lock (HEAD 2015a9e plus the spec 9 code at fc07caa): `./verify` passes, 400 tests. Scratch files go in the gitignored `.tmp/`. Consultant pre-lock review done (3 high, 9 medium, 6 low findings, all dispositioned in this text: stale O_EXCL temp file, no file-mode claim, `ensure_ascii=True`, fixed key sets, `partial` semantics, `--days` parsing, anchors, four returns, killable ordering mutant, bounded O_NOFOLLOW state read, mid-file read, hostile log rendering, non-regular files, valid-event count, guide wording, README notes, CodeScene split). Git behavior of a self-ignoring `.aoast/usage/.gitignore` with `*` verified by the consultant in a scratch repo (ignored including itself; `git add -A` stages nothing; `add -f` and `clean -X` still reach it). Client defaults sent to Majel (m_12146, no objection received at lock).

## Amendment 1 (architect, after the tester pass)

Decisions that govern where they differ from sections 2 and 5:
1. `show` slices the newest `limit` raw lines (blank lines included) before parsing; the `skipped <N> unreadable lines` count covers only that window. A blank line is an unreadable line.
2. The path guard of section 2 (symlink and non-regular checks over the directory, `state.json` and `events.jsonl`) runs at the entry of all four of `on`, `off`, `show` and `clear`; `record` still returns a warning and `status` still reports without raising.
3. A trim failure after a successful append returns `warning: usage log not trimmed: <reason>` (the event is written); an append failure keeps `warning: usage log not written: <reason>`.
4. `record` no longer catches `UnicodeError` (unreachable with `ensure_ascii=True`), and `show` has no separate empty-output branch (unreachable); both would be dead code.
5. `search` itself refuses a query over 1,000 characters (`queryterms`), so the log's 1,000-character truncation and `query_truncated` key are a defensive bound on `usage.record`, tested directly, not reachable through the launcher; the docs say so.
