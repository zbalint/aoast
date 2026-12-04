"""Application commands for storing, reading, and configuring notes."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from aoast import config, index, notes, repo, sync, timeutil
from aoast.errors import AoastError

_MAX_BACKLINKS = 10


@dataclass(frozen=True)
class Output:
    """Command output text paired with stderr warnings."""

    text: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class SearchOptions:
    """Filter options for `search_notes`."""

    limit: int = 5
    tag: str | None = None
    include_expired: bool = False


@dataclass(frozen=True)
class NewNote:
    """Input parameters for `store_note`."""

    title: str
    tags: tuple[str, ...]
    body: str
    expiry_text: str | None = None


@dataclass(frozen=True)
class StoreResult:
    """Outcome of `store_note`, `edit_note`, or `archive_note`."""

    note: notes.Note
    short: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class EditRequest:
    """Input parameters for `edit_note`."""

    title: str | None = None
    body: str | None = None
    append: str | None = None
    tags: tuple[str, ...] | None = None
    expiry_text: str | None = None


def _resolve_expiry(root: Path, expiry_text: str | None, now: datetime) -> datetime | None:
    if expiry_text is None:
        return None
    tz = config.timezone(root)
    expiry = timeutil.parse_expiry(expiry_text, tz)
    if expiry <= now:
        raise AoastError("expiry is in the past")
    return expiry


def _link_warnings(body: str, existing_ids: Sequence[str]) -> tuple[str, ...]:
    warnings: list[str] = []
    seen = dict.fromkeys(m.group(1) for m in notes.LINK_PATTERN.finditer(body))
    for link_text in seen:
        try:
            repo.resolve_id(existing_ids, link_text)
        except AoastError:
            warnings.append(f"warning: [[{link_text}]] does not match exactly one note")
    return tuple(warnings)


def _duplicate_title_warnings(
    root: Path, title: str, *, exclude_id: str | None = None
) -> list[str]:
    warnings: list[str] = []
    try:
        warnings.extend(index.refresh(root))
        for hit in index.same_title(root, title):
            if hit.id != exclude_id:
                warnings.append(f'warning: a note titled "{hit.title}" already exists: {hit.short}')
    except AoastError as exc:
        warnings.append(f"warning: duplicate-title check skipped ({sync.clean_reason(str(exc))})")
    return warnings


def store_note(root: Path, request: NewNote) -> StoreResult:
    """Validate, write, and return a newly stored note."""
    now = timeutil.utcnow()
    title = request.title.strip()
    body = request.body.rstrip()
    notes.validate_new(title, request.tags, body)
    expiry = _resolve_expiry(root, request.expiry_text, now)
    warnings = _duplicate_title_warnings(root, title)
    existing_ids = repo.list_note_ids(root, include_archived=True)
    warnings.extend(_link_warnings(body, existing_ids))

    note_id = notes.new_id(now)
    stamp = timeutil.truncate_seconds(now)
    note = notes.Note(
        id=note_id,
        title=title,
        tags=request.tags,
        created=stamp,
        updated=stamp,
        expiry=expiry,
        body=body,
    )
    repo.write_note_file(root, note)
    short = notes.short_id(note_id, [*existing_ids, note_id])
    return StoreResult(note=note, short=short, warnings=tuple(warnings))


def _validate_edit_request(request: EditRequest) -> None:
    has_change = any(
        val is not None
        for val in (request.title, request.body, request.append, request.tags, request.expiry_text)
    )
    if not has_change:
        raise AoastError("nothing to edit")
    if request.body is not None and request.append is not None:
        raise AoastError("cannot pass both --body and --append")


def _resolve_edited_body(existing_body: str, request: EditRequest) -> str:
    if request.body is not None:
        return request.body.rstrip()
    if request.append is not None:
        return f"{existing_body}\n\n{request.append.rstrip()}"
    return existing_body


def _resolve_edited_expiry(
    root: Path, existing_expiry: datetime | None, expiry_text: str | None, now: datetime
) -> datetime | None:
    if expiry_text is None:
        return existing_expiry
    if expiry_text == "none":
        return None
    return _resolve_expiry(root, expiry_text, now)


def edit_note(root: Path, prefix: str, request: EditRequest) -> StoreResult:
    """Validate, update, and return an existing active note."""
    _validate_edit_request(request)
    ids = repo.list_note_ids(root, include_archived=True)
    note_id = repo.resolve_id(ids, prefix)
    short = notes.short_id(note_id, ids)
    located = repo.locate_note(root, note_id)
    if located is not None and located[1]:
        raise AoastError(f"{short} is archived; run ./aoast unarchive {short} first")
    existing = repo.load_note(root, note_id)

    now = timeutil.utcnow()
    title = request.title.strip() if request.title is not None else existing.title
    tags = request.tags if request.tags is not None else existing.tags
    body = _resolve_edited_body(existing.body, request)
    notes.validate_new(title, tags, body)
    expiry = _resolve_edited_expiry(root, existing.expiry, request.expiry_text, now)

    warnings: list[str] = []
    if index.title_key(title) != index.title_key(existing.title):
        warnings.extend(_duplicate_title_warnings(root, title, exclude_id=note_id))
    warnings.extend(_link_warnings(body, ids))

    updated_note = notes.Note(
        id=existing.id,
        title=title,
        tags=tags,
        created=existing.created,
        updated=timeutil.truncate_seconds(now),
        expiry=expiry,
        body=body,
    )
    repo.write_note_file(root, updated_note)
    return StoreResult(note=updated_note, short=short, warnings=tuple(warnings))


def archive_note(root: Path, prefix: str, *, archive: bool) -> StoreResult:
    """Move an existing note between `memory/` and `memory/archive/`."""
    ids = repo.list_note_ids(root, include_archived=True)
    note_id = repo.resolve_id(ids, prefix)
    short = notes.short_id(note_id, ids)
    located = repo.locate_note(root, note_id)
    is_archived = located is not None and located[1]
    if archive and is_archived:
        raise AoastError(f"{short} is already archived")
    if not archive and not is_archived:
        raise AoastError(f"{short} is not archived")
    note = repo.load_note(root, note_id)
    repo.move_note(root, note_id, archive=archive)
    return StoreResult(note=note, short=short, warnings=())


def clean_title(title: str) -> str:
    """Sanitize a note title for terminal display."""
    return sync.clean_reason(title)


def _format_link_line(root: Path, link_text: str, ids: Sequence[str]) -> str:
    try:
        target_id = repo.resolve_id(ids, link_text)
    except AoastError:
        return f"links: {link_text} (not found)"
    try:
        target = repo.load_note(root, target_id)
    except AoastError:
        return f"links: {link_text} (unreadable)"
    located = repo.locate_note(root, target_id)
    suffix = " (archived)" if located is not None and located[1] else ""
    return f"links: {notes.short_id(target_id, ids)} {clean_title(target.title)}{suffix}"


def _backlink_lines(root: Path, note_id: str) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    try:
        warnings.extend(index.refresh(root))
        backlinks = index.backlinks(root, note_id)
    except AoastError as exc:
        warnings.append(f"warning: backlinks unavailable ({sync.clean_reason(str(exc))})")
        return [], warnings

    lines = [f"linked from: {hit.short} {hit.title}" for hit in backlinks[:_MAX_BACKLINKS]]
    if len(backlinks) > _MAX_BACKLINKS:
        lines.append(f"linked from: and {len(backlinks) - _MAX_BACKLINKS} more")
    return lines, warnings


def get_note(root: Path, prefix: str) -> Output:
    """Format a note, its resolved links, and its backlinks for display."""
    ids = repo.list_note_ids(root, include_archived=True)
    note_id = repo.resolve_id(ids, prefix)
    located = repo.locate_note(root, note_id)
    note = repo.load_note(root, note_id)
    now = timeutil.utcnow()

    lines = [
        f"id: {note.id}",
        f"title: {clean_title(note.title)}",
        f"tags: {', '.join(note.tags)}" if note.tags else "tags:",
        f"created: {timeutil.format_utc(note.created)}",
        f"updated: {timeutil.format_utc(note.updated)}",
    ]
    if located is not None and located[1]:
        lines.append("archived: yes")
    if note.expiry is not None:
        exp_text = timeutil.format_utc(note.expiry)
        if note.expiry <= now:
            exp_text = f"{exp_text} (expired)"
        lines.append(f"expiry: {exp_text}")

    seen_links = dict.fromkeys(m.group(1) for m in notes.LINK_PATTERN.finditer(note.body))
    for link_text in seen_links:
        lines.append(_format_link_line(root, link_text, ids))

    backlink_lines, warnings = _backlink_lines(root, note_id)
    lines.extend(backlink_lines)

    lines.append("---")
    lines.append(note.body)
    return Output(text="\n".join(lines) + "\n", warnings=tuple(warnings))


_PARTIAL_HEADER = "No exact match; partial matches (each contains at least 2 of your words):"


def _format_hits(hits: Sequence[index.Hit], empty_next: str, header: str | None = None) -> str:
    if not hits:
        return f"No notes found.\nNext: {empty_next}\n"
    lines: list[str] = [header] if header is not None else []
    for hit in hits:
        tags_part = f"  [{', '.join(hit.tags)}]" if hit.tags else ""
        lines.append(f"{hit.short}  {hit.title}{tags_part}  {hit.updated[:10]}")
        if hit.snippet:
            lines.append(f"    {hit.snippet}")
    lines.append(f"Next: ./aoast get {hits[0].short}")
    return "\n".join(lines) + "\n"


def search_notes(
    root: Path,
    query: str,
    options: SearchOptions = SearchOptions(),
) -> Output:
    """Refresh the index and return formatted search hits."""
    warnings = index.refresh(root)
    filt = index.Filter(
        limit=options.limit,
        tag=options.tag,
        include_expired=options.include_expired,
        now=timeutil.utcnow(),
    )
    hits = index.search(root, query, filt)
    if hits:
        return Output(text=_format_hits(hits, "./aoast recent"), warnings=tuple(warnings))
    partial_hits = index.search_partial(root, query, filt)
    return Output(
        text=_format_hits(partial_hits, "./aoast recent", _PARTIAL_HEADER),
        warnings=tuple(warnings),
    )


def recent_notes(root: Path, *, limit: int = 10, tag: str | None = None) -> Output:
    """Refresh the index and return formatted recently updated notes."""
    warnings = index.refresh(root)
    filt = index.Filter(
        limit=limit,
        tag=tag,
        include_expired=False,
        now=timeutil.utcnow(),
    )
    hits = index.recent(root, filt)
    return Output(
        text=_format_hits(hits, './aoast store "<title>" --body <text>'),
        warnings=tuple(warnings),
    )


def config_text(root: Path) -> str:
    """Format all configured settings for display."""
    settings = config.load(root)
    if not settings:
        return "no settings\n"
    return "".join(f"{key}: {settings[key]}\n" for key in sorted(settings))


def set_config(root: Path, key: str, value: str) -> str:
    """Set a configuration key and return the confirmation line."""
    config.set_value(root, key, value)
    return f"Set {key} to {value}\n"
