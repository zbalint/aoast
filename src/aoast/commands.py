"""Application commands for storing, reading, and configuring notes."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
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
    ids: tuple[str, ...] = ()
    partial: bool = False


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
    status: str | None = None


@dataclass(frozen=True)
class StoreResult:
    """Outcome of `store_note`, `edit_note`, `archive_note`, `supersede_note`, or relation commands."""

    note: notes.Note
    short: str
    warnings: tuple[str, ...]
    successor_short: str | None = None
    target_short: str | None = None
    written: tuple[str, ...] = ()
    replaced: bool = False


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
        status=request.status,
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

    updated_note = replace(
        existing,
        title=title,
        tags=tags,
        updated=timeutil.truncate_seconds(now),
        expiry=expiry,
        body=body,
    )
    repo.write_note_file(root, updated_note)
    return StoreResult(note=updated_note, short=short, warnings=tuple(warnings))


def check_not_archived(root: Path, note_id: str, short: str) -> None:
    """Raise `AoastError` if the note is currently in `memory/archive/`."""
    located = repo.locate_note(root, note_id)
    if located is not None and located[1]:
        raise AoastError(f"{short} is archived; run ./aoast unarchive {short} first")


def _load_available_note(root: Path, note_id: str, now: datetime) -> notes.Note | None:
    located = repo.locate_note(root, note_id)
    if located is None or located[1]:
        return None
    try:
        loaded = repo.load_note(root, note_id)
    except AoastError:
        return None
    if loaded.expiry is not None and loaded.expiry <= now:
        return None
    return loaded


def _file_successor(root: Path, note_id: str) -> str | None:
    located = repo.locate_note(root, note_id)
    if located is None or located[1]:
        return None
    try:
        loaded = repo.load_note(root, note_id)
    except AoastError:
        return None
    return loaded.superseded_by


def _check_existing_successor(
    root: Path, old_note: notes.Note, ids: Sequence[str], now: datetime
) -> None:
    if old_note.superseded_by is None:
        return
    if _load_available_note(root, old_note.superseded_by, now) is not None:
        old_short = notes.short_id(old_note.id, ids)
        succ_short = notes.short_id(old_note.superseded_by, ids)
        raise AoastError(
            f"{old_short} is already superseded by {succ_short}; supersede that note instead"
        )


def _check_no_cycle(root: Path, old_id: str, new_id: str, ids: Sequence[str]) -> None:
    chain = notes.follow_successors(new_id, lambda nid: _file_successor(root, nid))
    if old_id in chain.ids:
        new_short = notes.short_id(new_id, ids)
        old_short = notes.short_id(old_id, ids)
        raise AoastError(f"{new_short} already leads to {old_short}; this would make a cycle")


def supersede_note(root: Path, old_prefix: str, new_prefix: str, reason: str) -> StoreResult:
    """Mark an active note as superseded by another active, non-expired note."""
    clean_reason = reason.strip()
    notes.validate_reason(clean_reason)
    ids = repo.list_note_ids(root, include_archived=True)
    old_id = repo.resolve_id(ids, old_prefix)
    new_id = repo.resolve_id(ids, new_prefix)
    if old_id == new_id:
        raise AoastError("a note cannot supersede itself")
    old_short = notes.short_id(old_id, ids)
    new_short = notes.short_id(new_id, ids)
    check_not_archived(root, old_id, old_short)
    check_not_archived(root, new_id, new_short)
    old_note = repo.load_note(root, old_id)
    new_note = repo.load_note(root, new_id)
    now = timeutil.utcnow()
    if new_note.expiry is not None and new_note.expiry <= now:
        raise AoastError(f"{new_short} is expired; supersede with an active note")
    _check_existing_successor(root, old_note, ids, now)
    _check_no_cycle(root, old_id, new_id, ids)

    updated_note = replace(
        old_note,
        updated=timeutil.truncate_seconds(now),
        superseded_by=new_id,
        supersede_reason=clean_reason,
    )
    repo.write_note_file(root, updated_note)
    return StoreResult(note=updated_note, short=old_short, warnings=(), successor_short=new_short)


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


def _format_ref_lines(label: str, hits: Sequence[index.Hit]) -> list[str]:
    lines = [f"{label}: {hit.short} {hit.title}" for hit in hits[:_MAX_BACKLINKS]]
    if len(hits) > _MAX_BACKLINKS:
        lines.append(f"{label}: and {len(hits) - _MAX_BACKLINKS} more")
    return lines


_INCOMING_LABELS = {
    "rationale": "rationale for",
    "evidence": "evidence for",
    "related": "related",
}


def _format_outgoing_relation(
    root: Path, rel: notes.Relation, ids: Sequence[str], now: datetime
) -> str:
    located = repo.locate_note(root, rel.target)
    if located is None:
        base = f"{rel.kind}: {rel.target[:13]} unknown (not found)"
    else:
        t_short = notes.short_id(rel.target, ids)
        try:
            target = repo.load_note(root, rel.target)
        except AoastError:
            base = f"{rel.kind}: {t_short} unknown (unreadable)"
        else:
            suffix = _successor_suffix(located[1], target, now)
            base = f"{rel.kind}: {t_short} {clean_title(target.title)}{suffix}"
    if rel.why is not None:
        return f"{base} - {clean_title(rel.why)}"
    return base


def _format_incoming_relations(
    incoming: Sequence[index.IncomingRelation], outgoing_related_shorts: set[str]
) -> list[str]:
    filtered = [
        inc
        for inc in incoming
        if not (inc.kind == "related" and inc.short in outgoing_related_shorts)
    ]
    lines: list[str] = []
    for inc in filtered[:_MAX_BACKLINKS]:
        label = _INCOMING_LABELS[inc.kind]
        line = f"{label}: {inc.short} {clean_title(inc.title)}"
        if inc.why is not None:
            line = f"{line} - {clean_title(inc.why)}"
        lines.append(line)
    if len(filtered) > _MAX_BACKLINKS:
        lines.append(f"incoming relations: and {len(filtered) - _MAX_BACKLINKS} more")
    return lines


def _index_ref_lines(
    root: Path, note: notes.Note, ids: Sequence[str]
) -> tuple[list[str], list[str], list[str], list[str]]:
    warnings: list[str] = []
    try:
        warnings.extend(index.refresh(root))
        preds = index.predecessors(root, note.id)
        incoming = index.relations_in(root, note.id)
        backlinks = index.backlinks(root, note.id)
    except AoastError as exc:
        warnings.append(f"warning: backlinks unavailable ({sync.clean_reason(str(exc))})")
        return [], [], [], warnings

    outgoing_related_shorts = {
        notes.short_id(rel.target, ids) for rel in note.relations if rel.kind == "related"
    }
    return (
        _format_ref_lines("supersedes", preds),
        _format_incoming_relations(incoming, outgoing_related_shorts),
        _format_ref_lines("linked from", backlinks),
        warnings,
    )


def _successor_suffix(is_archived: bool, target: notes.Note, now: datetime) -> str:
    if is_archived:
        return " (archived)"
    if target.expiry is not None and target.expiry <= now:
        return " (expired)"
    return ""


def _format_successor_line(root: Path, note: notes.Note, ids: Sequence[str], now: datetime) -> str:
    target_id = note.superseded_by or ""
    reason = clean_title(note.supersede_reason or "")
    located = repo.locate_note(root, target_id)
    if located is None:
        return f"superseded by: {target_id[:13]} unknown (not found) - {reason}"
    short = notes.short_id(target_id, ids)
    try:
        target = repo.load_note(root, target_id)
    except AoastError:
        return f"superseded by: {short} unknown (unreadable) - {reason}"
    suffix = _successor_suffix(located[1], target, now)
    return f"superseded by: {short} {clean_title(target.title)}{suffix} - {reason}"


def _last_available_in_chain(
    root: Path, chain_ids: Sequence[str], ids: Sequence[str], now: datetime
) -> str | None:
    for cid in reversed(chain_ids):
        cur = _load_available_note(root, cid, now)
        if cur is not None:
            return f"current: {notes.short_id(cur.id, ids)} {clean_title(cur.title)}"
    return None


def _supersession_lines(
    root: Path, note: notes.Note, ids: Sequence[str], now: datetime
) -> list[str]:
    if note.superseded_by is None:
        return []
    lines = [_format_successor_line(root, note, ids, now)]
    chain = notes.follow_successors(note.id, lambda nid: _file_successor(root, nid))
    if chain.cycle:
        lines.append("current: unknown (supersession cycle; run ./aoast check)")
        return lines
    if len(chain.ids) > 1:
        current_line = _last_available_in_chain(root, chain.ids, ids, now)
        if current_line is not None:
            lines.append(current_line)
    return lines


def _status_lines(note: notes.Note) -> list[str]:
    return [f"status: {note.status}"] if note.status is not None else []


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
    ]
    lines.extend(_status_lines(note))
    lines.extend(
        [
            f"created: {timeutil.format_utc(note.created)}",
            f"updated: {timeutil.format_utc(note.updated)}",
        ]
    )
    if located is not None and located[1]:
        lines.append("archived: yes")
    if note.expiry is not None:
        exp_text = timeutil.format_utc(note.expiry)
        if note.expiry <= now:
            exp_text = f"{exp_text} (expired)"
        lines.append(f"expiry: {exp_text}")

    lines.extend(_supersession_lines(root, note, ids, now))
    pred_lines, incoming_rel_lines, backlink_lines, warnings = _index_ref_lines(root, note, ids)
    lines.extend(pred_lines)
    for rel in note.relations:
        lines.append(_format_outgoing_relation(root, rel, ids, now))
    lines.extend(incoming_rel_lines)

    seen_links = dict.fromkeys(m.group(1) for m in notes.LINK_PATTERN.finditer(note.body))
    for link_text in seen_links:
        lines.append(_format_link_line(root, link_text, ids))

    lines.extend(backlink_lines)

    lines.append("---")
    lines.append(note.body)
    return Output(text="\n".join(lines) + "\n", warnings=tuple(warnings), ids=(note.id,))


_PARTIAL_HEADER = "No exact match; partial matches (each contains at least 2 of your words):"


def _task_label(hit: index.Hit) -> str:
    return f"  (task: {hit.status})" if hit.status is not None else ""


def _format_hits(hits: Sequence[index.Hit], empty_next: str, header: str | None = None) -> str:
    if not hits:
        return f"No notes found.\nNext: {empty_next}\n"
    lines: list[str] = [header] if header is not None else []
    for hit in hits:
        tags_part = f"  [{', '.join(hit.tags)}]" if hit.tags else ""
        task_part = _task_label(hit)
        sup_part = f"  (superseded by {hit.superseded_by})" if hit.superseded_by else ""
        lines.append(
            f"{hit.short}  {hit.title}{tags_part}{task_part}{sup_part}  {hit.updated[:10]}"
        )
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
        return Output(
            text=_format_hits(hits, "./aoast recent"),
            warnings=tuple(warnings),
            ids=tuple(hit.id for hit in hits),
        )
    partial_hits = index.search_partial(root, query, filt)
    return Output(
        text=_format_hits(partial_hits, "./aoast recent", _PARTIAL_HEADER),
        warnings=tuple(warnings),
        ids=tuple(hit.id for hit in partial_hits),
        partial=True,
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
        ids=tuple(hit.id for hit in hits),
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
