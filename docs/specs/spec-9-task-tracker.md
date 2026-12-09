# Spec 9: small task tracker

## 0. Status

LOCKED. Branch `develop`, main checkout. Context id `aoast-spec9-tasks`. Requested by Majel (the owner's assistant) under the owner's standing authorization.

**Scope (files that may change):** `src/aoast/notes.py`, `src/aoast/index.py`, `src/aoast/commands.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, new `src/aoast/tasks.py`, `tests/test_notes.py`, `tests/test_index.py`, `tests/helpers.py`, new `tests/test_task.py`, new `tests/test_e2e_task.py`, `README.md`, `docs/architecture.md`, `docs/how-this-is-built.md`.

**Does not touch:** `maintain.py`, `scope.py`, `repo.py`, `sync.py`, `bridge.py`, `relations.py`, `tests/test_e2e.py`, search ranking and ordering (Majel decided tasks stay visible in `search` and `recent` and carry a status label, so `Hit` and the search SQL do change, section 3a).

Public test seams: `tasks.add_task`, `tasks.change_status`, `tasks.list_tasks`, `commands.get_note`, `index.tasks`, `notes.parse_note`/`render_note`, and the CLI through the launcher.

## 1. Why

Majel needs a portable project backlog that points at the notes explaining decisions. It must not copy her ChatGPT activity. It needs a simple list, three states (Planned, In progress, Done), stable ids, task-to-note links, no board, no external tracker sync, and portable records with rebuild and sync behaviour covered.

Design: **a task is a note with one new optional front-matter key `status`.** Git sync, bridge sync, scope validation, `check`, archive, supersede, ids, index rebuild and the `relations:` block (spec 8) already work on notes, so a task gets stable ids, portable Markdown, sync, rebuild and task-to-note links without a second store. Task-to-note links are ordinary relations (`relate <task> <note> --kind rationale`).

Rejected:
- A separate `tasks/` directory: `scope.py`, `repo.py`, `sync.py`, `bridge.py`, `maintain.py` and the index would all need a second path family (about double the sync/check surface for a "small" feature).
- A tasks file with many rows: one more merge-conflict-prone file; per-task files merge cleanly.
- Status in a tag (`planned`): tags are free text that anyone can edit with `edit --tag`; a typed key is validated.
- Hiding tasks from search: Majel decided tasks stay visible in `search` and `recent`, labelled with their status.
- A board, due dates, priorities, assignees, external sync: out of scope by the brief.

Accepted trade-offs: tasks appear in `search` and `recent` (they are notes, labelled with their status so they stay distinguishable) and a state change bumps `updated`, so tasks being worked on take slots in `recent` (default limit 10); accepted. Two clones changing the same task concurrently conflict on `status:`/`updated:` and follow the existing diverged-sync path (owner resolves); no new handling. An older aoast copy reads a note with `status:` as unreadable (same accepted rollout limit as specs 7 and 8): every clone and bridge folder must run this version before the first `task add`. The guide and `docs/architecture.md` say so.

## 2. `notes.py`: the `status` field

- `TASK_STATUSES = ("planned", "in-progress", "done")`. Add `status` to `_ALLOWED_KEYS`. `Note` gets `status: str | None = None` (after `relations`).
- Parse: `status: <value>`; a value outside `TASK_STATUSES` is `AoastError(f"{source}: invalid status {value!r}")`. An empty value (`status:`) is the same error. Duplicate key is already rejected by `_add_field`.
- Render: after `expiry`, before `superseded_by`: `status: <value>` only when not None.
- `replace` already carries the field in `edit_note`, `supersede_note`, `relate`, `unrelate`; no change there.

## 3. `index.py`: schema v5, task query

- `note` table gains `status TEXT`; `CREATE INDEX idx_note_status ON note(status)`; `PRAGMA user_version = 5`; `SCHEMA_VERSION = 5` (a v4 cache is rebuilt by the existing mismatch path). `_insert_note_rows` stores `note.status`.
- `@dataclass(frozen=True) class TaskRow: id, short, title, status`.
- `index.tasks(root, statuses: Sequence[str], limit: int) -> tuple[list[TaskRow], int]` returns up to `limit` rows and the total matching count. Active (non-archived) notes only, because the index holds only active notes. Order: `in-progress`, then `planned`, then `done`; within a status by `id` ascending (UUIDv7 is creation-time ordered, so oldest first, stable). Two statements at most (rows, count) plus the listed-ids lookup for short ids; no per-row Python note load. Expiry is ignored (a task is not hidden by an expiry date).

### 3a. Status label in search and recent
`Hit` gets `status: str | None` (last field, default None). `_rows_to_hits` has EIGHT SQL feeders: `_SEARCH_SQL`, `_SEARCH_CHAIN_SQL`, `_PARTIAL_SEARCH_SQL`, `_PARTIAL_SEARCH_CHAIN_SQL`, `_RECENT_SQL`, `_BACKLINKS_SQL`, `_PREDECESSORS_SQL`, `_SAME_TITLE_SQL` (all through `_query_rows`). ALL eight select `note.status` as the LAST column (the code reads `row[5]`, `superseded_by`, by position in `_order_search_rows` and `_emit_with_successors`, so nothing may shift); `_HitRow` becomes a 7-tuple and `_rows_to_hits` unpacks it. A feeder left at six columns raises an unpack error (in `_duplicate_title_warnings` that is a crash, not an `AoastError`); a test must run `get` (backlinks, predecessors) and a store with a duplicate title. `commands._format_hits` prints `  (task: <status>)` after the tags part and before the `(superseded by ...)` part, built by a small helper `_task_label(hit) -> str` (empty string without status) so `_format_hits` gains no branch; a note without status prints exactly as before (contract test, passes on old code). Ranking, ordering and limits are unchanged. Read each SQL statement before editing; chain emission (`_emit_with_successors`) must carry the status of every emitted note.

## 4. `commands.py` and the new `tasks.py`

`NewNote` gets `status: str | None = None`; `store_note` passes it into the `Note`. `commands.get_note` prints `status: <value>` directly after the `tags:` line when the note has one, built by a helper `_status_lines(note) -> list[str]` (empty list without status) spliced in with `lines.extend`, so `get_note` gains no branch (CodeScene: its complexity is already about 8, limit 9). Likewise `render_note` adds the line through a one-line helper or an existing-style conditional that keeps its complexity at or below 8; run `cs check` on `notes.py` and `commands.py` before reporting.

New module `src/aoast/tasks.py` (one responsibility: task commands; `commands.py` is past its cohesion limit, same reasoning as spec 8 Amendment 1). Each function has at most 4 arguments.

### 4.1 `add_task(root, title, tags, body) -> StoreResult`
Validate like `store`; `body` None, empty or whitespace-only means the body is the title (a note body must not be empty). Calls `commands.store_note` with `status="planned"`. No expiry option.

### 4.2 `change_status(root, prefix, verb) -> StoreResult`
`verb` is one of `start`, `done`, `reopen`:

| verb | new status | allowed from |
|---|---|---|
| start | in-progress | planned |
| done | done | planned, in-progress |
| reopen | planned | in-progress, done |

Resolve the prefix like `edit`. Archived: `AoastError("<short> is archived; run ./aoast unarchive <short> first")`. Not a task (status None): `AoastError("<short> is not a task; create one with ./aoast task add \"<title>\"")`. Current status equals the new status: no write, result `written=()` (CLI prints `Already <status>: <short>`). Current status not allowed (`start` on done; the others cannot fail this way): `AoastError("<short> is <status>; cannot <verb>")`. Otherwise write with `replace(existing, status=new, updated=now truncated)` and return `StoreResult(written=(id,))`.

Superseded tasks: not special. `list` shows them with `(superseded by <short>)` after the title, and `change_status` does not refuse them (same as `edit`). A task with an expiry is still listed; `check` reporting it as expired is intended.

Archived check: reuse the archived check already in `commands.py` (`_check_not_archived`), made public by dropping the underscore and updating its callers in `commands.py`; do not add a third copy. `relations.py` keeps its own and is not touched.

### 4.3 `list_tasks(root, status, limit) -> Output`
`status` is `open` (planned and in-progress, the default), `all`, or one of the three statuses. Refresh the index (skipped-note warnings pass through like `recent`). Lines: `<short>  [<status>]  <title>` (title via `clean_title`), then `and N more` when total > limit, then `Next: ./aoast get <first short>`. Empty: `No tasks.\nNext: ./aoast task add "<title>"`. Default limit 20; `--limit` must be 1 to `index.MAX_LIMIT` (50). `list` pulls like `recent`.

## 5. `cli.py`, `guide.py`, docs

`task` subparser with subcommands `add <title> [--tag T]... [--body TEXT|-]`, `list [--status open|all|planned|in-progress|done] [--limit N]`, `start <id>`, `done <id>`, `reopen <id>`. The `task` subparser is required (bare `task` is an argparse usage error) and its handler dispatches through a dict of subcommand to function, like `_dispatch`, never an if/elif chain (CodeScene complexity). Handlers hold the lock, pull, run the command, publish `memory/<id>.md` with the commit message `Task add <short>: <title>`, `Task start <short>`, `Task done <short>`, `Task reopen <short>`, and print `Next: ./aoast get <short>`. `add` prints `Added <short>: <title>`; status changes print `Started|Finished|Reopened <short>: <title>`. `list` does not publish. `guide.py` adds a `task` line, a linking line (`relate <task> <note> --kind rationale`) and the rollout rule (run this version in every clone and bridge folder before the first `task add`); update the existing line saying commands sync by themselves, and the command list in `docs/how-this-is-built.md`. `README.md` and `docs/architecture.md` document the field, the commands and the rollout rule; `docs/how-this-is-built.md` gets the spec 9 line. The measured numbers go into `docs/architecture.md` at acceptance.

## 6. Tests (synthetic notes only)

`tests/test_task.py`, `tests/test_e2e_task.py` (launcher scenarios; `tests/test_e2e.py` is already past 600 lines), helpers in `tests/helpers.py` (extend `short_id`, which asserts a `Stored ` first line, to accept `Added `; no near-copy; keep each scenario function under 70 lines). The e2e file location follows the spec 8 precedent (`tests/test_e2e_relate.py`), because `tests/test_e2e.py` is past CodeScene's growth limit; AGENTS.md names `tests/test_e2e.py` and this is the accepted exception:
- `tests/test_index.py` literals that pin `user_version == 4` (lines 491, 503, 530, 584) become `index.SCHEMA_VERSION`/5; the v3-to-current test at 578-584 stays and a v4-to-v5 rebuild case is added.
- parse/render round trip of `status`; invalid and empty value rejected with the full message; a note without status renders unchanged (byte-identical, a contract test that passes on the old code).
- add: stores `planned`, body defaults to the title, tags kept; validation errors.
- change_status: every allowed transition; every disallowed one with the exact message; identical-status no-op writes nothing (bytes and mtime equal); non-task and archived errors; `updated` bumps; title, tags, body, relations unchanged after a transition.
- list: default `open` order (in-progress before planned, oldest first), `all`, a single status, limit with `and N more`, archived tasks absent, expired task still listed, empty output; v4 cache rebuilt to v5 and cache deletion gives the same list.
- `get` of a task shows `status:`; `edit` and `supersede` keep the status; a task linked with `relate --kind rationale` shows the relation and the target shows the incoming one.
- search and recent show `(task: <status>)` for a task and nothing for a plain note, including a task reached as a successor in a supersession chain.
- **Bridge recovery scenario (Majel's acceptance check, required):** in bridge workspace A create a synthetic task, relate it to a synthetic note (`--kind rationale`), `task start` it, publish through the FakeBridge. Bootstrap an EMPTY workspace B from that remote tree (`bridge_pull(..., bootstrap=True)`), copying no file or index from A. Through the launcher in B: `get <task>` shows the same task id, `status: in-progress` and the linked note id; `task list` shows the task; `check` is clean.
- e2e through the launcher: add, start, relate to a note, done, list; git clone pull/list; bridge folder via the FakeBridge pull/push/list; a second clone sees the changed status.
- Required mutation pass (message-only and literal-pin mutants included): transition table row dropped, no-op check removed, no-op check moved after the allowed check, `reopen` refused from in-progress, `start` allowed from done, no-op writes, status not carried by edit, list order swapped, `and N more` count off by one, limit ignored, default `open` includes done, status not rendered, version constant not bumped.

## 7. Trust boundary

Task titles, bodies and tags come from the agent or the owner and are handled by the existing note validators; `status` is a closed set parsed from a note file that may come from another clone, so a bad value makes the note unreadable like any bad front matter (never a crash). `list` output uses `clean_title`. No new path, network or subprocess use. Abuse-case tests: a hand-written note with `status: bogus`, `status:` empty, and a duplicate `status` key are each rejected by parse and reported unreadable by `check` (contract tests on the existing unreadable path).

## 8. Out of scope

A separate tasks store, boards, due dates, priorities, assignees, subtasks, task numbering, external tracker sync, hiding tasks from `search`/`recent`, converting an existing note into a task (relate it instead), changing any other command. A follow-up could add `task adopt`; not now.

## 9. Acceptance

1. `./verify` passes (judge: the command output; baseline 376 tests).
2. `scripts/prepush-fast.sh` passes after the commit (judge: its exit code; includes CodeScene `cs delta`).
3. Tester runs the section 6 mutation pass in a scratch copy and reports every mutant killed by a named test; the architect spot-checks mutants too.
4. Tester measures at 5,000 notes with 200 tasks against a HEAD snapshot: first build, `task list`, and a two-word `search`; build and search must stay within 10% of HEAD, `task list` within 10% of `recent` measured the same way (whole launcher command, warm index, no remote so no fetch). Numbers go into `docs/architecture.md`.
5. Placement: tester checks `tasks.py` has no function with more than 4 arguments and that `commands.py` gained only: `NewNote.status` and its pass-through in `store_note`, `_status_lines`/`_task_label` helpers and their use in `get_note`/`_format_hits`, and the public `check_not_archived` rename.
6. Sonar gate OK and zero open issues on the pushed sha (architect reads `search_sonar_issues_in_projects`).

## 10. Claims about existing code (gate step 9)

| claim | where | verified how |
|---|---|---|
| `_ALLOWED_KEYS`, `_REQUIRED_KEYS`, render order, `Note` fields | `notes.py:25-70`, `render_note` | read |
| `note` table, `_insert_note_rows`, `SCHEMA_VERSION = 4`, `PRAGMA user_version = 4` | `index.py:20-75`, `341-382` | read |
| `NewNote`, `store_note` (body must be non-empty) | `commands.py:32-124`, `notes.py` `_validate_body_size` | read |
| `edit_note` rebuilds with `replace` and rejects archived notes | `commands.py:156-188` | read |
| CLI handler shape (lock, pull, publish, Next line) | `cli.py:211-235`, `300-345` | read |
| Sync and bridge scope is only `memory/<id>.md` and config, so a status field on a note syncs with no change | `scope.py:12-35` | read |
| `tests/test_index.py` pins `user_version` 4 at 491, 503, 530, 584 | grep `user_version` tests | probed |
| `get_note` line order: id, title, tags, created, updated, archived, expiry | `commands.py:436-458` | read |
| `tests/test_e2e.py` is 696 lines | spec 8 claim table | read at spec 8 lock |

## 11. Lock record

Baseline at lock (HEAD e030097): `./verify` passes, 376 tests. Scratch files go in the gitignored `.tmp/`. Consultant pre-lock review done (3 high, 7 medium, 5 low findings, all dispositioned in this text: eight SQL feeders of `_rows_to_hits`, equivalent mutant replaced, acceptance 5 lists every `commands.py` touch, CodeScene branch-free helpers and dict dispatch, superseded tasks, reopen from in-progress, concurrent-change outcome, e2e file precedent, measurement definition, limit cap, helper reuse). Client decisions (Majel m_12124): tasks as notes, visible and status-labelled in search and recent, no due date or priority, state commands reject ordinary notes, bridge recovery scenario required. Architect additions: `reopen` from in-progress, superseded tasks listed with their suffix. No second consultant round: no fix changed a rule the consultant had not seen except `reopen` and the superseded rule, both walked through the transition table by the architect.

## Amendment 1 (architect, after the tester pass)

Decisions that govern where they differ from sections 3 and 5:
1. `index.TaskRow` has a fifth field `superseded_by: str | None = None`, so `list` can print the `(superseded by <short>)` suffix required by section 4.2 without a per-row note load.
2. `task add` also accepts `--tags` (comma-separated), reusing the existing tag collector like `store`; README documents it.
3. The measured numbers for acceptance 4 go into `docs/architecture.md` at acceptance (tester: first build 0.95x, two-word search 1.02x, `task list` 1.01x of `recent`, 5,000 notes with 200 tasks).
