# Spec 6: `sync status`, a read-only view of what is still only local

## 0. Status

**LOCKED.** Context id: `aoast-spec6-sync-status-2026-12-06`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Edit `src/aoast/bridge.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, `docs/bridge-protocol.md`, `tests/test_bridge.py`, `tests/test_e2e.py`.
Does not touch `maintain.py`, `sync.py`, `scope.py`, `repo.py`, `index.py`, `commands.py`, `notes.py`, `config.py`, `lock.py`, `gitsync.py`, `scaffold.py`, the template, `.github/`, `pyproject.toml`, `verify`, `README.md`, `docs/architecture.md`, `docs/getting-started.md`, and no other spec.
Public test seams: `bridge.status`, `cli.main`, and the launcher process (e2e).

## 1. Why

The owner's always-on assistant (the first bridge user) wanted to answer "what is still only local?" and had to run `aoast sync plan` and count the changed notes in its JSON. `plan` is also not read-only: it stores `pending` in the state file. `check` reports `unsynced: <n> changes waiting` but only as one problem line among others, with no split into new, edited and removed, no confirmed commit and no sign of a planned push.

Decided (owner's assistant's request, architect's design, 2026-12-06):
- **A new read-only subcommand `sync status`, not a change to `plan` or `check`.** The machine-readable `plan` output stays exactly as it is (the bridge depends on it). `check` keeps its problem-line contract.
- **"Confirmed" is the commit in the state file.** It advances only in `apply` (pull confirmed against a fetched tree) and `done` (push acknowledged by the remote ref update), never when a local write succeeds. This already holds; the command shows it, it does not change it.
- **The confirmed point is shown as the commit sha, not a timestamp.** The state file stores no time. Adding one means a state-format change and a dependency on the clock, for a fact the sha already identifies exactly. Rejected: a `confirmed_at` field. Reopen if a bridge cannot map a sha to a time itself.
- **Counts, not path lists.** A path list is unbounded (up to 100,000 tree entries) and `check` already lists conflicts and held paths. Rejected: listing paths in `status`.
- **Bridge mode only.** Like the other `sync` subcommands, a git clone is refused with the existing error: a git clone syncs on every write and `check` already reports its ahead/behind state.

## 2. `bridge.py`

New public `status(root: Path) -> str`, placed next to `waiting` and `plan` (the module owns the state file, the local scan and the waiting rule; no other module has them). Imports nothing new. It writes nothing: no state write, no file created.

1. `state = read_state(root)` (an invalid file raises the existing invalid-state error).
2. `state.commit is None`: return `Never synced with the remote: run the pull steps in docs/bridge-protocol.md.\n` and nothing else.
3. `local_shas, local_skipped = _scan(root)`; `changed = _local_changes(state, local_shas, local_skipped)`; `paths = _waiting(root, state, (local_shas, local_skipped))`. For each path in `paths`, `sha = local_shas.get(path)`: `sha is None` is **removed**, else `path in state.entries` is **edited**, else **new**. (An archived note that was already pinned counts as one new file in `memory/archive/` and one removed file in `memory/`; an archived note that was never pinned counts only as new.) `held_back = len(set(changed) - set(paths))`.
4. Return these lines, each ending in `\n`, in this order (`<...>` is a substitution except `<commit>` in the planned line, which is literal text):
   - `Remote commit last confirmed: <state.commit>`
   - `Waiting for the bridge: <n> new, <e> edited, <r> removed.`
   - only when `state.pending is not None`, and `pending.base == state.commit`: `Push planned, not confirmed: <len(pending.changes)> changes (confirmed by ./aoast sync done <commit>).`
   - only when `state.pending is not None`, and `pending.base != state.commit`: `Push planned, not confirmed: <len(pending.changes)> changes (stale: run ./aoast sync plan again).`
   - only when `held_back > 0`: `Held back locally: <held_back> (not sendable or in a held unit; ./aoast check lists the invalid ones).`
   - only when `state.conflicts` is non-empty: `Conflicts: <len(state.conflicts)> (./aoast check lists them).`
   - only when `state.skipped` is non-empty: `Held: <len(state.skipped)> (./aoast check lists them).`

`Waiting` is exactly `waiting(root)`, split three ways, so it matches what the next `plan` would send. Every other local change (a local symlink, FIFO or oversized file with a note name, an invalid note, or a path in a unit blocked by a conflict or a skipped entry) is in `Held back locally`, so the output never undercounts what is only local. `Conflicts` counts `state.conflicts` paths and `Held` counts `state.skipped` paths, the two lists `check` already prints. A conflicted path itself is never in `Held back locally` (`_local_changes` excludes `state.conflicts`); its unit siblings and a local file at a remote-skipped path are. The overlap between `Held back locally` and `Held` is deliberate: the lines answer different questions (what is stuck locally, why it is stuck).

## 3. `cli.py`, `guide.py`

`cli.py`: new subparser `status` under `sync` (help `show what is waiting for the bridge, read-only`), no arguments; `_run_sync` gets an explicit `elif sub == "status": out = bridge.status(root)` before the final `else` (that `else` is `bridge.resolve(root, args.path)` and would raise `AttributeError` on `args.path` for `status`), under the existing `lock.hold(root)` and the existing bridge-mode refusal. Output goes to stdout. If the added branch makes `scripts/prepush-fast.sh` (the CodeScene delta gate) fail on `_run_sync`, restructure `_run_sync` only as far as the gate requires and say so in the report.
`guide.py`: the existing bridge line (`guide.py:21`) becomes `Hosts without git: the bridge runs the sync steps in docs/bridge-protocol.md after each write; ./aoast sync status shows what is still only local.\n` (no test pins the old text; checked by `rg`, section 8).

## 4. `docs/bridge-protocol.md`

New short section `## Status` after the section headed ``## Conflicts and `resolve` `` (line 78, heading with backticks): what `sync status` prints (the lines of section 2, each with when it appears), that it is read-only and safe to run at any time (unlike `plan`, which stores the pending plan), that the commit advances only after `apply` or `done`, and that a bridge confirms a push by calling `done`, so "planned, not confirmed" stays until then.

## 5. Tests

`tests/test_bridge.py` (unit, through `bridge.status`, using the existing `_write_tree` and `_pull_apply` helpers): never synced (the single line; this state is reachable only here, not through the launcher); synced with nothing waiting (`0 new, 0 edited, 0 removed`, commit line equals the state's commit); one new note, one edited pinned note, one removed pinned note (counts `1 new, 1 edited, 1 removed`); an archived pinned note (`1 new, 0 edited, 1 removed`) and an archived never-pinned note (`1 new, 0 edited, 0 removed`); after `plan` the planned line with the change count (counts unchanged, `plan` does not touch the pins), and the stale form after an `apply` that moves the commit; one conflict and one remote-skipped entry give the `Conflicts` and `Held` lines and are not in `Waiting`; a local symlink with a note name and an invalid note each give `Held back locally: 1` and are not in `Waiting`; waiting count equals `len(bridge.waiting(root))`; an invalid state file raises the invalid-state error; read-only: the state file bytes and the file listing are identical before and after the call, including after a `plan` (so `status` does not clear or rewrite `pending`).
`tests/test_e2e.py`: extend `test_bridge_store_to_fresh_restore_e2e` through the launcher (the new command needs a scenario). `plain_a` has no launcher before `_bridge_pull` bootstraps it, so the never-synced line is not checked here. Steps: `sync status` in the git-mode clone is refused with the existing error (next to the existing `sync plan` refusal); in `plain_a` after the bootstrap pull it prints `0 new, 0 edited, 0 removed`; after the two stores and the archive it prints `2 new, 0 edited, 0 removed` (the archived note was never pinned, so it counts once, as new); then the test runs `sync plan` itself, runs `sync status` and expects the same counts plus `Push planned, not confirmed: 2 changes (confirmed by ./aoast sync done <commit>).`; then `_bridge_push(fb_a)` (planning again is harmless: `plan` overwrites `pending`) and after it the commit line equals the commit `_bridge_push` returned, the planned line is gone and the counts are zero. `_bridge_pull` and `_bridge_push` stay unchanged.

## 6. Trust boundary

`status` takes no argument and reads only the state file (already validated on load) and the local note files (already scanned by `plan`). It writes nothing and prints counts and one validated 40-hex commit, so it creates no new attack path. Abuse-case test: an invalid or tampered state file makes `status` fail with the invalid-state error and leave the folder unchanged (section 5, invalid state and read-only tests; the invalid-state error path already exists and is contract-tested, the read-only assertion is new).

## 7. Out of scope

Changing the `plan`, `need`, `apply`, `done` or `resolve` output; a timestamp in the state file; path lists in `status`; changing `check`; a machine-readable (`--json`) status; "Did you mean?" on empty search results and any search or ranking change (a separate, measured follow-up: real-use rephrasings and hard no-answer queries, per the assistant's advice); any change to the git-mode sync; upgrading tools inside a bridge folder.

## 8. Acceptance

- Baseline before the change (run by the architect at lock time on b3ec435): `./verify` passes, 271 tests, about 46 s. Scratch files go in the gitignored `.tmp/` at the repository root, never `/tmp`.
- `./verify` and `scripts/prepush-fast.sh` pass on the committed tree (judge: exit codes; run `prepush-fast.sh` after the local commit, because the CodeScene gate sees only committed code).
- `rg -n "check shows only the local view" src tests docs/bridge-protocol.md README.md docs/getting-started.md docs/architecture.md` matches nothing after the change (judge: the command; only `docs/specs/spec-5-bridge-sync.md` keeps the old wording as history).
- Every test in section 5 exists and passes. Contract tests (pass on the old code): the existing bridge and `check` tests. The e2e extension fails on the old code (no `status` subcommand).
- The read-only guarantee: the tester reads the body of `bridge.status` and confirms it calls no write, replace, unlink or mkdir function (judge: the tester); the read-only unit test is the mechanical proof.
- Mutation check by the tester in a scratch copy: break each of the new/edited/removed split, the `commit is None` branch, the planned line (present when `pending` is set, the stale form), the `Held back locally` line, the `Conflicts` and `Held` lines, and the read-only guarantee (make `status` write the state), and name the failing test for each.
- Docs: the architect reads the new `docs/bridge-protocol.md` section against the code at final review.

## 9. Claims about existing code (gate step 9)

| Claim | Where | Verified |
|---|---|---|
| `commit` advances only in `apply` and `done` | `bridge.py` `apply` (sets `commit=tree.commit`) and `done` (`state.commit = commit`); `plan` and `resolve` leave it | read |
| `plan` stores `pending` in the state file, so it is not read-only | `bridge.py` `plan`: `state.pending = PendingPlan(...)`; `_write_state` | read |
| `_waiting` is what `plan` sends and `check` counts | `bridge.py` `plan` calls `_waiting`; `maintain.py:_bridge_sync_problems` calls `bridge.waiting` | read |
| `check` already prints conflicts and held paths | `maintain.py:_bridge_sync_problems` | read |
| `_run_sync` holds the lock and refuses git mode before any subcommand | `cli.py:306-309` | read |
| The pin, local and removed split is derivable: pinned path absent locally has `sha None`; pinned path present is edited | `bridge._local_changes` (`local_shas.get(p) != state.entries.get(p)`) | read |
| No test pins the guide's bridge line; only spec 5 quotes it | `rg "check shows only the local view\|what is waiting" src tests docs README.md` | probed |
| `_scan` cost is the same as `plan` (about 0.36 s at 5,000 notes) | memory of spec 5 timings, `plan` calls the same `_scan` | recall: unverified; the developer times `status` against `plan` on 5,000 notes and reports both |
| Existing e2e test `test_bridge_store_to_fresh_restore_e2e` has the `refused` step, `_bridge_pull` and `_bridge_push` the extension uses; `plain_a` has no launcher before the bootstrap pull | `tests/test_e2e.py:489-575`; `repo.py:17-22`, `lock.py:16-22` | read; confirmed by the consultant |
| `check` lists local-skipped and invalid local files as `uncommitted <path> (not saved: not a valid note)`, not blocked-unit siblings | `maintain.py` bridge branch (`local_changes` items failing `is_publishable`) | read (spec 5 section 4) |
