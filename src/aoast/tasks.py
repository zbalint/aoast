"""Task-tracking commands built on top of notes."""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from aoast import commands, index, notes, repo, timeutil
from aoast.errors import AoastError

_TRANSITIONS: dict[str, tuple[str, frozenset[str]]] = {
    "start": ("in-progress", frozenset({"planned"})),
    "done": ("done", frozenset({"planned", "in-progress"})),
    "reopen": ("planned", frozenset({"in-progress", "done"})),
}

_STATUS_FILTERS: dict[str, tuple[str, ...]] = {
    "open": ("planned", "in-progress"),
    "all": notes.TASK_STATUSES,
    "planned": ("planned",),
    "in-progress": ("in-progress",),
    "done": ("done",),
}


def add_task(root: Path, title: str, tags: Sequence[str], body: str | None) -> commands.StoreResult:
    """Create a new task note in `planned` status."""
    effective_body = body if body is not None and body.strip() else title.strip()
    request = commands.NewNote(
        title=title,
        tags=tuple(tags),
        body=effective_body,
        status="planned",
    )
    return commands.store_note(root, request)


def change_status(root: Path, prefix: str, verb: str) -> commands.StoreResult:
    """Transition an active task's status according to `verb` (`start`, `done`, or `reopen`)."""
    transition = _TRANSITIONS.get(verb)
    if transition is None:
        raise AoastError(f"unknown task command {verb!r}")
    new_status, allowed = transition
    ids = repo.list_note_ids(root, include_archived=True)
    note_id = repo.resolve_id(ids, prefix)
    short = notes.short_id(note_id, ids)
    commands.check_not_archived(root, note_id, short)
    existing = repo.load_note(root, note_id)
    if existing.status is None:
        safe_title = commands.clean_title(existing.title)
        raise AoastError(f'{short} is not a task; create one with ./aoast task add "{safe_title}"')
    if existing.status == new_status:
        return commands.StoreResult(note=existing, short=short, warnings=(), written=())
    if existing.status not in allowed:
        raise AoastError(f"{short} is {existing.status}; cannot {verb}")
    updated_note = replace(
        existing,
        status=new_status,
        updated=timeutil.truncate_seconds(timeutil.utcnow()),
    )
    repo.write_note_file(root, updated_note)
    return commands.StoreResult(note=updated_note, short=short, warnings=(), written=(note_id,))


def _format_task_row(row: index.TaskRow) -> str:
    sup_part = f"  (superseded by {row.superseded_by})" if row.superseded_by else ""
    return f"{row.short}  [{row.status}]  {commands.clean_title(row.title)}{sup_part}"


def list_tasks(root: Path, status: str = "open", limit: int = 20) -> commands.Output:
    """Refresh the index and return formatted tasks matching `status`."""
    statuses = _STATUS_FILTERS.get(status)
    if statuses is None:
        raise AoastError(f"invalid task status filter {status!r}")
    if not 1 <= limit <= index.MAX_LIMIT:
        raise AoastError(f"limit must be between 1 and {index.MAX_LIMIT}")
    warnings = index.refresh(root)
    rows, total = index.tasks(root, statuses, limit)
    if not rows:
        return commands.Output(
            text='No tasks.\nNext: ./aoast task add "<title>"\n',
            warnings=tuple(warnings),
        )
    lines = [_format_task_row(row) for row in rows]
    if total > limit:
        lines.append(f"and {total - limit} more")
    lines.append(f"Next: ./aoast get {rows[0].short}")
    return commands.Output(text="\n".join(lines) + "\n", warnings=tuple(warnings))
