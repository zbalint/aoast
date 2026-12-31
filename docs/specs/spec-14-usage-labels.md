# Spec 14: optional local outcome labels for logged searches

## 0. Status

LOCKED.

**Scope:** edit `src/aoast/usage.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, `tests/test_e2e.py`,
`README.md`, `docs/architecture.md`; new `src/aoast/usage_labels.py` and `tests/test_usage_labels.py`.
Does not touch: `index.py`, `commands.py`, `queryterms.py`, `lock.py`, the template, the benchmark,
ranking, or any existing test. Main checkout, branch `develop`. Public test seam: the CLI
(`cli.main` and the launcher). Task context: `aoast-spec14-outcome-labels`.

## 1. Why

The usage log records what was searched, returned and opened, not whether a result was useful or
what was missed. Opened does not mean useful; unopened does not mean irrelevant. Without that,
ranking work rests on a small synthetic benchmark. Rejected: identifying a search by query text or
"newest match" (identical and concurrent searches merge); a handle on every search (changes default
output); mandatory labelling.

## 2. Search handle (`cli.py`, `usage.py`)

`search` gains the flag `--event`. For every documented invocation without it, stdout, stderr and
the logged line are byte-identical to today's. (The undocumented abbreviation `--e` for `--expired`
becomes ambiguous and is rejected by the parser; accepted.)

With `--event`, the logged search line also carries `"eid"`: `secrets.token_hex(8)`, 16 lowercase hex
characters. After the results, and only after the line was appended, stdout gets one more line:

    Usage event: <eid>

This includes searches with no results. If logging is off or expired, the results print as usual,
stderr gets `warning: no usage event: usage logging is off`, exit 0; this covers an absent, corrupt
or expired state. If reading the state, generating the handle or appending fails, the results print
as usual, the existing `warning: usage log not written: ...` prints, no handle, exit 0.

Lines without `eid` (older logs, searches without the flag) stay as they are and cannot be labelled.
No identity is inferred for them.

## 3. `usage label` (`cli.py`, `usage_labels.py`)

    ./aoast usage label <eid> [--useful ID]... [--irrelevant ID]... [--missed ID]... [--no-answer]

- `eid` must be 16 lowercase hex characters and be the handle of exactly one search line anywhere
  in the log. A handle on two search lines is refused. A search line whose `eid` is anything else
  counts as having no handle. The whole log is read line by line (the bounded-line scan `status`
  uses), with no tail window, keeping only the fields needed.
- `--useful` and `--irrelevant` take id prefixes resolved with `repo.resolve_id` against that
  search's returned ids. `--missed` takes prefixes resolved against all notes including archived
  ones; the resolved note must not be among the returned ids.
- Useful and irrelevant are disjoint. `--no-answer` excludes `--useful` and `--missed`.
  A repeated id in one list counts once. There is no count cap.
- A call with no flag is an error. A returned note named by no flag is unjudged, never negative.
- Each call is a complete snapshot that replaces the earlier one for that handle (latest line wins).
  A snapshot equal to the current one (same id sets and `no_answer`) prints `Label unchanged.` and
  writes nothing.
- Success prints `Labelled <eid>: useful N, irrelevant N, unjudged N, missed N.`, with
  `, no answer` before the full stop when set.
- Refusals (`error: ...`, exit 1, log bytes unchanged): logging off or expired; unknown or doubled
  handle; unknown or ambiguous id; a rule above; an encoded line, newline included, longer than
  `usage.SHOW_WINDOW_BYTES` (readers skip such lines); an unreadable log.
- A failed write is `error: ...`, exit 1. It is rolled back as in section 5; if the rollback itself
  fails, the message says so, and the log may hold a torn line.

Line written to the same `events.jsonl`:

    {"t":..,"cmd":"label","eid":..,"useful":[..],"irrelevant":[..],"missed":[..],"no_answer":bool}

Ids are full canonical ids. No query text, title or body is copied. A label line is valid only with
a timestamp, an `eid` of 16 lowercase hex characters, three lists of canonical ids and a boolean
`no_answer`; it has no `ids` key. That structural check is in `usage.py`. A structurally valid label
is **applicable** only if its search line comes earlier in the file, useful and irrelevant are
returned ids and disjoint, missed ids are not returned, and `no_answer` has no useful or missed ids;
`usage_labels.py` checks this, deduplicates the lists and ignores a label that is not applicable.
"Latest" and "current" mean the last applicable label in file order.

`usage show` prints every structurally valid label line as
`<t>  label <eid>  useful=N irrelevant=N missed=N` plus ` no-answer` when set, counting the lists as
written. `show` keeps its tail
window and limit, and `status` counts label lines among its events. Search lines print as today.

## 4. `usage report` (`usage_labels.py`)

Reads the whole log, needs no active logging, writes nothing. Counts only: no query, id, handle or
title. Exact output, every line always present:

    Searches: <total> (exact <n>, partial <n>, no results <n>)
    With a handle: <n>, labelled <n>, not labelled <n>
    Returned results in labelled searches: <n> (useful <n>, irrelevant <n>, unjudged <n>)
    Fully judged labelled searches: <n> of <n with at least one result>
    Judged precision: <useful>/<useful+irrelevant>
    First useful result at position: 1: <n>, 2-5: <n>, 6 or later: <n>
    Labelled searches reporting a missed note: <n> (notes reported <n>)
    Labelled "no answer": <n> returned results, <n> returned nothing

- `no results` is a search line with no ids; `partial` has ids and `partial` exactly `true`; `exact`
  is the rest.
- `With a handle` counts search lines with a valid, unique handle; `not labelled` is that minus
  labelled. A doubled handle counts as no handle.
- Only the current label per handle counts.
- `Fully judged`: of the labelled searches with at least one result, those with no unjudged result.
- `First useful result`: once per labelled search that has a useful one, its earliest rank in the
  logged ids.
- `missed note`: searches whose current label names one, and the sum of their missed counts.
- `no answer`: searches whose current label sets it, split by whether the search had results. It
  leaves unjudged returned notes unjudged.
- `Judged precision` prints `0/0` when nothing is judged. No percentage and no recall figure is
  printed: missed notes are only those somebody happened to report.
- No log file or an empty one: `No usage events.` A log with lines but no search prints the block
  with zeros. An unreadable or unsafe path is an error, exit 1.

## 5. Writing (`usage.py`)

Every command that appends to or clears the log already holds the repository lock
(`lock.hold`), and `usage label` runs under it too. That is the serialisation; no second lock.

`_append_line` changes in one way: if the log is not empty and does not end in `\n` (a write that was
interrupted), it writes `\n` before the new line, in the same `os.write`. The last byte is read with
`os.pread` on the same descriptor, now opened `O_RDWR` with the same `O_APPEND`, `O_NOFOLLOW` and
regular-file check (a log that cannot be read now gives the write warning). A torn record then stays
a skipped line and the new record stays whole. A complete JSON object that only lacks the newline is
still a valid event, as today. The short-write check counts the added `\n`, and the truncate goes back
to the size before the call; it stays, because under the lock it can only remove this call's own
bytes. A caller of the append function must hold the lock.

`usage clear` removes labels with everything else. Nothing is trimmed, expired or synced.

## 6. Module shape

- `usage.py` owns the files and the line format. It gains public functions to iterate valid events of
  the whole log, to append one event and report failure, and to tell whether logging is active; the
  search handle and label-line validation and formatting live there.
- `usage_labels.py` owns the label rules and the report. It uses only public names of `usage.py`.
- `record(root, event, now) -> str | None` keeps its signature and, apart from section 5, its behaviour; `search` without
  `--event` still calls it. The flagged path must tell "appended", "logging off" and "append failed"
  apart, which `record`'s return value cannot.
- `guide.py`: the usage line adds `label|report`, and one line says:
  `search --event prints a handle; ./aoast usage label <handle> --useful <id> records which results helped (optional).`
- README usage paragraph and the usage paragraph of `docs/architecture.md` describe the flag, the two
  commands, the line format, and that labels are optional self-reports, local only.

## 7. Out of scope

Changing ranking or result content; labelling without logging; deleting one label; exporting or
syncing; a handle for `recent` or `get`; showing handles in `usage show`; labelling legacy lines;
the two-tier output idea recorded under spec 13; rotating or trimming the log.

Compatibility: an older copy reads `eid` search lines as before and reports label lines as
`skipped N unreadable lines`, leaving them in the file.

## 8. Acceptance

1. `tests/test_usage_labels.py`, through `cli.main` unless stated, covers at least:
   - without `--event`, stdout and the log line's keys equal today's (contract test, passes on old code
     except where the parser is new);
   - two identical searches get different handles and are labelled independently;
   - handle printed for a zero-result search; no handle with logging off (warning, exit 0) or when the
     append fails;
   - each refusal in section 3 leaves the log bytes unchanged;
   - state absent, corrupt and expired, an unsafe log path and a failed write each keep the search
     results and print no handle;
   - a short write after a torn line rolls back to the earlier bytes;
   - a doubled or malformed handle, and hand-written inapplicable labels, are ignored as specified;
   - unjudged stays unjudged; relabel replaces; identical relabel writes nothing;
   - a search line more than 1 MiB before the end can be labelled and is counted;
   - a log mixing old lines, `eid` lines and labels gives the exact report; report and label output
     contain no query or title;
   - append after a torn line keeps the new line valid and the torn one skipped (`usage.record` seam);
   - `usage show` and `status` with label lines.
2. Two concurrency tests with several launcher processes at once, each command checked for exit 0:
   (a) no clear: searches with `--event` and labels of handles seeded beforehand; afterwards every
   line parses, and every printed handle is on exactly one search line and every label is present;
   (b) with clear: every remaining line parses, printed handles are distinct, each is on at most one
   search line, a label may be refused as unknown, and the log may be absent.
3. `tests/test_e2e.py` gains one launcher scenario: usage on, search `--event`, label, report.
4. No existing test changes. `tests/test_scaffold.py` passing shows a generated repository ships the
   new module.
5. `./verify` and `scripts/prepush-fast.sh` pass. The CodeScene delta in that script compares commits,
   so `cs review` on each changed Python file in the working tree also reports no finding.

## 9. Claims about existing code

| Claim | Where | How verified |
|---|---|---|
| `--e` currently abbreviates `--expired` | `cli.py` `_add_search_parser`, argparse default `allow_abbrev` | read |
| The append descriptor is write-only today | `usage.py` `_append_line` | read |
| Every append and every `usage` verb runs under `lock.hold` | `cli.py` `_run_get`, `_run_search`, `_run_recent`, `_run_usage` | read |
| The event parser ignores extra keys, so older copies accept `eid` lines, and rejects an unknown `cmd` | `usage.py` `_parse_event_line` | read |
| `record` returns `None` both when logging is off and on success | `usage.py` `record` | read |
| Short-write rollback is pinned by tests | `tests/test_usage_retention.py::test_short_write_truncates_and_warns` and the next test | read |
| The guide is compared with the `GUIDE` constant, not a literal | `tests/test_cli.py`, `tests/test_scaffold.py` | grep |
| A generated repository copies the whole package | `scaffold.py` (`package_dir.rglob`) | grep |
| `resolve_id` takes any id list | `repo.py:68` | read |

## Amendment 1 (2026-12-31): collision count and one append bound

**Why.** `With a handle` counts only usable handles, so searches sharing a handle vanish from that
line without trace. The 1 MiB line bound is enforced for label lines only; search lines rely on an
estimate of their input sizes.

**Scope:** `src/aoast/usage.py`, `src/aoast/usage_labels.py`, `tests/test_usage_labels.py`,
`docs/architecture.md`, `README.md`, and new `tests/test_usage_report.py` and
`tests/usage_log_helpers.py` (the report tests and the helpers both test files share move there, so
that no file is over CodeScene's size limit; no test is dropped or weakened).
`tests/test_e2e.py` gains one assertion for the new line in the existing usage scenario. Nothing else.

**Report (replaces part of section 4).** One new line, always present, directly after
`With a handle`:

    Without a usable handle: no handle <n>, ambiguous handle <n>

`no handle` counts search lines with no `eid` or a malformed one (older logs and searches without
`--event`). `ambiguous handle` counts every search line whose valid `eid` is on more than one search
line. `Searches` total = `With a handle` + `no handle` + `ambiguous handle`. Other lines are
unchanged.

**Bound (replaces the label-only check of section 3).** `_append_line`, the one place every event is
written, refuses a line longer than `SHOW_WINDOW_BYTES`, newline included, before writing any byte
(the torn-line separator is not counted). The refusal is an `AoastError`; `usage_labels.py` drops its
own check. Effects: `record` returns the existing `warning: usage log not written: ...`;
`search --event` prints that warning and no handle; results and exit status are unchanged;
`usage label` exits 1 with `error: ...`. This is not a retention limit: nothing already in the log
changes.

**Acceptance.** Tests in `tests/test_usage_labels.py`: a log with unflagged, malformed and three
searches sharing one handle gives the exact new report block; an oversized search line (bound
lowered by monkeypatch) leaves the log unchanged, prints the results and no handle, exit 0; an
oversized label line is refused with exit 1 and unchanged bytes while its search line is still
readable; a line of exactly the bound is written. The existing report block assertion gains the new
line. `./verify`, `scripts/prepush-fast.sh`, and `cs delta --staged` plus `cs review` on changed
Python files report no finding.
