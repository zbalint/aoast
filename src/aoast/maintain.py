"""Repository health check (`aoast check`) and pending-change recovery."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import stat

# Local git ls-files -z invocation only.
import subprocess  # nosec B404

from aoast import bridge, commands, gitsync, index, notes, repo, scope, sync, timeutil
from aoast.errors import AoastError

_NO_SUCH_NOTE = "no such note"
_MAX_PROBLEMS = 50
_CHECK_COMMAND = "./aoast check"
_SYNC_PLAN_NEXT = "./aoast sync plan"
_BRIDGE_PULL_NEXT = "run the pull steps in docs/bridge-protocol.md"
_BRIDGE_DOCS_NEXT = "see docs/bridge-protocol.md"
_SKIP_PREFIX = "warning: skipped unreadable note "


@dataclass(frozen=True)
class _Problem:
    kind: str
    item_id: str
    line: str
    next_cmd: str


def _short_for(note_id: str, sorted_ids: tuple[str, ...]) -> str:
    idx = bisect_left(sorted_ids, note_id)
    start = max(0, idx - 1)
    end = min(len(sorted_ids), idx + 2)
    return notes.short_id(note_id, sorted_ids[start:end])


def _exec_ls_files_z(root: Path) -> subprocess.CompletedProcess[bytes]:
    cmd = [
        "git",
        "ls-files",
        "-z",
        "--modified",
        "--deleted",
        "--others",
        "--exclude-standard",
        "--",
        "memory",
        scope.CONFIG_REL,
    ]
    try:
        # Fixed git binary with argument list, no shell.
        return subprocess.run(  # nosec B603, B607
            cmd,
            cwd=root,
            capture_output=True,
            check=False,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            timeout=gitsync.GIT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise AoastError("git executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise AoastError(f"git command timed out after {gitsync.GIT_TIMEOUT_SECONDS}s") from exc


def _git_ls_files_z(root: Path) -> list[bytes]:
    result = _exec_ls_files_z(root)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise AoastError(detail or f"git ls-files failed with exit code {result.returncode}")
    return [entry for entry in result.stdout.split(b"\x00") if entry]


def _classify_pending(root: Path) -> tuple[list[str], list[_Problem]]:
    valid_paths: list[str] = []
    uncommitted: list[_Problem] = []
    for raw_entry in _git_ls_files_z(root):
        try:
            rel_path = raw_entry.decode("utf-8")
        except UnicodeDecodeError:
            bad = sync.clean_reason(raw_entry.decode("utf-8", errors="replace"))
            uncommitted.append(
                _Problem(
                    "uncommitted",
                    bad,
                    f"uncommitted {bad} (not saved: not a valid note)",
                    _CHECK_COMMAND,
                )
            )
            continue
        if scope.is_publishable(root, rel_path):
            valid_paths.append(rel_path)
        else:
            clean = sync.clean_reason(rel_path)
            uncommitted.append(
                _Problem(
                    "uncommitted",
                    clean,
                    f"uncommitted {clean} (not saved: not a valid note)",
                    _CHECK_COMMAND,
                )
            )
    return valid_paths, uncommitted


def _parse_rebuild_warning(warning: str) -> _Problem:
    rest = warning.removeprefix(_SKIP_PREFIX)
    note_id, reason_part = rest.split(" (", 1)
    reason = reason_part[:-1]
    return _Problem(
        "unreadable", note_id, f"unreadable {note_id}: {reason}", f"./aoast get {note_id}"
    )


def _list_archive_ids(root: Path) -> list[str]:
    archive_dir = root / "memory" / "archive"
    if not archive_dir.is_dir() or archive_dir.is_symlink():
        return []
    return sorted(
        entry.stem
        for entry in archive_dir.iterdir()
        if stat.S_ISREG(entry.lstat().st_mode)
        and entry.suffix == ".md"
        and notes.is_canonical_id(entry.stem)
    )


def _archive_problems(
    root: Path, listed_ids: tuple[str, ...], active_ids: set[str], archive_ids: list[str]
) -> list[_Problem]:
    problems: list[_Problem] = []
    archive_dir = root / "memory" / "archive"
    for note_id in archive_ids:
        if note_id in active_ids:
            short = _short_for(note_id, listed_ids)
            problems.append(
                _Problem("duplicate", note_id, f"duplicate {note_id}", f"./aoast get {short}")
            )
        try:
            repo.load_note_at(archive_dir / f"{note_id}.md", note_id)
        except AoastError as exc:
            reason = sync.clean_reason(str(exc))
            problems.append(
                _Problem(
                    "unreadable",
                    note_id,
                    f"unreadable {note_id}: {reason}",
                    f"./aoast get {note_id}",
                )
            )
    return problems


def _expired_problems(snapshot: index.CheckSnapshot, now: datetime) -> list[_Problem]:
    cutoff = timeutil.format_utc(now)
    problems: list[_Problem] = []
    for note in snapshot.notes:
        if note.expiry is not None and note.expiry <= cutoff:
            short = _short_for(note.id, snapshot.listed_ids)
            title = commands.clean_title(note.title)
            problems.append(
                _Problem(
                    "expired",
                    note.id,
                    f"expired {short}: {title} ({note.expiry[:10]})",
                    f"./aoast archive {short}",
                )
            )
    return problems


def _classify_link_target(
    target: str,
    compact_keys: list[str],
    compact_pairs: list[tuple[str, str]],
    archived_only: set[str],
) -> str | None:
    lo = bisect_left(compact_keys, target)
    hi = bisect_left(compact_keys, target + "g")
    matches = hi - lo
    if matches == 0:
        return _NO_SUCH_NOTE
    if matches > 1:
        return "ambiguous"
    if compact_pairs[lo][1] in archived_only:
        return "archived"
    return None


def _broken_link_problems(snapshot: index.CheckSnapshot, archived_only: set[str]) -> list[_Problem]:
    compact_pairs = sorted((nid.replace("-", ""), nid) for nid in snapshot.listed_ids)
    compact_keys = [pair[0] for pair in compact_pairs]
    problems: list[_Problem] = []
    for src_id, target in snapshot.links:
        reason = _classify_link_target(target, compact_keys, compact_pairs, archived_only)
        if reason is None:
            continue
        short = _short_for(src_id, snapshot.listed_ids)
        problems.append(
            _Problem(
                "broken link",
                f"{src_id}:{target}",
                f"broken link {short} -> [[{target}]]: {reason}",
                f"./aoast get {short}",
            )
        )
    return problems


@dataclass(frozen=True)
class _SuccessorContext:
    indexed_by_id: dict[str, index.CheckNote]
    listed_set: set[str]
    archived_only: set[str]
    cutoff: str


_SUCCESSOR_NEXT = {
    "archived": "./aoast unarchive {target}",
    "unreadable": "./aoast get {target}",
    _NO_SUCH_NOTE: "./aoast get {source}",
}

_RELATION_NEXT = {
    "archived": "./aoast unarchive {target}",
    "unreadable": "./aoast get {target}",
    _NO_SUCH_NOTE: "./aoast unrelate {source} {target}",
}


def _classify_target(target: str, ctx: _SuccessorContext) -> str | None:
    if target in ctx.archived_only:
        return "archived"
    if target in ctx.indexed_by_id:
        return None
    if target in ctx.listed_set:
        return "unreadable"
    return _NO_SUCH_NOTE


def _classify_successor(target: str, ctx: _SuccessorContext) -> tuple[str, str] | None:
    reason = _classify_target(target, ctx)
    if reason is not None:
        return reason, _SUCCESSOR_NEXT[reason]
    t_note = ctx.indexed_by_id[target]
    if t_note.expiry is not None and t_note.expiry <= ctx.cutoff:
        return "expired", "./aoast get {source}"
    return None


def _unavailable_successor_problem(
    note: index.CheckNote, ctx: _SuccessorContext, listed_ids: tuple[str, ...]
) -> _Problem | None:
    target = note.superseded_by
    if target is None:
        return None
    classified = _classify_successor(target, ctx)
    if classified is None:
        return None
    why, next_template = classified
    short = _short_for(note.id, listed_ids)
    t_short = _short_for(target, listed_ids)
    return _Problem(
        "unavailable successor",
        note.id,
        f"unavailable successor {short} -> {t_short} ({why})",
        next_template.format(source=short, target=t_short),
    )


def _cycle_problem(
    note: index.CheckNote, ctx: _SuccessorContext, listed_ids: tuple[str, ...]
) -> _Problem | None:
    if note.superseded_by is None:
        return None
    chain = notes.follow_successors(
        note.id,
        lambda nid: ctx.indexed_by_id[nid].superseded_by if nid in ctx.indexed_by_id else None,
    )
    if not chain.cycle:
        return None
    short = _short_for(note.id, listed_ids)
    return _Problem(
        "supersede cycle", note.id, f"supersede cycle at {short}", f"./aoast get {short}"
    )


def _broken_relation_problems(
    snapshot: index.CheckSnapshot, ctx: _SuccessorContext
) -> list[_Problem]:
    problems: list[_Problem] = []
    for src, target, kind in snapshot.relations:
        reason = _classify_target(target, ctx)
        if reason is None:
            continue
        short = _short_for(src, snapshot.listed_ids)
        t_short = _short_for(target, snapshot.listed_ids)
        problems.append(
            _Problem(
                "broken relation",
                src,
                f"broken relation {short} -> {kind} {t_short} ({reason})",
                _RELATION_NEXT[reason].format(source=short, target=target),
            )
        )
    return problems


def _supersession_problems(
    snapshot: index.CheckSnapshot, archived_only: set[str], now: datetime
) -> list[_Problem]:
    ctx = _SuccessorContext(
        indexed_by_id={n.id: n for n in snapshot.notes},
        listed_set=set(snapshot.listed_ids),
        archived_only=archived_only,
        cutoff=timeutil.format_utc(now),
    )
    problems: list[_Problem] = []
    for note in snapshot.notes:
        unavail = _unavailable_successor_problem(note, ctx, snapshot.listed_ids)
        if unavail is not None:
            problems.append(unavail)
        cycle = _cycle_problem(note, ctx, snapshot.listed_ids)
        if cycle is not None:
            problems.append(cycle)
    problems.extend(_broken_relation_problems(snapshot, ctx))
    return problems


def _ahead_behind(root: Path) -> tuple[int, int] | None:
    try:
        branch = gitsync.run_git(root, "symbolic-ref", "--short", "-q", "HEAD")
        remote_ref = f"refs/remotes/origin/{branch}"
        found = gitsync.run_git(root, "for-each-ref", "--format=%(refname)", remote_ref)
        if found != remote_ref:
            return None
        ahead = int(gitsync.run_git(root, "rev-list", "--count", f"{remote_ref}..HEAD"))
        behind = int(gitsync.run_git(root, "rev-list", "--count", f"HEAD..{remote_ref}"))
    except AoastError:
        return None
    return ahead, behind


def _sync_problem(root: Path) -> tuple[str | None, list[_Problem]]:
    counts = _ahead_behind(root)
    if counts is None or counts[0] <= 0:
        return None, []
    ahead, behind = counts
    if behind > 0:
        return None, [
            _Problem(
                "diverged",
                "",
                f"diverged: {ahead} local commits not pushed, "
                f"{behind} upstream commits not merged (sync conflict; see the guide)",
                _CHECK_COMMAND,
            )
        ]
    push_warn = sync.push_pending(root)
    if push_warn is None:
        return None, []
    return push_warn, [
        _Problem(
            "unpushed",
            "",
            f"unpushed: {ahead} local commits not pushed "
            "(push failed; run check again when the remote is reachable)",
            _CHECK_COMMAND,
        )
    ]


def _bridge_sync_problems(root: Path, state: bridge.SyncState) -> list[_Problem]:
    if state.commit is None:
        return [
            _Problem("unsynced", "", "unsynced: never synced with the remote", _BRIDGE_PULL_NEXT)
        ]
    waiting_paths = bridge.waiting(root)
    problems = (
        [
            _Problem(
                "unsynced",
                "",
                f"unsynced: {len(waiting_paths)} changes waiting for the bridge ({_BRIDGE_DOCS_NEXT})",
                _SYNC_PLAN_NEXT,
            )
        ]
        if waiting_paths
        else []
    )
    problems.extend(
        _Problem(
            "conflict",
            path,
            f"conflict {path}: changed locally and on the remote (./aoast sync resolve {path} keeps your version)",
            f"./aoast sync resolve {path}",
        )
        for path in sorted(state.conflicts)
    )
    problems.extend(
        _Problem(
            "held",
            path,
            f"held {path}: its remote entry is skipped (not a regular note file); an owner must fix it",
            _BRIDGE_DOCS_NEXT,
        )
        for path in sorted(state.skipped)
    )
    return problems


def _uncommitted_problem(rel_path: str) -> _Problem:
    clean = sync.clean_reason(rel_path)
    return _Problem(
        "uncommitted",
        clean,
        f"uncommitted {clean} (not saved: not a valid note)",
        _CHECK_COMMAND,
    )


def _check_bridge(root: Path) -> tuple[list[_Problem], list[_Problem]]:
    try:
        state = bridge.read_state(root)
    except AoastError:
        return [], [
            _Problem(
                "unsynced",
                "",
                "unsynced: invalid sync state (delete .aoast/sync-state.json and run the pull steps again)",
                _BRIDGE_PULL_NEXT,
            )
        ]
    uncommitted = [
        _uncommitted_problem(p)
        for p in bridge.local_changes(root)
        if not scope.is_publishable(root, p)
    ]
    return uncommitted, _bridge_sync_problems(root, state)


def _format_report(total_notes: int, archived_count: int, problems: list[_Problem]) -> str:
    lines = [f"Checked {total_notes} notes ({archived_count} archived)."]
    if not problems:
        lines.append("No problems.")
        return "\n".join(lines) + "\n"
    ordered = sorted(problems, key=lambda p: (p.kind, p.item_id, p.line))
    lines.extend(p.line for p in ordered[:_MAX_PROBLEMS])
    if len(ordered) > _MAX_PROBLEMS:
        lines.append(f"and {len(ordered) - _MAX_PROBLEMS} more")
    lines.append(f"{len(ordered)} problems.")
    lines.append(f"Next: {ordered[0].next_cmd}")
    return "\n".join(lines) + "\n"


def _sync_git(root: Path, warnings: list[str]) -> tuple[list[_Problem], list[_Problem]]:
    valid_paths, uncommitted = _classify_pending(root)
    if valid_paths:
        publish_warn = sync.publish(root, valid_paths, "Check: save pending changes")
        if publish_warn is not None:
            warnings.append(publish_warn)
    pull_warn = sync.pull(root)
    if pull_warn is not None:
        warnings.append(pull_warn)
    push_warn, sync_problems = _sync_problem(root)
    if push_warn is not None:
        warnings.append(push_warn)
    return uncommitted, sync_problems


def check_repository(root: Path, now: datetime) -> commands.Output:
    """Publish valid pending changes, pull, rebuild the index, and report problems."""
    warnings: list[str] = []
    if bridge.is_bridge(root):
        uncommitted, sync_problems = _check_bridge(root)
    else:
        uncommitted, sync_problems = _sync_git(root, warnings)

    rebuild_warnings = index.rebuild(root)
    snapshot = index.read_check_snapshot(root)
    active_ids = set(repo.list_note_ids(root))
    archive_ids = _list_archive_ids(root)
    archived_only = set(archive_ids) - active_ids

    problems = [*uncommitted, *sync_problems]
    problems.extend(_parse_rebuild_warning(w) for w in rebuild_warnings)
    problems.extend(_archive_problems(root, snapshot.listed_ids, active_ids, archive_ids))
    problems.extend(_expired_problems(snapshot, now))
    problems.extend(_broken_link_problems(snapshot, archived_only))
    problems.extend(_supersession_problems(snapshot, archived_only, now))

    text = _format_report(len(snapshot.listed_ids), len(archived_only), problems)
    return commands.Output(text=text, warnings=tuple(warnings))
