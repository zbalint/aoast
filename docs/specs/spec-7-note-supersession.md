# Spec 7: explicit note supersession

## 0. Status

**LOCKED.** Context id: `aoast-spec7-supersession`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Edit `src/aoast/notes.py`, `src/aoast/index.py`, `src/aoast/commands.py`, `src/aoast/maintain.py`, `src/aoast/cli.py`, `src/aoast/guide.py`, `docs/architecture.md`, `docs/how-this-is-built.md`, `README.md`, `tests/test_notes.py`, `tests/test_index.py`, `tests/test_e2e.py`, and create `tests/test_supersede.py`. Contingent (section 8): `tests/test_e2e_supersede.py` and `tests/helpers.py`, only if the CodeScene gate rejects growth of `tests/test_e2e.py`.
Does not touch `bridge.py`, `scope.py`, `repo.py`, `sync.py`, `gitsync.py`, `config.py`, `lock.py`, `scaffold.py`, `queryterms.py`, the template, `docs/bridge-protocol.md`, `.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `notes.parse_note`/`render_note`, `commands.supersede_note`/`get_note`/`search_notes`/`recent_notes`, `index.search`/`search_partial`/`recent`, `maintain.check_repository`, `cli.main`, and the launcher process (e2e).

## 1. Why

The owner's always-on assistant (the first user of aoast) needs to change a decision without losing the old one. Today the only options are to edit the old note (history gone), archive it (hidden from search), or write a prose link by hand (nothing states which note is current, and search ranks the old note and the new one by text alone, so a tight `--limit` can return the stale one).

Decided (the assistant's request, architect's design, 2026-12-09):
- **Two optional front-matter fields on the old note, no new file, no new table of truth.** `superseded_by: <full id>` and `supersede_reason: <one line>`. The note file is the only source: the index is a cache rebuilt from files, and git sync and bridge sync already carry files, so rebuild and sync need no new code. On GitHub the front matter renders as a table at the top of the file, so the link and the reason are readable there. Rejected: a separate links file (a second thing to sync and to keep in step), a body line `Superseded by [[id]]` (edits the searchable body, and `edit --body` would erase it).
- **The successor needs no field.** "Replaces" is derived from the index, the way `linked from:` is.
- **One successor per old note.** A second `supersede` on a note whose successor is still available is refused, so the history stays a chain, not a graph. Several old notes may share one successor (merging decisions). If the recorded successor is unavailable (archived, expired or missing), `supersede` may replace it: otherwise a hand-synced or archived successor would leave an unrepairable note.
- **Search keeps relevance order and puts a replacement before its predecessor.** A superseded note is never hidden and never moved below unrelated current hits: an old decision can be the best answer to a historical query. The only change to BM25 order is pairwise: a matching successor goes immediately before its superseded predecessor. Rejected: demoting every superseded hit below every current hit (hides history), a `--current-only` flag (separate follow-up), filtering superseded notes out by default.
- **An unavailable successor changes nothing in ranking** (no current note to prefer); the label and `get` say so.
- **`supersede` is a command, not an `edit` flag**, because it validates a second note and a chain. `store --supersedes` is out of scope (the assistant decided).
- **Old notes need no migration.** Notes without the fields parse and render exactly as before. An older aoast copy rejects a note that has the new fields as unreadable (unknown front-matter key), so every clone and bridge folder must run this version before a note is superseded; `upgrade` is deferred (a known limit, section 9).

## 2. `notes.py`: the model, the file format, the chain walk

1. `Note` gains `superseded_by: str | None = None` and `supersede_reason: str | None = None` (after `body`, defaults keep every existing constructor call valid).
2. `_ALLOWED_KEYS` gains `superseded_by` and `supersede_reason`. `render_note` writes them after `expiry` (so the order is id, title, tags, created, updated, expiry, superseded_by, supersede_reason), only when set. A note without them renders byte-for-byte as before.
3. `parse_note` rules, all errors attributed to `source` like the existing ones:
   - the two keys appear together or not at all (one without the other is an error);
   - `superseded_by` is a canonical id (`is_canonical_id`) and not the note's own id (a self-link makes the note unreadable, so index, check and bridge validation already treat it as invalid);
   - `supersede_reason` passes the reason rule below.
4. Public `validate_reason(reason: str) -> None`: requires 1 to 200 characters, no leading or trailing whitespace, and no control or line-break characters (the title rule's categories, `_has_control_chars` with `Cc`, `Zl`, `Zp`); raises `AoastError` naming the rule. `parse_note` calls it as it is (a hand-written reason with surrounding spaces makes the note unreadable, so the next write cannot silently rewrite it); `commands.supersede_note` strips the user's text first, then calls it. One copy.
5. Public `follow_successors(start: str, lookup: Callable[[str], str | None]) -> SuccessorChain`, with `SuccessorChain` a frozen dataclass `(ids: tuple[str, ...], cycle: bool)`. `ids` are the notes reached by repeatedly calling `lookup` from `start`, excluding `start`, nearest first. `lookup(note_id)` returns that note's `superseded_by`, or `None` when the note has none or cannot be read (missing, archived, unreadable). **An expired note is walked through** (it is readable and its link counts); "available" in sections 4 and 5 is a separate, stricter word: exists, not archived, not unreadable and not expired. The walk stops when `lookup` returns `None`; when it reaches an id already visited (including `start`) it stops with `cycle=True` and does not add that id (so a note that leads into a cycle it is not part of also gets `cycle=True`); and it makes at most `MAX_CHAIN_HOPS = 100` lookups, so `len(ids) <= 100`, then stops with `cycle=False`. One copy, used by `supersede_note`, `get_note`, the index and `check` (a hostile or concurrent-merge chain can neither loop nor cost more than 100 lookups per call).

## 3. `index.py`: store the link, label hits, order search

1. Schema: `note` gains `superseded_by TEXT` (NULL when none) with an index `idx_note_superseded_by` on it; `SCHEMA_VERSION` (`index.py:20`) and the literal `PRAGMA user_version = 2` inside `_SCHEMA_SQL` (`index.py:63`) both become 3 (the existing version-mismatch path recreates an older cache, `refresh`/`_rebuild_once`; no ALTER). `_insert_note_rows` stores `note.superseded_by`.
2. `Hit` gains `superseded_by: str | None`, the SHORT id of the successor, computed in `_rows_to_hits` with the same `_short_from_sorted` over the `listed` ids (so an archived successor still gets a short id; the row tuple type there becomes six columns). Every query that builds hits (`_SEARCH_SQL`, `_PARTIAL_SEARCH_SQL`, `_RECENT_SQL`, `_BACKLINKS_SQL`, `_SAME_TITLE_SQL`) selects `note.superseded_by` as an extra last column.
3. `CheckNote` gains `superseded_by: str | None` (full id); `read_check_snapshot` selects it.
4. New `predecessors(root: Path, note_id: str) -> list[Hit]`: indexed notes whose `superseded_by` equals `note_id` (exact, full id), ordered like `backlinks` (`updated DESC, id DESC`).
5. **Ordering rule** for `search` and `search_partial` (one shared function; the `recent` order is unchanged). Let W be the BM25-ordered hits the query returns for the limit, exactly as today. Build the result by walking W in order:
   - a hit that was already emitted is skipped;
   - a hit without `superseded_by` is emitted;
   - a superseded hit S: let M be the notes in S's successor chain (`follow_successors` over the index's `superseded_by` column) that also match this same query under the same tag and expiry filters, nearest-first as the chain gives them. "Matches" means: for `search`, the same `MATCH` expression; for `search_partial`, the same OR expression **and** membership in the same candidate rowid list (at least two stems, same cap), so a successor with one of the words does not count. The restricted query's own limit is the number of chain ids (at most 100), not the caller's limit and not subject to `MAX_LIMIT`. Emit the members of M not yet emitted, **furthest successor first**, then S.
   Then truncate to the limit. Consequences: outside a cycle a replacement always precedes the notes it replaces (inside a cycle the output still terminates with no duplicates); a superseded hit with no matching successor keeps its BM25 position; a superseded hit never moves below an unrelated hit; with `--limit 1` and the old note ranking first, the replacement is returned and the old note is cut. Matching successors outside W are found by running the same match restricted to the chain ids (`json_each` over the ids, as `_PARTIAL_SEARCH_SQL` already restricts rowids), never by scanning all matches; when W has no superseded hit no extra query runs. The whole ordering (chain walks and restricted queries) runs on one database connection.

## 4. `commands.py`: `supersede`, `get`, display, `edit`

1. New `supersede_note(root, old_prefix, new_prefix, reason) -> StoreResult`, same shape as `edit_note` (resolve both prefixes over active and archived ids; `short` is the old note's). Checks in this order, each an `AoastError` that names the fix:
   1. `reason` through `notes.validate_reason`;
   2. old and new resolve to the same note: `a note cannot supersede itself`;
   3. old is archived: `<short> is archived; run ./aoast unarchive <short> first` (the `edit_note` wording); new is archived: same wording for the new id;
   4. new is expired: `<short> is expired; supersede with an active note`;
   5. old has a successor and that successor is available (section 2.5: exists, readable, not archived, not expired): `<short> is already superseded by <successor short>; supersede that note instead`. A successor that is unavailable is replaced;
   6. cycle: `follow_successors` from the new id reaches the old id. Checks 5 and 6 read every note's state from the files (`repo.load_note`, `repo.locate_note`; lookup returns `None` when unreadable or archived), never from the index. A chain from the new id that ends in a cycle not containing the old id is allowed (the old note then leads into that cycle; `get` and `check` report it). Message: `<new short> already leads to <old short>; this would make a cycle`.
   Then it writes the old note with `superseded_by` = the new id, `supersede_reason`, `updated` = now (truncated to seconds); id, title, tags, created, expiry and body unchanged. It returns warnings empty. No other note is written.
2. `edit_note` carries `superseded_by` and `supersede_reason` into the `Note` it writes (today it builds a fresh `Note`, which would silently drop them).
3. `get_note` adds, after the expiry line and before the `links:` lines:
   - for a superseded note, `superseded by: <short> <title> - <reason>` with a suffix ` (archived)`, ` (expired)`, ` (not found)` or ` (unreadable)` when the successor is not available (for a missing successor the short id is the successor's 13-character prefix and the title is `unknown`); title and reason pass `clean_title`;
   - when the chain from this note has more than one hop, `current: <short> <title>` for the last note reached and available; when the chain ends in a cycle, `current: unknown (supersession cycle; run ./aoast check)`; when no note on the chain is available the line is omitted;
   - for a note that others supersede, one `supersedes: <short> <title>` line per predecessor from `index.predecessors`, at most `_MAX_BACKLINKS`, then `supersedes: and N more` (same pattern as `linked from:`); unavailable index degrades with the existing `warning: backlinks unavailable` path.
   `get` still works on archived and expired notes as today.
4. `_format_hits` appends `  (superseded by <short>)` to the title line of a hit that has `superseded_by`, before the date. Applies to `search`, partial search and `recent`. The `Next:` line is unchanged.

## 5. `maintain.py`: `check` reports bad links

From `CheckSnapshot` plus the `archived_only` set that `check_repository` already computes from the files, new problems (kinds sort with the existing ones), each with a `next_cmd`. For an indexed note whose `superseded_by` is `T`:
- `unavailable successor`, line `unavailable successor <short> -> <T short> (<why>)`, when `T` is: in `archived_only` (`archived`; Next `./aoast unarchive <T short>`); indexed but expired (`expired`; Next `./aoast get <short>`); in `listed_ids` but neither indexed nor archived (`unreadable`; Next `./aoast get <T short>`); not in `listed_ids` (`no such note`; Next `./aoast get <short>`).
- `supersede cycle`, line `supersede cycle at <short>`, for every indexed note whose walk (`follow_successors` over the snapshot's `superseded_by` column; expired notes walked through, others unavailable end the walk) returns `cycle=True`: the notes on the cycle and also any note that leads into one. Next: `./aoast get <short>`.
A self-link needs no check line: it makes the note unreadable, which `check` already reports. `check` rewrites nothing.

## 6. `cli.py`, `guide.py`, docs

- `cli.py`: subparser `supersede` (`old` and `new`: `_PREFIX_HELP`; `--reason` required, help `one-line reason`), handler `_run_supersede` like `_run_edit` (pull, `commands.supersede_note`, `Superseded <old short> by <new short>: <old title>`, `sync.publish` of `memory/<old id>.md` with commit message `Supersede <old short> by <new short>`, `Next: ./aoast get <new short>`), registered in `_dispatch`. Do not add a dependence on another module.
- `guide.py`: one command line for `supersede`, one sentence saying `get` shows what replaced a note and `search` puts the replacement first; `store, edit, archive, ...` sync line gains `supersede`.
- `docs/architecture.md`: the Notes section (front-matter fields, the one-successor rule, search order, the cache), the command list and status sentence. `README.md` status line and `docs/how-this-is-built.md` command list gain `supersede`.

## 7. Tests (synthetic notes only)

`tests/test_notes.py`: round trip with and without the fields (a note without them renders byte-identical to before); the pair rule, non-canonical id, self-id, reason too long, empty, leading or trailing space, control character; `follow_successors` for a plain chain, a cycle through `start`, a cycle not through `start` (`start` leads into it), the cap (exactly `MAX_CHAIN_HOPS` ids, `cycle=False`), and `lookup` returning `None` mid-chain.
`tests/test_index.py`: the existing version asserts become 3 (`:489`, `:501`); an older-version cache rebuilds and keeps the link; `predecessors`; `Hit.superseded_by` short id for an archived successor.
`tests/test_supersede.py` (new; commands, search, check, cli):
- `supersede` happy path: file front matter, `updated` bumped, other fields unchanged, the new note's file untouched; `get` of the old id shows `superseded by:` and the reason, `get` of the new shows `supersedes:`; chain A to B to C shows `current:` on A.
- Rejections, one test each, with the message: self, archived old, archived new, expired new, second `supersede` while the successor is available, cycle (B superseded by A, then A superseded by B... the second call is refused), bad reason. Replacement allowed when the recorded successor is archived, then `get` shows the new one.
- `edit` of a superseded note keeps the fields (title edit, body append).
- Search, the four orderings: (a) both match, old ranks first, `--limit 5`: replacement first, old second; (b) the same with `--limit 1`: only the replacement; (c) old matches strongly, an unrelated current note ranks second, replacement does not match: order unchanged, old labelled `(superseded by <short>)` (pins "not below every unrelated hit"); (d) only the old matches: returned, labelled; plus chain A to B to C with all three matching, order C, B, A whatever the BM25 order; the successor ranking below the limit window is pulled in; a partial-match query behaves the same; the tag filter excludes a successor, which then does not reorder; an archived successor does not demote the old note. `recent` labels a superseded note.
- Rebuild: delete `.aoast/index.db`, the same `get` and `search` give the same output.
- `check`: unavailable successor (archived, expired, unreadable, no such note), a hand-written cycle A to B to A plus a note C that leads into it (three `supersede cycle` lines), a clean repository stays `No problems.`
- Cycle created by two clones each superseding the other's note (synthetic: write both files): `get` and `search` terminate, `check` reports `supersede cycle`.
`tests/test_e2e.py` (the end-to-end scenario for the new command, per AGENTS.md): through the launcher in a git clone: store two notes, `supersede`, `get` both, `search` shows the replacement first, remove `.aoast/index.db`, the same `search`; a second clone pulls and `get` shows the link. Then the bridge round trip using `_bridge_pull`/`_bridge_push` and `FakeBridge` (`tests/bridge_fake.py`, imported in `test_e2e.py`): store two notes and `supersede` in `plain_a`, push, pull into a fresh `plain_b`, `get` there shows the link and `search` there orders correctly.

## 8. Trust boundary

New input: note files from a remote (git or bridge) carry `superseded_by` and `supersede_reason`, which other agents' machines can write. Attack paths and dispositions:
- Terminal-escape or line injection through the reason or a title: constrained at parse (reason has no control or line-break characters, max 200) and at print (`clean_title`). Abuse test: a note file with a control character in `supersede_reason` is unreadable (`parse_note` raises), so index, `check` and bridge validation reject it.
- A cycle or a very long chain used to loop or burn time: removed by `follow_successors` (visited set, at most 100 lookups). Cost bound: at most one restricted query and 100 primary-key lookups per superseded hit in the window, at most 50 hits, on one connection. Abuse tests: the cycle and the cap tests in section 7.
- A pointer to a missing, archived or hostile id: the id is a canonical-id string used only as a lookup key (a bound SQL parameter or a file name built by `repo` from a validated canonical id); nothing is executed or fetched. `get`, `search` and `check` treat it as unavailable.
- A self-link written by hand: removed at parse.

## 9. Out of scope

General relations; the task tracker; usage logging; `store --supersedes`; a `--current-only` flag; `unsupersede` (an old note's pointer can be replaced when its successor is unavailable; clearing one is a hand edit of the note file); migrating real notes; changes to `archive`, expiry or bridge semantics; the bridge scope or protocol (the fields pass note validation because validation goes through `parse_note`); `upgrade` (so an older aoast copy cannot read superseded notes: roll the new version to every clone and bridge folder first); changing the BM25 weights or the partial-match fallback.

## 10. Acceptance

- Baseline before the change (run by the architect at lock time): `./verify` passes, count recorded in section 12.
- `./verify` and `scripts/prepush-fast.sh` pass on the committed tree (judge: exit codes; run `prepush-fast.sh` after the local commit, because the CodeScene gate sees only committed code; the developer sandbox cannot run semgrep, so the architect runs it). If the CodeScene gate rejects growth of `tests/test_e2e.py` (it is already over 600 lines), move the new e2e scenarios to the contingent `tests/test_e2e_supersede.py` and append only the helpers it needs to `tests/helpers.py` (which exists); say so in the report.
- Every test in section 7 exists and passes. Contract tests (pass on the old code): all existing tests except the two version asserts in `tests/test_index.py`. The new tests fail on the old code, except the round-trip test of a note without the fields, which is a contract test.
- Mutation check by the tester in a scratch copy: break each of the pair rule (parse), the self-id rule, the reason limit, the `edit_note` carry-over, each of the six refusal checks, the furthest-first emit order, the "skip already emitted" rule, the successor lookup restricted to the filters, the unavailable-successor no-demotion, the chain cap, the cycle flag, and the `check` lines; name the failing test for each.
- Performance (tester, 5,000 generated notes as in `docs/architecture.md`, medians): two-word `search` with no superseded notes, and with 500 superseded notes of which several are in the result window; and the first full index build. A slowdown over 25% on the no-superseded search or the build is a fix request. Record the numbers in the report; the architect adds them to `docs/architecture.md` at acceptance.
- `git diff --stat` shows only in-scope files; the architect reads the whole diff at final review, including the placement of `follow_successors` and the ordering function.

## 11. Claims about existing code (gate step 9)

| Claim | Where | Verified |
|---|---|---|
| Unknown front-matter keys are rejected, so older copies cannot read the new fields | `notes.py` `_add_field`, `tests/test_notes.py:120` | read |
| Bridge and git publish validation goes through `parse_note` | `scope.py:40` `validate_note_file` to `repo.load_note_at` to `notes.parse_note` | read |
| `edit_note` builds a fresh `Note`, so the new fields need explicit carry-over | `commands.py:152-185` | read |
| An older-version index is rebuilt | `index.py` `refresh` catches `_VersionMismatchError` | read |
| `listed` holds archived ids too (short ids of archived successors resolve) | `index.py` `_sync_notes` (`include_archived=True`) | read |
| Archived notes are not in the `note` table; expired ones are, filtered by `:cutoff` | `index.py` `_sync_notes`, `_SEARCH_SQL` | read |
| Tests pinning the schema version | `tests/test_index.py:171,176,247,489,498,501` | grep `user_version` |
| `Hit(` is built only in `index._rows_to_hits` and read in `commands._format_hits` | grep over `src/` and `tests/` | grep: no test constructs `Hit` directly |
| `tests/test_e2e.py` is 638 lines; `_bridge_pull` (:501), `_bridge_push` (:520); `FakeBridge` is in `tests/bridge_fake.py:19`, imported at `test_e2e.py:7` | read | read |
| `check` problem lines are `_Problem(kind, item_id, line, next_cmd)` sorted by kind | `maintain.py:25,325` | read |

## 12. Lock record

Baseline at lock (HEAD ffe4f91, tree clean): `./verify` passes, 277 tests, about 40 s. Scratch files go in the gitignored `.tmp/`, never `/tmp`. Consultant pre-lock review done (11 findings, all dispositioned in this text: partial-search match rule, expired-note walk vs availability, check classification from `archived_only`, cycle reporting, hop cap, labels, cycle qualifier, connection reuse, reason stripping, claims-table anchors, contract-test exemption). Decisions added by the architect beyond the assistant's brief: `supersede` may replace a successor that is unavailable; a chain from the new id that ends in a cycle not containing the old id is allowed.
