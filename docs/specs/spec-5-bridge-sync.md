# Spec 5: bridge sync for hosts without git (Codex Dots)

## 0. Status

**LOCKED.** Context id: `aoast-spec5-bridge-2026-12-04`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Create `src/aoast/bridge.py`, `src/aoast/scope.py`, `docs/bridge-protocol.md`, `tests/test_bridge.py`, `tests/test_scope.py`, `tests/bridge_fake.py`.
Edit `src/aoast/repo.py` (two small public functions, section 3), `src/aoast/sync.py`, `src/aoast/maintain.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, `tests/test_repo.py`, `tests/test_e2e.py`, `tests/test_check.py`, `tests/test_sync.py` (only where a new assertion is added), `README.md`, `docs/architecture.md`, `docs/getting-started.md`, `docs/bootstrap.md` (the Dots instruction block), `docs/assumptions.md` (the Dots row about private clone and push).
Does not touch `index.py`, `commands.py`, `notes.py`, `config.py`, `lock.py`, `gitsync.py`, `scaffold.py`, the template, `.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `bridge.is_bridge`, `bridge.blob_sha`, `scope.note_path_id`, `scope.in_scope`, `scope.is_publishable`, `bridge.need`, `bridge.apply`, `bridge.plan`, `bridge.done`, `bridge.resolve`, `bridge.local_changes`, `bridge.waiting`, `sync.pull`, `sync.publish`, `maintain.check_repository`, `cli.main`, and the launcher process (e2e).

## 1. Why

A Dots agent cannot run `git clone` or `git push` in its shell (reported by the owner, 2026-12-04), but it has a GitHub connector tool that commits, reads trees and reads blobs. The connector is a tool call made by the agent, so aoast's Python process cannot call it. aoast therefore needs a mode where it owns the files, the index and every sync decision, and a thin bridge on the Dots side only executes connector calls that aoast prints, verbatim. The agent learns the same commands (`store`, `search`, ...); only the transport differs.

Decided with the owner and the Dots agent (2026-12-04):
- **Files, not git history, on the Dots side.** The working folder has no `.git`. Remote state is pinned as `path -> git blob sha`. Rejected: a local git clone with history reconciled against connector commits (the commits never match, so history must be reset after each push, which is fragile); making the agent create commits or branches itself (loses the design goal).
- **Mode is detected, not configured:** a root without `.git` is in bridge mode. Rejected: a `sync = "bridge"` key in `.aoast/config.toml`, because that file is itself synced, so a git host cloning the same repository would inherit bridge mode.
- **aoast makes no network call.** The bridge, which lives outside aoast, makes the connector calls. This spec ships the protocol (`docs/bridge-protocol.md`), not the bridge.
- **Conflicts are held, never merged or overwritten.** A held conflict is resolved with `sync resolve` (keep my version) in this spec; richer recovery (take theirs, merge) belongs to spec 4f for both modes.
- Reuse over a second validity check: the "which paths are synced and valid" logic moves out of `maintain.py` into `scope.py` and both modes use it.

## 2. `scope.py` (new, moved code)

Imports `config`, `repo`, `notes`, `errors`. `config` imports `repo`; neither imports `sync`, `bridge` or `maintain`, so `maintain -> sync -> bridge -> scope -> config -> repo` is acyclic (`index` and `commands` import `sync` only for `clean_reason`, so `bridge` and `scope` must never import them).

Moved out of `maintain.py` and **all renamed**: `_CONFIG_REL` becomes `CONFIG_REL`; `_parse_candidate_note_id` becomes `note_path_id(rel_path) -> str | None`, now strict: it returns the id only for exactly `memory/<canonical-id>.md` or `memory/archive/<canonical-id>.md` (a bare `<id>.md` at the root, which the old `removeprefix` accepted, returns `None`); `_validate_note_file` becomes `validate_note_file`; `_is_valid_config_candidate` becomes `valid_config`; `_is_publishable_candidate` becomes `is_publishable(root, rel_path) -> bool`, built on `note_path_id`. New `in_scope(rel_path) -> bool`: `note_path_id(rel_path) is not None or rel_path == CONFIG_REL`. `maintain.py` imports these from `scope` and keeps no copies. No test references the old names (section 11), and git cannot emit a bare root-level `<id>.md` under `git ls-files -- memory`, so git-mode behaviour does not change.

## 3. `repo.py`, `bridge.py`

**`repo.py`** gains two public functions so `bridge.py` reuses the symlinked-directory guards instead of copying them:
- `write_note_bytes(root, note_id, data, *, archived=False)`: the body of `write_note_file` with `memory/` always guarded by `_memory_dir_state` and, for `archived=True`, then `memory/archive/` by `_archive_dir_state` (so a symlinked `memory/` is refused before the archive check), each created when missing in that order (`mkdir` without parents), then `write_bytes_atomic`; `write_note_file` calls it (no behaviour change).
- `remove_note_file(root, note_id, *, archived=False)`: applies the same two guards, refuses a symlinked or non-directory parent, requires a regular file (`lstat`), `os.unlink`.

**`bridge.py`** imports `repo`, `notes`, `scope`, `errors` only (no `sync`, `maintain`, `lock`, `subprocess`); callers hold the lock.

**Mode.** `is_bridge(root) -> bool`: `not (root / ".git").exists()`. In bridge mode no git command is ever run, even if an enclosing directory is a git repository.

**Blob id.** `blob_sha(data: bytes) -> str`: `hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()` (the git object id; it detects transport corruption, it is not a security boundary).

**Tree file** (written by the bridge): JSON `{"commit": "<40 lowercase hex>", "entries": [{"path": str, "mode": str, "sha": "<40 lowercase hex>", "size": int}, ...]}`. Opened with `O_NOFOLLOW|O_NONBLOCK`, regular file, read capped at 8 MiB, at most 100,000 entries; anything else (wrong type, non-hex sha, negative size, duplicate path) is `error: invalid tree file: <reason>`. Entries failing `scope.in_scope` are ignored. An in-scope entry with `mode != "100644"` or `size > 65_536` is **remote-skipped**: reported on stderr as `skipped <path>: <reason>` and left untouched (local file, pin, plan). A tree that reports a size smaller than the blob is not detected by the entry check; the blob's sha check then fails and the whole `apply` fails closed with the corrupt-blob error (nothing written).

**State file** `.aoast/sync-state.json`, local only, opened with `O_NOFOLLOW|O_NONBLOCK`, written with `repo.write_bytes_atomic`, read capped at 1 MiB, strictly validated: `{"version": 1, "commit": "<40 hex>" | null, "entries": {path: sha}, "conflicts": {path: sha | null}, "skipped": [path], "pending": null | {"base": commit, "changes": {path: sha | null}}}`. **Every path in `entries`, `conflicts`, `skipped` and `pending.changes` must satisfy `scope.in_scope`**, every sha is 40 lowercase hex; a violation is the invalid-state error. Missing file = no snapshot. Invalid file: `error: invalid sync state .aoast/sync-state.json: <reason>; delete it and run the pull steps again`. (`conflicts` maps a path to the remote sha at conflict time, null when the remote had deleted it.)

**Local view.** `_scan(root) -> tuple[dict[str, str], list[str]]` (it applies the same `repo` directory guards before listing `memory/`): for every file named like an in-scope path (`memory/*.md`, `memory/archive/*.md`, `.aoast/config.toml`) that is a regular file of at most 65,536 bytes (`lstat`, capped read) map path to `blob_sha`; any other file of such a name (symlink, FIFO, directory, oversized) is returned in the **local-skipped** list and is untouched by `apply` and `plan`. `local_changes(root) -> list[str]` (public): sorted paths whose local sha differs from the pin (including pinned paths now absent), plus local-skipped paths, minus paths in `conflicts`. `waiting(root) -> list[str]` (public) is the set `plan` sends: `local_changes` minus local-skipped paths, minus paths failing `scope.is_publishable`, minus every unit (below) that has a path in `conflicts`, in the state's remote-skipped list, or local-skipped; `plan` and `check` both use it, so what `check` calls waiting is exactly what `plan` would send. A **unit** is the note id of `memory/<id>.md` and `memory/archive/<id>.md` together (an archive is a delete plus a put and must never go out half), or the config path alone.

**`need(root, tree_file) -> str`** (JSON text): `{"commit": c, "fetch": [sha, ...]}`, the sorted unique remote shas for exactly the paths `apply` will write under rule 2 below (remote non-skipped entries with `r != l` and `l == b`, `r` not none).

**`apply(root, tree_file, staging_dir) -> str`**. Staging holds one regular file per blob named by its 40-hex sha; aoast opens `<staging>/<sha>` only for a sha that fullmatches `[0-9a-f]{40}` (never a name taken from the tree), with `O_NOFOLLOW|O_NONBLOCK`, reads at most 65,537 bytes, and requires `blob_sha(data) == sha`. For each in-scope path in the union of remote, local and pinned, excluding remote-skipped and local-skipped paths, with `r` remote sha, `l` local sha, `b` pinned sha (none = absent):
1. `r == l`: agreed; pin `r`.
2. `l == b` (only the remote changed): take the remote: write the verified blob (`repo.write_note_bytes`, or `repo.write_bytes_atomic` for the config) or, when `r` is none, delete (`repo.remove_note_file`, or `os.unlink` for the config); pin `r`.
3. `r == b` (only local changed): keep local; pin unchanged (pending for `plan`).
4. otherwise (both changed differently): conflict. Keep local, pin unchanged, `conflicts[path] = r`.

**Unit rule (after the four rules, per unit):** when any path of a unit is a rule 4 conflict, no path of that unit is written or deleted, and every other path of the unit with `r != l` is also recorded as a conflict with `conflicts[path] = r` (pin unchanged); paths with `r == l` still agree. So a remote archive plus a local edit, or the reverse, never leaves both copies on the disk or on the remote.

Every blob needed for a rule 2 write is read and verified **before** the first write; a missing or mismatching blob is `error: staging blob <sha> for <path>: <missing|corrupt>` with nothing written. Then `commit` = the tree's commit, `conflicts` = this run's conflicts, `skipped` = this run's remote-skipped paths. Output: `Applied <n> remote changes, <k> conflicts.` (`n` = rule 2 writes and deletes) plus one `conflict <path>` line per conflict. `apply` is idempotent: with the same inputs a rerun changes nothing, so a crash between the writes and the state write is recovered by running it again (documented edge: a file the user edits between the crash and the rerun becomes a conflict, which is reported, never lost).

**`plan(root) -> str`** (JSON text). Requires a snapshot (`commit` not null), else `error: no remote snapshot yet: run the pull steps first`. Candidates: `waiting(root)` (an unreadable local note is never pushed; a unit with a conflict or a skipped path is held whole). Output `{"base": commit, "message": "Sync <count> changes", "changes": [{"op": "put", "path": p, "sha": s, "size": bytes, "mode": "100644"} | {"op": "delete", "path": p}, ...]}` sorted by path, `count = len(changes)`; with no changes `"changes": []` and the bridge stops. The plan is stored as `pending` (`changes`: path to sha, null for delete). `put` sends the bytes of the local file, which the bridge reads itself and must compare to `sha` before creating the blob; on a mismatch (the file changed after `plan`) the bridge aborts and runs `plan` again.

**`done(root, commit) -> str`**: `commit` must fullmatch 40 lowercase hex; requires `pending`, else `error: no pending plan: run ./aoast sync plan first`; requires `pending.base == state.commit`, else `error: stale plan: pull again and run ./aoast sync plan` (an `apply` after the plan moved `commit`); sets each pin from `pending.changes` (delete removes it), `commit` to the given commit, clears `pending`. Output `Synced <n> changes.`. A bridge whose ref update was rejected as not-a-fast-forward does **not** call `done`; it starts over with a fresh tree (`need`, `apply`).

**`resolve(root, path) -> str`**: `path` must be in `conflicts`, else `error: no conflict on <path>`; it resolves the whole unit: every path of the unit in `conflicts` gets its pin set to `conflicts[path]` (removed when null) and leaves `conflicts`; the local files now differ from the pins, so the next `plan` pushes the owner's version of the whole unit (instance: local edit of X.md, remote archive of X: after `resolve` the plan is `put memory/X.md` plus `delete memory/archive/X.md`, a clean unarchive that keeps the local edit; instance: local archive of X, remote edit of X: `delete memory/X.md` plus `put memory/archive/X.md`). Output `Resolved <path>: your version goes out with the next plan; the remote version stays in the remote's git history.` It never touches files.

**Bootstrap.** An empty or partial folder: the bridge fetches the whole tree and writes **only the out-of-scope files** (the tool under `.aoast/tool/`, `aoast` with its executable bit, `.aoast/manifest.json`, `README.md`, `.gitignore`); the scope files (`memory/`, `.aoast/config.toml`) arrive through `need` and `apply` like any pull, so existing local notes are compared, not overwritten: equal ones agree, a differing one becomes a held conflict, local-only ones wait for `plan`. After bootstrap the tool files are never synced again (`upgrade` is out of scope).

## 4. `sync.py`, `maintain.py`

- `sync.pull(root)`: when `bridge.is_bridge(root)` return `None` first. `sync.publish(root, rel_paths, message)`: when bridge, return `warning: saved locally, not synced yet (bridge mode: the bridge must run ./aoast sync plan)` (deliberately not the git-mode text, so the guide's promise that the next write pushes it is not read as true here). These are the only entry points `cli.py` and `maintain.py` use (`sync.pull` at seven sites, `sync.publish` at four in `cli.py`), so every command inherits the mode without touching those sites. `sync.push_pending` is reached only from the git path.
- `maintain.check_repository` in bridge mode runs **no git at all** (`_classify_pending`, `_ahead_behind`, `_sync_problem`'s push are all skipped): `check` reads the state once; when it is invalid it emits the invalid-state line below and skips the rest of the bridge branch. Otherwise candidates are `bridge.local_changes(root)`; each failing `scope.is_publishable` (a symlink, an oversized or unreadable file) is the existing `uncommitted <path> (not saved: not a valid note)` problem; valid ones are not published by `check`. `_sync_problem` changes to `-> tuple[str | None, list[_Problem]]` (git mode returns zero or one problem as today). In bridge mode it returns, in this priority: `unsynced: never synced with the remote` (no snapshot; nothing else from the bridge branch); else `unsynced: <n> changes waiting for the bridge (see docs/bridge-protocol.md)` where `n = len(bridge.waiting(root))` when non-zero, plus one `conflict <path>: changed locally and on the remote (./aoast sync resolve <path> keeps your version)` per `conflicts` entry (no double count: `local_changes` excludes conflicts), plus one `held <path>: its remote entry is skipped (not a regular note file); an owner must fix it` per path in the state's `skipped` list. An invalid state file is reported as `unsynced: invalid sync state (delete .aoast/sync-state.json and run the pull steps again)` and does not make `check` fail. Next lines (the report prints the first problem's): `conflict` -> `./aoast sync resolve <path>`; `unsynced: never synced` -> `run the pull steps in docs/bridge-protocol.md`; other `unsynced` -> `./aoast sync plan`; `held` -> `see docs/bridge-protocol.md`. No `conflict`, `unsynced` or `held` line points to `./aoast check`. `check` only sees the local view; the guide says so.

## 5. `cli.py`, `guide.py`

New command `sync` with five subcommands, each under `lock.hold(root)`, each refusing outside bridge mode with `error: sync commands are for hosts without git; this clone syncs by itself`: `sync need <tree-file>`, `sync apply <tree-file> <staging-dir>`, `sync plan`, `sync done <commit>`, `sync resolve <path>`. Output goes to stdout as the functions return it; `skipped` lines to stderr. `guide.py` gets one line: `Hosts without git: the bridge runs the sync steps in docs/bridge-protocol.md after each write, and check shows only the local view and what is waiting.` (the git-mode lines stay unchanged).

## 6. `docs/bridge-protocol.md`

For the bridge author: the tree file format, the exact order (pull: tree, `need`, fetch blobs by sha into a staging folder, `apply`; push: `plan`, compare each `put` with its sha and abort and re-plan on a mismatch, create blobs, tree with `base_tree`, commit with parent `base`, update the ref without force, `done <commit>`), bootstrap (out-of-scope files written by the bridge, scope files through `apply`), stale-head behaviour (never force; start over with a fresh tree), the conflict state and `resolve`, the caps, and what is left to the bridge (authentication, retries, the connector calls). Plus links from `README.md`, `docs/architecture.md`, `docs/getting-started.md`; `docs/bootstrap.md` states that a Dots agent runs the bridge steps instead of cloning or pulling; `docs/assumptions.md` gets the new Dots fact (shell cannot clone or push; the GitHub connector can; reported by the Dots agent, 2026-12-04).

## 7. Tests

`tests/bridge_fake.py`: a fake bridge that plays the connector with a local bare git repository (`git hash-object`, `mktree`, `commit-tree`, `update-ref` with an expected old value): `fetch_tree`, `read_blob`, `push(plan)` (rejects a stale base like the connector would).
`tests/test_scope.py`: path classification, the bare root-level `<id>.md` returns `None`, `is_publishable` cases.
`tests/test_repo.py`: `write_note_bytes` and `remove_note_file` including the symlinked-directory refusal.
`tests/test_bridge.py`: each `apply` rule 1 to 4 on a concrete instance; remote delete and remote archive; conflict held and excluded from `plan` **with its pair** (scenario: local archive of X, remote edit of X: `plan` sends neither path; and the mirror: local edit of X, remote archive of X: `apply` writes no archive copy and records both paths as conflicts); `resolve` then `plan` pushes the owner's version of the whole unit (both instances above); `waiting` equals what `plan` sends, including a remote-skipped unit and a local symlink at X.md with a new archive/X.md (nothing goes out); scenario (b) bootstrap with a differing local note; crash-rerun idempotency; `done` after a later `apply` is the stale-plan error; `done` without `plan`; skipped entries (remote mode and size; a local symlink or oversized local file is never deleted remotely); state-file path validation; `blob_sha` equals `git hash-object`.
`tests/test_e2e.py`: `test_bridge_store_to_fresh_restore_e2e` through the launcher: a git-mode clone seeds the remote, a plain folder is bootstrapped by the fake bridge, `store` and `archive` run in it (stderr shows the bridge warning), the bridge pushes the plan, a second plain folder pulls and `search`, `get` find the note and the archive; then a stale-head push is rejected leaving the remote unchanged, and a fresh pull plus plan succeeds.
`tests/test_check.py`: bridge-mode `check` prints `unsynced`, `conflict`, `held`, `uncommitted`, an invalid state file as a line (not a failure), the Next lines of section 4, and never runs git: `gitsync.run_git` and `subprocess.run` are monkeypatched to raise, in a folder inside an enclosing git repository.
`tests/test_sync.py`: in bridge mode `pull` returns `None` and `publish` returns the bridge warning with `aoast.sync.run_git`, `aoast.gitsync.run_git` and `subprocess.run` patched to raise.

## 8. Trust boundary

The tree file, the staging folder, the state file and the commit id come from the bridge side, which is as trusted as the agent running it. They are still validated, because a connector response can be corrupt or hostile:

| Path | Disposition | Abuse-case test |
|---|---|---|
| Tree path escapes scope (`..`, absolute, bare `<id>.md`, other dirs) | constrained: only `scope.in_scope` paths are used | tree with such paths writes nothing outside scope |
| Symlink, executable or oversized entry in scope | constrained: remote-skipped, reported, untouched | skipped-entry tests |
| Local symlink or oversized file with a scope name | constrained: local-skipped, never read, never pushed as a delete | local-skip test |
| Staging file name used as a path | removed: validated 40-hex sha, content-addressed | traversal-named staging file never opened |
| Staging symlink or FIFO | constrained: `O_NOFOLLOW`, `O_NONBLOCK`, regular check, capped read | FIFO and symlink staging tests |
| Huge or symlinked tree or state file, huge entry count, huge blob | constrained: `O_NOFOLLOW`, 8 MiB, 1 MiB, 100,000 entries, 65,536 bytes | bound tests |
| Corrupt, substituted or too-small-size blob | constrained: sha check before any write; whole `apply` fails closed | corrupt-blob test |
| State file paths or shas outside scope or malformed | constrained: validated on load, invalid-state error | corrupt-state test (no put or delete outside scope is ever planned) |
| Hostile commit id on `done`, stale plan | constrained: 40-hex `fullmatch`, `pending.base == commit` | invalid-commit and stale-plan tests |
| Plan message or paths reaching a connector call | constrained: in-scope names, fixed message text | plan output test |

## 9. Out of scope

The bridge itself and its authentication; take-theirs and merge recovery (spec 4f, both modes); `upgrade` of the tool inside a bridge folder; syncing anything outside the three scope patterns; search changes (spec 4g); `check` seeing remote changes without a bridge run; refactoring `maintain.py` beyond moving the scope helpers and the `_sync_problem` return type.

## 10. Acceptance

- `./verify` and `scripts/prepush-fast.sh` pass (judge: their exit codes, on the committed tree).
- `rg -n "_is_publishable_candidate|_parse_candidate_note_id|_validate_note_file|_is_valid_config_candidate|_CONFIG_REL" src tests` matches nothing (the old names are gone everywhere; judge: the command).
- `rg -n "import subprocess|gitsync|run_git" src/aoast/bridge.py src/aoast/scope.py` matches nothing (judge: the command).
- Every abuse-case test in section 8 exists and passes. Contract tests (pass on the old code through the moved helpers): the existing `tests/test_check.py` cases.
- The e2e scenario in section 7 passes through the launcher (the tester checks it fails if `done` is skipped or the stale-head rejection is ignored).
- Mutation check by the tester in a scratch copy: break each of `apply` rules 1 to 4, the pre-write blob check, the unit rule in `apply`, `waiting`, `resolve` of a whole unit, the `done` staleness check, and the no-git guarantee of `check`, and name the failing test for each.
- Docs: the architect reads `docs/bridge-protocol.md` against the code at final review.

## 11. Claims about existing code (gate step 9)

| Claim | Where | Verified |
|---|---|---|
| `sync.pull` has 7 call sites and `sync.publish` 4 in `cli.py`; `maintain.py` calls `sync.pull`, `sync.publish`, `sync.push_pending`, `git ls-files`, `run_git` (`_ahead_behind`) | `cli.py:159,190,220,247,254,266,274` / `172,205,225,277`; `maintain.py:40-60,252-263,279,310,313` | read; confirmed by the consultant |
| No test references the five helpers being moved | `rg` over `src tests` | probed: only `maintain.py` |
| The tool lives in the repository at `.aoast/tool/aoast/`; `find_root` is `PACKAGE_DIR.parents[2]` | `repo.py:17-22`, `git ls-files` of `majel-memory` | read, probed |
| Atomic write with an exclusive temp file | `repo.py:173-184` | read |
| `lock.hold` opens `root/.aoast` (`O_DIRECTORY\|O_NOFOLLOW`) and flocks it; needs no `.git` | `lock.py:16-49` | read |
| Existing e2e and unit tests use git repositories only, so none enters bridge mode | `tests/helpers.py`, `tests/test_e2e.py:34-60` | read; confirmed by the consultant |
| `_parse_candidate_note_id` accepts a bare `<id>.md` via `removeprefix`, unreachable from `git ls-files -- memory` | `maintain.py:75-81` | read |
| The index picks up files written by `apply` (size, mtime, listing) | `index.py:233-241,332-341` | read: `index.py:233-241,332-341` compares `(size, mtime_ns)` per note and re-parses on a difference; a rewritten file gets a new mtime; the e2e scenario (search after `apply`) is the proof |
