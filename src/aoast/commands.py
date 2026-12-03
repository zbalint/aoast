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
    """Outcome of `store_note`."""

    note: notes.Note
    short: str
    warnings: tuple[str, ...]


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


def _duplicate_title_warnings(root: Path, title: str) -> list[str]:
    warnings: list[str] = []
    try:
        warnings.extend(index.refresh(root))
        for hit in index.same_title(root, title):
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
    existing_ids = repo.list_note_ids(root)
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


def _format_link_line(root: Path, link_text: str, ids: Sequence[str]) -> str:
    try:
        target_id = repo.resolve_id(ids, link_text)
    except AoastError:
        return f"links: {link_text} (not found)"
    try:
        target = repo.load_note(root, target_id)
    except AoastError:
        return f"links: {link_text} (unreadable)"
    return f"links: {notes.short_id(target_id, ids)} {target.title}"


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
    ids = repo.list_note_ids(root)
    note_id = repo.resolve_id(ids, prefix)
    note = repo.load_note(root, note_id)
    now = timeutil.utcnow()

    lines = [
        f"id: {note.id}",
        f"title: {note.title}",
        f"tags: {', '.join(note.tags)}" if note.tags else "tags:",
        f"created: {timeutil.format_utc(note.created)}",
        f"updated: {timeutil.format_utc(note.updated)}",
    ]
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


def _format_hits(hits: Sequence[index.Hit], empty_next: str) -> str:
    if not hits:
        return f"No notes found.\nNext: {empty_next}\n"
    lines: list[str] = []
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
    return Output(text=_format_hits(hits, "./aoast recent"), warnings=tuple(warnings))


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
