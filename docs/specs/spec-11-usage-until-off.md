# Spec 11: usage logging until turned off, no trimming

## 0. Status

LOCKED. Branch `develop`, main checkout. Context id `aoast-spec11-usage-retention`.

**Scope (files that may change):** `src/aoast/usage.py`, `src/aoast/cli.py` (only `_add_usage_parser`), `src/aoast/guide.py` (only the `usage` line), `tests/test_usage.py`, `tests/test_e2e_usage.py`, `README.md`, `docs/architecture.md`, `docs/how-this-is-built.md`.

**Does not touch:** every other file under `src/aoast/` (including `commands.py`, `repo.py`, `index.py`, `queryterms.py`), the init template, `tests/test_e2e.py`, `tests/helpers.py`, earlier specs, search ranking.

Public test seams: `usage.enable`, `usage.disable`, `usage.status`, `usage.show`, `usage.clear`, `usage.record`, and the CLI through the launcher.

## 1. Why

Spec 10 made logging stop by itself (default 7 days, at most 30) and trimmed the log to 768 KiB once it passed 1 MiB. In real use the window ran out unnoticed and almost two weeks of evidence were never recorded, and the trim would have silently deleted older events. The owner wants logging to stay on until turned off, and history to be kept until explicitly deleted. Wherever this spec and spec 10 (its amendment included) differ, this spec governs: the window, the size cap and its trimming, the constants, the `--days` rejection of 31, the guide and docs wording, and the tests and mutants for them. Everything else in spec 10 stands.

Rejected:
- A larger maximum window or cap: still loses data silently.
- A rotation or archive command now: nothing needs it. An event is a few hundred bytes, `status` shows the size, and `clear` deletes explicitly. Add it when a real log gets too big.
- Turning logging back on during upgrade for an expired or off state: opt-in must stay the owner's act.

## 2. `src/aoast/usage.py`

### 2.1 Constants
Remove `DEFAULT_DAYS`, `MAX_DAYS`, `MAX_LOG_BYTES` and `TRIM_TARGET_BYTES`. Add `SHOW_WINDOW_BYTES = 1_048_576` (the most `show` reads from the end of the log). `MAX_QUERY_CHARS` and `MAX_SHOW` stay.

### 2.2 State file
`state.json` is `{"until": null}` (on until turned off) or `{"until": "<UTC timestamp as timeutil.format_utc>"}` (on until then), compact separators as now. The `until` key is required: `{}` or any other type is corrupt. Existing files keep their meaning: a future timestamp stays a finite window, a past one stays expired, a missing file stays off. Nothing rewrites `state.json` except `usage on` and `usage off`.

The reader must tell the four cases apart: absent, corrupt, on without an end, on with an end. `ok` with `None` as the end means "no end"; `record` and `status` must decide on the state first and only then on the end. A corrupt or absent state is off, as now. The 4 KiB read bound and all path guards stay.

Preservation is guaranteed only for upgraded copies. A spec-10 copy run in the same clone reads `{"until": null}` as unreadable and records nothing, but it accepts any future timestamp (a 90-day window included), trims the log above 1 MiB when it appends, and its `usage on` replaces the endless state with a finite one. The docs say not to alternate versions in one clone.

### 2.3 `enable(root, days: str | None, now)`
- `days is None`: writes `{"until": null}` and returns `Usage logging is on until turned off (./aoast usage off). Log: .aoast/usage/events.jsonl\n`.
- `days` given: must parse with `int()` to 1 or more, else `AoastError("days must be a whole number, 1 or more")`. There is no upper limit. If the end cannot be represented (`OverflowError`, from `timedelta(days=n)` or from adding it to `now`), raise `AoastError("days is too large")`. Returns the existing finite message unchanged.
- The end is computed before any directory or file is touched.
- Both forms keep the log, and either form replaces the other. Nothing is written when `days` is rejected (not the directory either).

### 2.4 `status`
New line for the endless state: `Usage logging: on until turned off`. The other lines are unchanged. The log line keeps its format (`Log: <N> events, <B> bytes`, `Log: empty` when N is 0, `Log: unreadable`), but never loads the file whole: it reads with bounded `readline` calls. A line whose length, its LF included, is more than `SHOW_WINDOW_BYTES` is not an event: all of its pieces, the last one included, are skipped up to and including its newline. A line of exactly `SHOW_WINDOW_BYTES` (with the LF, or without one at the end of the file) is parsed normally. `<B>` is the total number of bytes read.

`_parse_event_line` treats a `cmd` that is not a string as an invalid line. Today a list or object value raises `TypeError` out of `status` and `show`, against spec 10's rule that a hostile log never raises.

### 2.5 `record`
Never deletes or rewrites existing log content. Delete `_trim_log` and the `usage log not trimmed` warning. The append stays one `os.write` on an `O_APPEND` descriptor. If it writes fewer bytes than the line (disk full), truncate the file back to its size before the write and return the `warning: usage log not written: <reason>` warning, so no partial line stays. If the truncation itself fails, the same warning carries that error (part of the line may then remain in the log and is parsed like any other content: a fragment is unreadable and the next event appended to it is lost with it; a line missing only its LF still reads as one event until the next append joins it). Accepted as a limit: it needs a full disk and a failed truncation together. The truncation is safe because every `record` runs under the command lock. The command still exits 0.

### 2.6 `show`
Unchanged behaviour: it reads at most `SHOW_WINDOW_BYTES` from the end of the log, drops a cut first line, and formats the newest `limit` lines.

## 3. `cli.py` and `guide.py`

- `_add_usage_parser`: `--days` has `default=None`; help text `end logging after N days (default: on until usage off)`.
- `guide.py`: the `usage` line ends `(the owner may run ./aoast usage on; off by default, local only, on until usage off)`.

## 4. Docs

`README.md` (the usage logging paragraph) and `docs/architecture.md` (the usage paragraph): on until `usage off`; `--days N` sets an optional end with no upper limit; the log is never trimmed and grows until `usage clear`; an existing finite or expired window keeps its meaning after an upgrade; do not run older and newer copies of the tool in one clone. Remove every statement about a default window, a 30-day maximum and size trimming. Keep the privacy statements (queries stored as typed, `git add -f` and `git clean -X` reach the directory, nothing leaves the machine, `get` means opened). The measured-overhead sentences stay. `docs/how-this-is-built.md`: add spec 11 where spec 10 is named.

## 5. Tests (synthetic notes only)

`tests/test_usage.py`:
- Fix the time bomb: `test_trim_failure_warns_after_write_and_cli_locks_and_partial` turns logging on with a pinned 2026 date and then runs the real CLI, so it fails once that window has passed (it fails on d673804 today). A test whose logging setup uses a pinned clock and then runs the real CLI must turn logging on without `days`. Drop the trim-failure half of that test and rename it for what remains. In `test_stale_tmp_files_cleaned_and_stdout_before_record` remove the `.events.jsonl.tmp` setup, which only trimming used.
- Remove the `DEFAULT_DAYS`/`MAX_DAYS` pins; in the rejected-days cases drop `31` and use the new message.
- Replace the size-cap test with a preservation test: seed a log larger than 1 MiB whose first line is a marker, `record` once, and assert the old bytes are an unchanged prefix of the file and exactly one line was added.
- A retrieval through `cli.main` with no state file writes nothing under `.aoast/usage`.
- A finite window followed by `enable(..., None, ...)` becomes endless.
- Endless state: `enable(root, None, now)` writes `{"until": null}`, `record` still writes with `now` years later, `status` says `on until turned off`; `off` then `record` writes nothing.
- Finite state: `days` of 31 and 3650 accepted with the right timestamp; `0`, `-1`, `abc`, `7.5`, `""` rejected with the exact message; `999999999999` (overflows `timedelta`) and `999999999` (overflows the date) give `days is too large`; after every rejected value the usage directory does not exist; expiry at exactly `until` still stops recording.
- Upgrade: a hand-written spec-10 `state.json` with a future timestamp records and reports that end; with a past one records nothing and reports expired; in both, the state file's bytes are unchanged after `record` and `status`, and a pre-existing log keeps its bytes.
- `{}`, `{"until": 5}` and `{"until": false}`: `status` says unreadable and `record` leaves the log unchanged.
- A short write (monkeypatch `os.write` in `usage` to write half) returns the warning and leaves the log byte-identical to before. A half write plus an `ftruncate` that raises `OSError` with a distinctive message returns a warning containing that message.
- `status` on a line made of exactly two `SHOW_WINDOW_BYTES` of ASCII spaces followed, on the same line, by a valid event and LF, then another valid event line: it reports 1 event and the total byte count.
- `status` on a single line of exactly `SHOW_WINDOW_BYTES` holding a valid event padded with spaces, at end of file without LF: it reports 1 event.
- A line with a list-valued `cmd`, and one with `{}` as `cmd`, each with a valid `t`, are skipped by `status` and `show`.
- `show` on a log over 1 MiB: one oversized fragment followed by one valid line, `show(root, 2)` prints that line and no `skipped` count (the current case with many filler lines cannot see a cut head). Update the comment to `SHOW_WINDOW_BYTES`.

`tests/test_e2e_usage.py`: through the launcher, `usage on` without `--days` prints the endless message, `status` says `on until turned off`, a search is logged; `usage on --days 90` reports `(90 days)`; the log kept its earlier event. (Accepted exception to the AGENTS.md rule that the scenario goes in `tests/test_e2e.py`, as in specs 8 to 10: that file is past CodeScene's growth limit and no new CodeScene finding is allowed.)

Required mutation pass, each killed by a named test: endless state treated as off; endless state treated as expired; `{}` read as endless; `enable` without days writing a finite window; a 30-day upper limit reintroduced (killed by 31); `<=` changed to `<` at expiry; trimming reintroduced; the short-write truncate removed; a rejected `days` creating the directory; `--days` default restored to a number.

## 6. Trust boundary

Unchanged from spec 10 section 6 except attack path (b), unbounded growth: the size cap is removed on the owner's decision. Disposition: monitored, not constrained. Logging is the owner's own opt-in, each line is bounded by `MAX_QUERY_CHARS` and the result limit, `status` shows the size, `clear` removes the log, and a full disk gives a warning without a partial line. It cannot be constrained without deleting the history the owner asked to keep. `show` stays bounded by `SHOW_WINDOW_BYTES`; `status` reads line by line.

## 7. Out of scope

Rotation, archival, export, reports, outcome labels, logging more commands, changes to search or ranking, migrating or rewriting existing state or log files, any live workspace upgrade.

## 8. Acceptance

1. `./verify` passes (baseline on d673804: 424 passed, 1 failed, the time-bomb test in section 5).
2. `scripts/prepush-fast.sh` passes after the commit, with no new CodeScene finding.
3. `rg -n "DEFAULT_DAYS|MAX_DAYS|MAX_LOG_BYTES|TRIM_TARGET|_trim_log|not trimmed" src tests README.md docs/architecture.md docs/how-this-is-built.md` matches nothing.
4. Tester runs the section 5 mutation pass in a scratch copy and reports each mutant killed by a named test.
5. Tester takes a disposable repository where a d673804 copy created a state and log, upgrades the copy, and confirms through the launcher: the state bytes are identical; `status` and `show` leave the log unchanged; a retrieval in an active window leaves the old log bytes as an unchanged prefix and adds exactly one event; with an expired, off or corrupt state the log stays byte-identical.
6. Sonar gate OK and zero open issues on the pushed sha (architect reads).

## 9. Claims about existing code

| claim | where | verified how |
|---|---|---|
| Window constants 7/30, cap 1 MiB, trim 768 KiB | `usage.py:16-19` | read |
| `_parse_until` requires a string `until` and returns `("ok", datetime)` | `usage.py` `_parse_until` | read |
| `record` returns early when `until is None or until <= now`, so `None` means off today | `usage.py` `record` | read |
| `_append_line` ignores the return value of `os.write` | `usage.py` `_append_line` | read |
| `_status_log_line` reads the whole log into memory | `usage.py` `_status_log_line` | read |
| `--days` default is `str(usage.DEFAULT_DAYS)`, help names `MAX_DAYS` | `cli.py:178-183` | read |
| The removed constants and `_trim_log` are referenced only in `usage.py`, `cli.py` and `tests/test_usage.py` | `rg` over `src`, `tests` | probed |
| One test fails on the baseline because its window is in the past | `tests/test_usage.py:465` | probed (`./verify`) |
| Existing e2e tests call `usage on` with `--days 5` or without it, and assert `on until ` | `tests/test_e2e_usage.py` | read |

## Amendment 1 (architect, after the tester's first pass)

Where this differs from sections 0, 2 and 5, this governs.

1. **Hostile numbers.** A log line holding an integer of more than 4,300 digits makes `json.loads` raise a plain `ValueError`, which escapes `status` and `show` today. `_decode_event_json` treats any `ValueError` or `RecursionError` as an unreadable line. Test: a line with a valid `t`, `cmd` and `ids` plus a 5,000-digit number is skipped by `status` and `show`. `state.json` is bounded to 4 KiB, so it cannot hold such a number.
2. **One write path.** `enable` computes the end (or none) once and has a single path that checks, creates and writes the state. `_scan_log_stream` states the "skip this piece" rule once.
3. **One scenario per test.** `tests/test_usage_retention.py` (new, added to the scope) holds the spec 11 cases, one behaviour per test with a name that says it. Tests of spec 10 behaviour stay in `tests/test_usage.py` with names that match what they check. Cases must not be packed into an unrelated test to satisfy CodeScene, and no assertion may be lost in the move.

## Amendment 2 (architect, after the mutation pass)

The oversized-line `status` test of section 5 uses `SHOW_WINDOW_BYTES + 1` spaces, not two windows. The first bounded read then ends exactly before the event on the same line, so the test fails if the reader parses the tail of an oversized line. With two windows that tail is itself oversized and the mutant survives.
