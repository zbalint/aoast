# Spec 4e: `edit`, `archive`, `unarchive`, `check`

## 0. Status

**LOCKED** (amendment 1: FIFO safety, title cleaning, `Next:` rule, archived copies always loaded, test gaps; amendment 2: `check` pushes clones that are only ahead). Context id: `aoast-edit-2026-12-04`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Create `src/aoast/maintain.py` (the `check` logic only), `tests/test_edit.py`, `tests/test_archive.py`, `tests/test_check.py`. Amendment 2 also edits `src/aoast/sync.py` (make the push public as `push_pending`, used by `publish` and `check`), `src/aoast/maintain.py`, `src/aoast/guide.py`, `tests/test_sync.py`, `tests/test_check.py`, `tests/test_e2e.py`, and the docs that describe `check` (`README.md`, `docs/architecture.md`, `docs/getting-started.md`).
Edit `src/aoast/repo.py`, `src/aoast/index.py`, `src/aoast/commands.py`, `src/aoast/cli.py`, `src/aoast/guide.py`,
`tests/test_e2e.py`, `tests/test_repo.py`, `tests/test_index.py`, `tests/test_commands.py`, `tests/test_cli.py` (only where existing assertions change),
`README.md`, `docs/architecture.md`, `docs/getting-started.md`, `docs/how-this-is-built.md`. Does not touch `lock.py`, `sync.py`,
`gitsync.py`, `notes.py` (validation and rendering are reused as they are), `config.py`, `timeutil.py`, `scaffold.py`, the template,
`.github/`, `pyproject.toml`, `verify`, and no other spec.
Public test seams: `commands.edit_note`, `commands.archive_note`, `commands.unarchive_note`, `commands.get_note`, `maintain.check_repository`,
`repo.move_note`, `cli.main`, and the launcher process (e2e).

## 1. Why

Notes can be stored, found and read but never corrected or retired. Memory that cannot be corrected goes stale and misleads the agent.
`docs/architecture.md` already fixes the intent: archiving moves a note to `memory/archive/` (stays in git, leaves search, `get` still
works and marks it archived); `check` reports expired notes, broken links and unreadable notes and forces a full index rebuild; the tool
never archives or deletes by itself; ids never change, not even on edit. Rejected: deleting notes (history stays in git, archive
suffices); typed relations; an `edit` that opens an editor (no interactive tools for agents); per-field commands (one `edit` with
flags is the smaller interface); `check --fix` (the agent decides, the tool reports).

## 2. `repo.py`, `index.py`

- `repo.list_note_ids(root, *, include_archived=False)`: with `include_archived` it also lists regular `.md` files with canonical id names
  directly in `memory/archive/` (same note-file test; `memory/archive` being a symlink or non-directory is an `AoastError` like `memory`);
  the result is sorted and **deduplicated** (an id present in both directories appears once). Callers (read from the code, three today):
  `commands.store_note` (link and short-id checks) and `commands.get_note` switch to `include_archived=True` (a link to an archived note is
  valid; short ids stay unique across archived notes); `index.refresh` calls it twice: archived-included for the `listed` table, active-only
  (the default) for the stat and parse pass, so archived notes never get `note` rows (today `_stat_notes` skips archived ids only by accident of `FileNotFoundError`; the spec makes it explicit). Tests that change:
  `tests/test_index.py` (the monkeypatch `lambda r:` of `list_note_ids` takes one positional parameter and must accept the keyword), `tests/test_commands.py`
  (the test counting listing calls).
- `repo.load_note(root, note_id)` keeps its signature and return type but falls back to `memory/archive/<id>.md` when `memory/<id>.md` does not
  exist (so `get`'s link lines to an archived target load it instead of printing `(unreadable)`).
  New `repo.locate_note(root, note_id) -> tuple[Path, bool] | None` returns the path and whether it is archived, preferring a **regular file** in `memory/` over one in `memory/archive/`; a path that exists but is not a regular file (FIFO, directory, symlink, device) is never selected and never opened. `repo._open_regular` additionally opens with `O_NONBLOCK` before its `fstat` check so a FIFO swapped in after the `lstat` cannot block the command while it holds the lock (amendment 1: the tester made `get` and `check` hang with a local FIFO named like an archived note).
- `repo.move_note(root, note_id, *, archive: bool) -> None`: `os.rename` between `memory/<id>.md` and `memory/archive/<id>.md` (creating `memory/archive/`
  when archiving); refuses a symlinked or non-directory `memory/archive`, a source that is missing or not a regular file, and an existing destination
  (the error names the path). No copy-and-delete fallback. `repo.write_note_file` is reused as it is for `edit` (it already replaces atomically with
  an exclusive temp file and `os.replace`; no new parameter).
- `index.rebuild(root) -> list[str]`: public; removes the index files (the existing private helper) and runs `refresh`; `check` uses it.
- Duplicate in both directories (a peer commit or a hand edit): the listing dedupes, `locate_note` prefers `memory/`, `check` reports `duplicate <id>`, `move_note` refuses (destination exists).

## 3. `commands.py`, `cli.py`, `guide.py`, `maintain.py`

- Types in `commands.py`: `EditRequest` (frozen dataclass: `title: str | None`, `body: str | None`, `append: str | None`, `tags: tuple[str, ...] | None`,
  `expiry_text: str | None`; `None` means unchanged; `expiry_text == "none"` means remove the expiry and is interpreted in `edit_note`, every other value goes
  through the same expiry parsing and past check as `store`). `edit_note(root, prefix: str, request: EditRequest) -> StoreResult` (same dataclass: note, short, warnings).
  `archive_note(root, prefix, *, archive: bool) -> StoreResult` is used by both `archive` and `unarchive`.
- CLI `edit <id> [--title T] [--body TEXT|-] [--append TEXT|-] [--tag T]... [--tags a,b] [--expiry WHEN|none]`: tags are given iff `args.tag` is non-empty or
  `args.tags is not None`; `--tags ""` means the empty set (clears), and `store` accepts `--tags ""` the same way (a tiny change in the shared tag collector: an empty
  `--tags` value yields no tags instead of an error; a test covers both commands). `--body`/`--append` are a mutually exclusive argparse group and `-` reads stdin
  (the body reader gets a "None means not given" path for `edit`; `store` still requires `--body`). No option -> `error: nothing to edit` (exit 1).
  `--append` adds `"\n\n" + text.rstrip()` after the existing body; a replaced body is `rstrip`ped like in `store`. The final title, tags and body go through
  `notes.validate_new` (so the 20,000-byte cap applies to the final body); `id` and `created` never change; `updated` becomes now truncated to seconds. An archived note
  cannot be edited: `error: <short> is archived; run ./aoast unarchive <short> first`. Output `Edited <short>: <title>` (every title echoed from a note file in any command output, including `get`'s `title:` and `links:` lines and the `archive`, `unarchive`, `edit` and `check` lines, passes through `sync.clean_reason`; amendment 1), warnings as `store` (link warnings for the
  new body; the duplicate-title warning only when the title key changed, never counting the edited note itself), publish warning, `Next: ./aoast get <short>`.
  Publish path `memory/<id>.md`, message `Edit <short>: <title>`.
- `archive <id>` / `unarchive <id>`: under lock, pull first, resolve with archived included, `repo.move_note`, publish both paths, message `Archive <short>: <title>` /
  `Unarchive <short>: <title>`. Archiving an archived note: `error: <short> is already archived`; unarchiving an active one: `error: <short> is not archived`. Output
  `Archived <short>: <title>` / `Unarchived ...` and `Next: ./aoast recent` / `Next: ./aoast get <short>`. Archiving never edits other notes.
- `get`: archived notes print `archived: yes` after `updated`; link lines to archived targets end with ` (archived)`; backlinks show only active sources (index unchanged).
- Documented sync behaviours (pinned by e2e, not fixed here): archive in two clones converges silently (identical renames are dropped on rebase); edit in one clone and archive in
  another lands the edit in the archived file; edit of the same note in two clones makes the second clone's pull fail with the existing warning
  (`could not sync with origin (rebase onto origin/<branch> failed ...)`) and stay diverged: nothing from that clone is pushed until it is resolved. Recovery is a separate spec (4f);
  until then `check` reports the state (below) and the guide says so.
- `check`: under lock; first publish pending local changes (below), then `sync.pull`, then `index.rebuild`, then report. Logic in `maintain.py` (`check_repository(root, now) -> commands.Output`
  or an equivalent frozen result), problem kinds, one line each, sorted by kind then id: `unreadable <id>: <reason>` (every listed file failing `load_note`, each archived file loaded and reported on its own even when an active file with the same id exists, so `duplicate` and `unreadable` can both appear),
  `duplicate <id>`, `expired <short>: <title> (<date>)`, `broken link <short> -> [[<text>]]: no such note` / `ambiguous` / `archived` (links in active notes), two sync problems, decided after the pull and after the push below (amendment 2: a user's offline save reached `check` as `diverged` and was never pushed, because `check` only published uncommitted files): when `git rev-list --count origin/<branch>..HEAD` (ahead) is non-zero and `origin/<branch>..HEAD` has no upstream commits missing (`git rev-list --count HEAD..origin/<branch>`, behind, is zero), `check` pushes with the same one-retry push `sync.publish` uses (made public as `sync.push_pending(root) -> str | None`, returning the existing `warning: saved locally but not pushed (...)` text on failure, which `check` adds to its warnings); it reports `unpushed: <n> local commits not pushed (push failed; run check again when the remote is reachable)` only when that push failed, and nothing when it succeeded; it reports `diverged: <n> local commits not pushed, <m> upstream commits not merged (sync conflict; see the guide)` only when ahead and behind are both non-zero (a failed rebase), and then does not push; both are skipped silently when there is no remote ref yet
  and `uncommitted <path> (not saved: not a valid note)`. First line `Checked <N> notes (<M> archived).`; last lines `<K> problems.` or `No problems.` then `Next: ./aoast get <short or id>` for
  the first problem (for an expired note `Next: ./aoast archive <short>`). The `Next:` line after the first problem is: `./aoast get <short or id>` for `unreadable`, `duplicate` and `broken link`, `./aoast archive <short>` for `expired`, and `./aoast check` (run again after the remote is reachable, or after the owner has resolved the conflict) for `unpushed`, `diverged` and `uncommitted`; there is always a `Next:` line after at least one problem. Exit code 0 always; `error:` only when the check itself cannot run. At most 50 problem lines, then `and N more`.
  To avoid parsing every note twice, active unreadable notes come from the rebuild's skip warnings and the load pass covers archived files and link/expiry data from the index (`link`, `note` tables) plus `listed`.
- Pending local changes (narrow rule, from the consultant's probes): candidates come from `git ls-files -z --modified --deleted --others --exclude-standard -- memory .aoast/config.toml` (NUL-separated, raw names, no status column,
  no quoting; a non-UTF-8 name is reported as unsafe, not an exception). A candidate is published (through `sync.publish`, message `Check: save pending changes`) only when it matches `memory/<canonical-id>.md` or
  `memory/archive/<canonical-id>.md` and is either a present file that passes `load_note` or a deletion of a tracked note path, or is `.aoast/config.toml` and `config.load` parses it. Everything else (temp files
  `memory/.<id>.md.tmp`, non-note files, invalid notes) stays untouched and is reported as `uncommitted <path> (not saved: not a valid note)`. Publishing the pending paths happens before the pull so a dirty tree
  never blocks the rebase.
- `cli`: `_build_parser` is split into one builder function per command so each stays under the CodeScene method limit.
- `search --expired` keeps its meaning; archived notes are never searched.
- `guide.py`: add lines for `edit`, `archive`, `unarchive`, `check`, a line saying that `warning: could not sync with origin (rebase ... failed)` followed by `diverged` in `check` means two agents edited the same note and an
  owner must resolve it, and remove "Edit and archive are not available in this version."

## 4. Trust boundaries

Untrusted: id and option text from the agent, note files and the archive directory from the remote, file names under `memory/` (local strays). Dispositions:
1. Path escape through ids: removed (paths are built only from a resolved canonical id).
2. `memory/archive` as a symlink or a FIFO, or a directory at `memory/archive/<id>.md`: constrained (`repo` refuses a symlinked or non-directory archive; source and destination must be regular files); abuse tests per kind: archive refuses, listing refuses, nothing written outside the repo.
3. Archive destination already exists (a hand edit or a hostile peer commit; two clones archiving the same note converge silently and never reach this): refused with an error, nothing moved, no commit.
4. Edit text injection: title, tags and body keep the existing validation; `--append` cannot push the final body past the cap; abuse test: an append crossing 20,000 bytes is refused and the file is unchanged.
5. Output injection from `check` and archived titles: every title and reason printed after control-character cleaning (`sync.clean_reason`); abuse test: a pulled note with ESC in its title is clean in `check` output.
6. Resource bounds: 50 problem lines; the rebuild stays within the 5,000-note budget.
7a. A local FIFO or other non-regular file named like a note (git cannot carry one, so it is a local stray): constrained (never selected, never opened; `O_NONBLOCK` backstop); abuse tests with `timeout`-protected public-seam calls: `get <id>`, `check`, `archive <id>` with a FIFO at `memory/<id>.md` and a regular archived file of the same id, none hangs and the lock is released.
7. Stray or half-written local files and crash between change and commit: constrained by the narrow publish rule in section 3; abuse tests: a `.tmp` file, a non-note file, an invalid note, a non-UTF-8 name, a collapsed new directory are reported and not committed; a killed archive (moved, uncommitted) is committed by the next `check`.
8. Persistent divergence as a denial of service on sync (edit/edit on the same note): monitored, not removed (reported by `check` and the guide, recovery is spec 4f); why it cannot be constrained here: every automatic resolution loses one agent's edit.

## 5. Out of scope

Deleting notes, bulk operations, `check --fix`, divergence recovery (spec 4f), editing by regex, partial body edit other than `--append`, tag add/remove flags, `upgrade`, changing `notes.py`, the lock, sync or scaffold, tasks, ranking changes.

## 6. Acceptance

1. `env -u PYTHONPATH ./verify` exits 0 with tests for every rule in sections 2-4; `coverage run -m pytest tests/ && coverage report -m` shows 100% for `maintain.py`, `repo.py` and `index.py`.
1b. Amendment 2 tests: a note saved while the remote is unreachable, then the remote reachable again, reaches the remote and a fresh clone through `check` alone, with no second write (ahead 0, behind 0, a second `check` prints `No problems.`); `check` with the remote still unreachable prints `unpushed` (never `diverged`), the push warning, and exits 0; the edit/edit divergence still prints `diverged` with both counts and pushes nothing; `check` with nothing to push makes no `git push` call. Mutants: `check` not pushing; `unpushed` reported as `diverged`; `diverged` reported when behind is zero; pushing when behind is non-zero. e2e through the launcher: offline `store`, remote back, `check` alone, fresh clone `get`.
1a. Amendment 1 tests: FIFO and directory at `memory/archive/<id>.md` and a FIFO at `memory/archive`; FIFO at `memory/<id>.md` beside an archived regular note (no hang for `get`, `check`, `archive`; the tests use a hard timeout so a regression fails by assertion, not by blocking); a pulled note with an ESC title printed through `archive`, `unarchive`, `edit`, `get` (title and `links:` lines) and `check` shows no ESC byte; `check` with a valid active note plus a corrupt archived duplicate lists `duplicate` and `unreadable`; every `check` problem kind is followed by the `Next:` line of section 3; `store` with a `[[link]]` to an archived note gives no warning and a short id that stays unique across archived notes (kills the `include_archived` mutant in `store`); a dirty valid local change plus a diverged remote converges in `check` only because pending changes are published before the pull (kills the reorder mutant); `edit` whose new title has the same title key as the note's own indexed title never warns about itself (stale-index setup: change the title on disk keeping size and mtime via `os.utime`, then edit it back).
2. e2e in `tests/test_e2e.py` through the launcher: `edit` changes title/tags/body and clone B sees it after its next command; `edit --append`; `edit --tags ""`; `edit --expiry none`; edit of an archived note fails;
   `archive` removes the note from `search`/`recent` in both clones, `get` still prints it with `archived: yes`, `unarchive` brings it back; archiving the same note in two clones (offline divergence) converges silently (both clean, ahead 0, behind 0);
   edit in an offline clone plus archive in the other lands the edit in the archived file; edit/edit divergence prints the sync warning and `check` reports `diverged`; `check` on a repository with an expired note, a broken link and a hand-corrupted note lists all three and ends with `Next:`;
   `check` after deleting `.aoast/index.db` works; `check` commits a killed archive (moved, uncommitted) and leaves a stray `.tmp` file alone.
3. Performance (tester measures, reports, architect decides): `check` on 5,000 notes under 3 s; `archive` and `edit` refresh incrementally like `store`.
4. CodeScene limits (<= 8 complexity, <= 4 parameters including keyword-only, methods <= 70 lines, mean <= 4) hold; `cs check` 10.00; ruff C901 at 6; `scripts/prepush-fast.sh` run with output to a log and exit code 0 checked before any push.
5. Tester mutation pass (scratch): archive without the symlink refusal, destination check removed, `include_archived` ignored in `get`/`store` links, archived notes left in `note` rows, edit not validating the final body, `--append` cap removed, `updated` not bumped, `created` changed, `id` changed, `--expiry none` ignored, mutually exclusive group removed,
   `--tags ""` not clearing, `check` problem cap removed, `check` not rebuilding (killed by a test that corrupts an index row and keeps file size and mtime via `os.utime`), expired detection comparing wrongly, link classification swapped, pending-change publish rule widened (a `.tmp` file committed), `uncommitted` parsing of porcelain instead of `ls-files -z`, listing not deduplicated; each killed by a named test.
6. `rg -n "sqlite3" src` matches only `index.py`.
