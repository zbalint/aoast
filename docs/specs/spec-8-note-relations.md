# Spec 8: typed note relations

## 0. Status

**LOCKED.** Context id: `aoast-spec8-relations`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Edit `src/aoast/notes.py`, `src/aoast/index.py`, `src/aoast/commands.py`, `src/aoast/maintain.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, `docs/architecture.md`, `docs/how-this-is-built.md`, `README.md`, `tests/test_notes.py`, `tests/test_index.py`, `tests/test_e2e.py`, and create `tests/test_relate.py`. Contingent (section 10): `tests/test_e2e_relate.py` and `tests/helpers.py`, only if the CodeScene gate rejects growth of `tests/test_e2e.py`.
Does not touch `bridge.py`, `scope.py`, `repo.py`, `sync.py`, `gitsync.py`, `config.py`, `lock.py`, `scaffold.py`, `queryterms.py`, the template, `docs/bridge-protocol.md`, `.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `notes.parse_note`/`render_note`, `commands.relate_notes`/`unrelate_notes`/`get_note`/`edit_note`/`supersede_note`, `index.relations_in`, `maintain.check_repository`, `cli.main`, and the launcher process (e2e).

## 1. Why

The owner's assistant (the first user of aoast) finds a decision note and wants to follow a link to its rationale or to an earlier experiment without guessing another search query. Today the only link is `[[id]]` inside the body: it is untyped, it cannot be added without editing the prose, and `get` cannot say why two notes are connected.

Decided (the assistant's brief, owner's authority; architect's design, 2026-12-09):
- **One optional front-matter block `relations:` on the note the link starts from, no new file.** The note file is the only source: the index is a cache, and git sync and bridge sync already carry files, so rebuild and sync need no new code. On GitHub the front matter renders at the top of the file, so each link and its explanation are readable there. Rejected: a separate links file (a second thing to sync), body lines (edits the searchable body, `edit --body` would erase them), a repeated key per relation (the parser rejects duplicate keys), a flow list with the explanation inline (free text contains commas).
- **Fixed kinds `rationale`, `evidence`, `related`.** `rationale` and `evidence` are directional: `A` has `rationale -> B` means B explains A, and `A` has `evidence -> B` means B is evidence for A. `related` is one symmetric relationship: A related B and B related A are the same thing and are shown once.
- **Optional one-line explanation** per relation.
- **`get` shows outgoing and incoming relations.** Incoming ones come from the index, like `linked from:`.
- **At most 20 outgoing relations per note** (the assistant expects a handful; the cap keeps the file and `get` small).
- **`relate` adds or replaces, `unrelate` removes.** At most one relation per target on one note: `relate` on a target that already has one replaces its kind and explanation.
- **No search ranking change, no migration of `[[id]]` links, supersession stays separate** (its own fields, its own commands; `get` shows both).
- **Old notes need no migration.** Notes without `relations` parse and render exactly as before. An older aoast copy rejects a note with the block as unreadable (unknown front-matter key), so every clone and bridge folder must run this version before the first `relate`; `upgrade` is deferred. Rollout decision (architect, accepted limit with documentation, as in spec 7; the owner's assistant is the only client): no guard is built; the guide and `docs/architecture.md` say the new version must run in every clone and bridge folder before the first `relate`.

## 2. `notes.py`: the model and the file format

1. `Note` gains `relations: tuple[Relation, ...] = ()` (after `supersede_reason`; the default keeps every constructor call valid). `Relation` is a frozen dataclass `(kind: str, target: str, why: str | None)`; `target` is a full canonical id. `RELATION_KINDS = ("rationale", "evidence", "related")` and `MAX_RELATIONS = 20` are public constants.
2. File format. After `supersede_reason` (so the order is id, title, tags, created, updated, expiry, superseded_by, supersede_reason, relations), only when `note.relations` is not empty:
   ```
   relations:
     - rationale 019a0000-0000-7000-8000-000000000001 - why text
     - related 019a0000-0000-7000-8000-000000000002
   ```
   One item per line: two spaces, `- `, the kind, a space, the full id, then optionally ` - ` and the explanation. Items keep their stored order. A note without relations renders byte-for-byte as before.
3. `parse_note` rules. Item lines are detected **before** the `key: value` parse (an explanation may contain `: `). The block key is `relations` with an empty value (`relations:`; a trailing space, `relations: `, is the existing empty-value form and is accepted; render never writes it). Item grammar, one regex for the shape: `^  - (\S+) (\S+)(?: - (.+))?$` (two spaces, `- `, kind, one space, id, optionally ` - ` and the explanation; a trailing space after the id or a missing id does not match). Errors, each prefixed `{source}: ` and tested by their full text:
   - an item line directly after `relations:` or after another item is read as an item; a line that starts with a space and does not match the item shape, an item line anywhere else (before the block, after another key, after a blank line), and a blank line inside the block: `malformed relation line {line!r}`;
   - `relations:` followed by no item: `empty relations block`; `relations: []` or any other non-empty value: `malformed relations {raw!r}`;
   - the kind is not one of `RELATION_KINDS`: `invalid relation kind {kind!r}`; the id is not canonical: `invalid relation target {id!r}`; the id is the note's own: `note cannot relate to itself`; two items with the same id: `duplicate relation target {id}`; more than `MAX_RELATIONS` items: `more than 20 relations`;
   - the explanation fails `validate_explanation`: `invalid relation explanation: {exc}` (same wrapping as `invalid supersede_reason` in `_parse_supersession`).
   The existing rules (unknown key, duplicate key, kv format, missing keys) stay as they are. A hand-written note that parses is rewritten in the canonical form by the next write.
4. One shared one-line validator: a private `_validate_one_line(text, label)` (the existing `_validate_short_line` checks plus the leading/trailing whitespace check that `validate_reason` has today). `validate_reason` calls it with the label it uses today (its messages must not change; `tests/test_notes.py` and `tests/test_supersede.py` pin them) and the new public `validate_explanation(text)` calls it with `explanation`. `commands` strips user text first, then validates: a `--why` that is empty after strip is the error `explanation must not be empty`; an omitted `--why` means no explanation.
5. Rebuilding a `Note` from an existing one: `edit_note`, `supersede_note`, `relate_notes` and `unrelate_notes` all must keep every field they do not change. They use `dataclasses.replace(existing, ...)` (replacing the field-by-field constructors in `edit_note` and `supersede_note`), so a new field is carried by default. The test in section 7 proves each command keeps the other commands' fields.

## 3. `index.py`: store relations, read incoming ones

1. Schema: new table `relation(src TEXT NOT NULL, target TEXT NOT NULL, kind TEXT NOT NULL, why TEXT)` with index `idx_relation_target` on `target`; `SCHEMA_VERSION` and the `PRAGMA user_version` literal in `_SCHEMA_SQL` both become 4 (the version-mismatch path recreates an older cache; no ALTER). The per-note delete (where `link` rows are deleted) also deletes the note's `relation` rows; the insert path writes one row per relation.
2. New `relations_in(root: Path, note_id: str) -> list[IncomingRelation]`, `IncomingRelation` a frozen dataclass `(short: str, title: str, kind: str, why: str | None)`: indexed notes with a `relation` row whose `target` equals `note_id` (exact full id), ordered `updated DESC, id DESC`, `short` computed like `Hit.short`. One SQL query, no per-row Python load. `get` shows at most 10 (section 4) but the function returns all.
3. `CheckSnapshot` gains `relations: tuple[tuple[str, str, str], ...]` of `(src, target, kind)` ordered `src, target`; `read_check_snapshot` selects it.
4. `search`, `recent`, `Hit` and every other query are unchanged.

## 4. `commands.py`: `relate`, `unrelate`, `get`

1. New `relate_notes(root, from_prefix, to_prefix, kind, why) -> StoreResult`, same shape as `supersede_note`. `StoreResult` gains two fields with defaults: `target_short: str | None = None` (the target's short id) and `written: tuple[str, ...] = ()` (ids of the notes written, in order; empty when nothing was written; the CLI publishes exactly these). `short` is the source note's. Checks in this order, each an `AoastError` naming the fix:
   1. `kind` in `RELATION_KINDS` (`relation kind must be one of rationale, evidence, related`); `why`, when given, stripped then through `notes.validate_explanation`;
   2. both prefixes resolve (over active and archived ids); same note: `a note cannot be related to itself`;
   3. the source is archived: `<short> is archived; run ./aoast unarchive <short> first`; the target is archived: the same wording with the target's short id; the target file is unreadable: `<to short> is unreadable; run ./aoast check`;
   4. the source already stores exactly this relation (same target, kind and explanation): nothing is written (see the no-op rule below);
   5. kind `related` and the target stores a `related` relation to the source, and the source stores none to the target: when `why` is omitted or equals the stored explanation, nothing is written (no-op rule); when it differs, refused: `<from short> and <to short> are already related (stored on <to short>); to change the explanation run ./aoast relate <to short> <from short> --kind related --why "<text>"`. (A source that has another kind toward the target falls to step 6: the target's `related` back-link does not block replacing it.)
   6. the source already has a relation to the target (different kind or explanation): replaced in place (same position); otherwise appended, and when the source already has `MAX_RELATIONS` relations: `<short> already has 20 relations; run ./aoast unrelate <short> <target> to remove one` (`<target>` is the literal word).
   **No-op rule:** `written` is empty, no file changes, the exit code is 0, and the CLI prints `Already related: <from short> and <to short>`. Otherwise `relate_notes` writes the source note with `updated` = now (truncated to seconds), all other fields unchanged, and no other note. An expired target is allowed (`get` marks it).
2. New `unrelate_notes(root, from_prefix, to_prefix) -> StoreResult`. `to` is resolved over the listed ids and, when no listed id matches, over the full target ids stored in the source note's relations (unique prefix of 8 or more hex digits; a dangling relation can then be removed). Rules:
   - the source stores a relation to the target: it is removed (any kind); when that relation is `related` and the target also stores `related` back to the source (two clones created it before syncing), that one is removed too, so `related` is removed as one relationship;
   - the source stores none and the target stores `related` to the source: the target's is removed;
   - otherwise `no relation between <from short> and <to short>`.
   Every note that would be written is checked first: an archived one is refused with the `edit_note` wording and its short id, nothing is written. Removing the last relation drops the `relations:` block. `updated` is bumped on every written note; `written` lists them (source first). Output line: `Unrelated <from short> and <to short>`.
3. `get_note`: after the supersession lines (including `supersedes:`) and before the `links:` lines:
   - one line per outgoing relation, in stored order, placed after the `supersedes:` lines: `<kind>: <short> <title>`, then the suffix ` (archived)` or ` (expired)` when it applies, then ` - <explanation>` when present (suffix before explanation, as in `superseded by:`); title and explanation pass `clean_title`; an unreadable target prints `<kind>: <short> unknown (unreadable)`, a missing one `<kind>: <13-char prefix> unknown (not found)`, each followed by ` - <explanation>` when present;
   - one line per incoming relation (from `index.relations_in`): `<label>: <short> <title>` plus ` - <explanation>`, where the label is `rationale for`, `evidence for` or `related`; the label comes first and the line has the same shape as the outgoing one (without suffixes); a `related` incoming line is omitted when this note also stores a `related` relation to the same note (the outgoing line wins), and the cap counts after this omission: at most 10 lines, then `incoming relations: and N more`; an unavailable index degrades with the existing `warning: backlinks unavailable` path.
   `rationale` and `evidence` lines on the target read `rationale for: <source>` because the source is the note that has the rationale.
4. `edit_note` and `supersede_note` keep `relations` (section 2.5). `store_note` has no relation option.

## 5. `maintain.py`: `check`

From `CheckSnapshot` and the `archived_only` set `check_repository` already computes, for every `(src, target, kind)` one new problem kind (sorted with the existing ones; `item_id` is `src`), with a `next_cmd`:
- `broken relation`, line `broken relation <src short> -> <kind> <target short> (<why>)`, `why` one of `archived` (target in `archived_only`; Next `./aoast unarchive <target short>`), `unreadable` (in `listed_ids`, neither indexed nor archived; Next `./aoast get <target short>`), `no such note` (not in `listed_ids`; Next `./aoast unrelate <src short> <target short>`, which section 4.2 makes work on a dangling id). An expired target is not a problem.
Shared classification: extract from `_classify_successor` a function `_classify_target(target, ctx) -> str | None` returning `archived`, `unreadable`, `no such note` or `None`, with no expiry check; `_classify_successor` calls it and adds `expired` and its own Next kinds; the relation code calls it and uses its own Next templates. The signatures of `_SuccessorContext`, `_classify_successor` and `_unavailable_successor_problem` stay as they are, so `tests/test_supersede.py` stays a contract test.
Duplicate `related` pairs (both notes store it) are tolerated: `get` shows the relationship once and `unrelate` removes it entirely; `check` does not report them. `check` rewrites nothing.

## 6. `cli.py`, `guide.py`, docs

- `cli.py`: subparser `relate` (`from`, `to`: `_PREFIX_HELP`; `--kind` with choices `rationale`, `evidence`, `related`, default `related`; `--why` optional one-line text) and `unrelate` (`from`, `to`); handlers `_run_relate`/`_run_unrelate` like `_run_supersede` (pull, command, a one-line result: `Related <from short> -> <to short> (<kind>): <from title>` (new), `Updated <from short> -> <to short> (<kind>): <from title>` (replaced), `Already related: <from short> and <to short>` (no-op), `Unrelated <from short> and <to short>`; `sync.publish` of `memory/<id>.md` for every id in `result.written` (one commit) with message `Relate <from short> to <to short>` or `Unrelate <from short> and <to short>`, no publish when `written` is empty; `Next: ./aoast get <from short>`); registered in `_dispatch`.
- `guide.py`: one command line each for `relate` and `unrelate`, one sentence on the kinds and that `get` shows both directions, one sentence that every clone and bridge folder must run this version before the first `relate` (an older copy reads such a note as unreadable); the sync line gains `relate` and `unrelate`.
- `docs/architecture.md`: the Notes section (the `relations` block, the kinds, the cap, symmetric `related`, the cache), the command list and status sentence; the note that an older copy cannot read these notes. `README.md` status and `docs/how-this-is-built.md` command list gain `relate` and `unrelate`.

## 7. Tests (synthetic notes only)

`tests/test_notes.py`: the parser messages of section 2.3 by full text, the blank-line, `relations: []`, `relations: ` and trailing-space-after-id cases; round trip with and without relations (a note without them renders byte-identical to before; the contract test is separate from the one with them); order after `supersede_reason`; each rule: bad kind, non-canonical id, self id, duplicate id, 21 items (20 pass), empty block, item line outside the block, a stray indented line, explanation with a control character or surrounding spaces or over 200; explanation absent vs present; `validate_explanation` literals.
`tests/test_index.py`: the version asserts become 4 (`:491`, `:503`, `:530`); an older-version cache rebuilds and keeps relations; `relations_in` order, `short`, kinds and explanations; deleting a note's relation rows on re-index.
`tests/test_relate.py` (new; commands, check, cli):
- `relate` happy path per kind: file front matter (exact text), `updated` bumped, other fields unchanged, the target file untouched; `get` of the source shows the outgoing line, `get` of the target shows `rationale for:` / `evidence for:` / `related:`.
- Replace in place (same position, new kind and explanation); 20 relations accepted and a 21st refused with the full message; `related` from the other side is `Already related`, writes nothing (file bytes unchanged).
- Rejections, one test each, full message including both shorts: bad kind, bad explanation (and `--why "  "`), self, archived source, archived target, unreadable target, the changed-explanation refusal of step 5.
- No-ops write nothing (file bytes and mtime unchanged, no commit in the git e2e): the identical relation again; `related` from the other side without `--why`.
- `unrelate`: directional removal; `related` removed from either side; a duplicate `related` pair is removed from both notes in one call (two ids in `written`); a dangling relation (target file absent) removed by its id prefix, which is exactly the `check` Next line; last relation drops the block; no relation; an archived note that would be written is refused and nothing changes.
- Each command keeps the others' fields: `edit`, `supersede`, `relate` and `unrelate` on a note that has superseded_by and relations (a table of four).
- `get`: expired target suffix, archived target suffix (hand-written), missing target, unreadable target; 12 incoming lines render 10 plus `incoming relations: and 2 more`; a duplicate `related` pair shows once on each note; an outgoing `rationale` to B plus B's `related` back shows both lines; output order (relations after `supersedes:`, before `links:`).
- Rebuild: delete `.aoast/index.db`, same `get` output.
- `check`: broken relation (archived, unreadable, no such note) with Next lines (one problem per run, each Next asserted, the `unrelate` Next executed and removing the problem), an expired target and a duplicate `related` pair report nothing, clean repository `No problems.`; `tests/test_supersede.py` still passes unchanged.
`tests/test_e2e.py`: through the launcher in a git clone: store three notes, `relate` (rationale with `--why`, related), `get` both sides, remove `.aoast/index.db`, same `get`; a second clone pulls and `get` shows the same; `unrelate`. Then the bridge round trip with `_bridge_pull`/`_bridge_push` and `FakeBridge`: relate in `plain_a`, push, pull into a fresh `plain_b`, `get` there shows it.

## 8. Trust boundary

New input: note files from a remote (git or bridge) carry the `relations` block, which other agents' machines write. Paths and dispositions:
- Terminal-escape or line injection through an explanation: constrained at parse (no control or line-break characters, max 200) and at print (`clean_title`). Abuse test: a hand-written note with a control character in an explanation is unreadable, so index, `check` and bridge validation reject it.
- A very large block: constrained at parse (at most 20 items; each explanation at most 200 characters, so a block is bounded at roughly 17 KB) so a note cannot make a parse or an index insert expensive. Abuse test: 21 items is unreadable.
- A pointer to a missing, archived or hostile id: a canonical id used only as a bound SQL parameter or as a file name built from a validated id; nothing is executed or fetched; `get` and `check` treat it as unavailable.
- A hub note with thousands of incoming relations: one indexed SQL query, display capped at 10 lines. Measured in section 10.
- A self-link or duplicate target written by hand: removed at parse.

## 9. Out of scope

Task tracker; usage logging; changing `[[id]]` links or migrating them; relations in `store`; relations on archived notes (a write that would change an archived note is refused); a kind beyond the three; search ranking, `Hit` or `recent` changes; filtering by relation; `upgrade` (so an older aoast copy cannot read notes with relations: roll the new version to every clone and bridge folder first); bridge scope or protocol changes (the block passes note validation because validation goes through `parse_note`); changing supersession.

## 10. Acceptance

- Baseline before the change (run by the architect at lock time): `./verify` passes, count recorded in section 12.
- `./verify` and `scripts/prepush-fast.sh` pass on the committed tree (judge: exit codes; the architect runs `prepush-fast.sh` after the local commit). If the CodeScene gate rejects growth of `tests/test_e2e.py`, move the new e2e scenarios to `tests/test_e2e_relate.py` and put the helpers it needs in `tests/helpers.py`; say so in the report.
- Every test in section 7 exists and passes. Contract tests (pass on the old code): all existing tests except the version asserts in `tests/test_index.py`; the round-trip test of a note without relations is a contract test too. Abuse tests (section 8) fail on the old code by construction.
- Mutation check by the tester in a scratch copy (tester skill recipe): break each of the kind check, the self rule, the archived-source and archived-target checks, the symmetric `related` no-op (with and without a differing `--why`), the identical-relation no-op, replace-in-place, both-sides removal of a `related` pair, the dangling-id fallback of `unrelate`, the 20 cap (literal 20, not derived from the constant), `unrelate`'s either-side removal, each `get` label, the incoming cap of 10, the parser rules (empty block, stray indent, duplicate id, explanation rule), the keep-other-fields rule in `edit_note`, `supersede_note`, `relate_notes`, `unrelate_notes`, each `check` line and its Next, `_classify_target` (and that an expired target is not reported); name the failing test per mutant. Message-only mutants (a wrong short id in an error) count.
- Performance (tester, 5,000 generated notes as in `docs/architecture.md`, medians vs a HEAD snapshot): the first full index build (with 5,000 notes carrying 2 relations each); `get` of a hub note with 4,999 incoming relations; `search` (unchanged: a slowdown over 25% is a fix request). Record numbers in the report; the architect adds them to `docs/architecture.md`.
- The guide text contains the rollout sentence (judge: the existing guide tests compare against the constant; the architect greps `GUIDE` for `before the first relate` at final review).
- `git diff --stat` shows only in-scope files; the architect reads the whole diff at final review, including removed lines.

## 11. Claims about existing code (gate step 9)

| Claim | Where | Verified |
|---|---|---|
| The parser rejects unknown and duplicate keys and treats each front-matter line as `key: value` or `key:` | `notes.py` `_add_field`, `_parse_kv_line`, `_parse_fields` | read |
| `edit_note` and `supersede_note` build a fresh `Note` field by field | `commands.py:176`, `:263` | read |
| Bridge and git publish validation goes through `parse_note` | `scope.py` `validate_note_file` to `repo.load_note_at` to `notes.parse_note` | read (spec 7) |
| The link table is deleted per note on re-index | `index.py:311` | read |
| `SCHEMA_VERSION = 3` and `PRAGMA user_version = 3` in `_SCHEMA_SQL`; version asserts in tests | `index.py:20,65`; `tests/test_index.py:491,503,530` (and the `99`/`1`/`2` rewrites at :175, :249, :500, :527 are version-agnostic) | read, grep `user_version` |
| `sync.publish(root, rel_paths, message)` | `sync.py:131` | read |
| `_run_supersede` is the model for the new handlers; `_dispatch` registers by name | `cli.py:268`, `:352` | read |
| `get_note` order: fields, supersession lines, predecessors, `links:`, backlinks | `commands.py:389-427` | read |
| `index.predecessors`, `backlinks` return `Hit`; `_MAX_BACKLINKS = 10` | `index.py`, `commands.py:11` | read |
| `_classify_successor` returns `expired` for expired targets and successor-specific Next kinds, so it is not reusable as is; `tests/test_supersede.py:485-498` builds `_SuccessorContext` and calls `_unavailable_successor_problem` | `maintain.py:221-231`, `tests/test_supersede.py:485-498` | read (consultant); the spec extracts `_classify_target` |
| `repo.resolve_id` raises when no listed id matches the prefix, so `unrelate` needs its own fallback for dangling ids | `repo.py:73` | read (consultant) |
| `parse_kv_line` accepts `key: ` (trailing space) as an empty value | `notes.py:135-137` | read |
| `tests/test_e2e.py` is 696 lines; `_bridge_pull` `:501`, `_bridge_push` `:520` | read | read |

## 12. Lock record

Baseline at lock (HEAD e74fe90, tree clean apart from this spec): `./verify` passes, 328 tests, about 45 s. Scratch files go in the gitignored `.tmp/`, never `/tmp`. Consultant pre-lock review done (2 high, 5 medium, 7 low findings plus a rollout finding, all dispositioned in this text: dangling-id `unrelate`, `_classify_target` extraction, symmetric `related` removal and `--why` refusal, literals for parser/CLI/get lines, item grammar, test_index `:530`, line order, character bound, `_validate_one_line`, no duplicate check line, identical-relation no-op, `StoreResult` fields, rollout decision). Decisions added by the architect beyond the assistant's brief: `unrelate`, the 20 cap, an identical-relation no-op, `unrelate` removing a `related` pair from both notes. Instance walk-through done for: A related B then B relates A; rationale plus related back; unrelate with only the other side stored; duplicate pair from two clones; expired target; 20 relations then replace vs append; outgoing and incoming related on one note; hand-written block with blank line, `[]`, trailing spaces.

## Amendment 1 (architect, after developer BLOCKED m_12104; the CodeScene delta gate rejected the locked shape)

Evidence: `cs delta` flags `relate_notes` with 5 arguments (limit 4) and `commands.py` for low cohesion (43 functions) and mean complexity 4.19 (limit 4). Decisions:
1. `relate_notes` takes a request object: `relate_notes(root: Path, request: RelateRequest) -> StoreResult`, with `RelateRequest` a frozen dataclass `(from_prefix: str, to_prefix: str, kind: str, why: str | None)`, like `NewNote` and `EditRequest`. `unrelate_notes(root, from_prefix, to_prefix)` keeps 3 arguments. The behaviour in section 4.1 and 4.2 is unchanged.
2. Placement (gate step 14): the relate and unrelate logic (`RelateRequest`, `relate_notes`, `unrelate_notes` and their helpers) lives in a new module `src/aoast/relations.py`, not in `commands.py`, because `commands.py` is past its cohesion limit and the logic is one responsibility (write one note's relation block). `StoreResult` stays in `commands.py` if moving it would create an import cycle; otherwise `relations.py` imports it from `commands`. No re-export, no wrapper. The public seams in section 0 become `relations.relate_notes`/`relations.unrelate_notes`; `get_note` and the output lines stay in `commands.py`. `src/aoast/relations.py` is added to section 0 scope; `cli.py` calls it directly.
3. The CodeScene limits in the developer's brief (function size, arguments, mean complexity 4) apply to the new module; a test function over 70 lines is split (helpers or parametrized tuples).
Gate re-run for this amendment: steps 7 (grep for `commands.relate_notes` and `relate_notes(root, from_prefix` in this spec: sections 0, 4.1 and 7 name the seams; sections 0 and 4 are updated by this amendment, which governs where they differ), 14 (placement stated above) and 9 (the CodeScene output above).


## Amendment 2 (architect, after the tester pass)

Decisions that govern where they differ from sections 3.2, 4.1, 4.2 and 7:
1. `StoreResult` carries a third field, `replaced: bool`, so the CLI prints `Updated` for an in-place replacement and `Related` for a new relation.
2. `index.relations_in` runs two statements: the incoming-relation query and the listed-ids lookup that supplies `IncomingRelation.short`. There is no per-row Python note load.
3. The relate end-to-end scenarios live in `tests/test_e2e_relate.py` (`tests/test_e2e.py` is already 696 lines); the launcher-level coverage is the same.
4. The `Next:` line of a `broken relation` problem names the full canonical target id, so it stays runnable when two dangling targets share the displayed 13-character short id. The problem line keeps the short form.
