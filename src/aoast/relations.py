"""Typed outgoing and symmetric note relation commands."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from aoast import commands, notes, repo, timeutil
from aoast.errors import AoastError


@dataclass(frozen=True)
class RelateRequest:
    """Input parameters for `relate_notes`."""

    from_prefix: str
    to_prefix: str
    kind: str = "related"
    why: str | None = None


def _check_not_archived(root: Path, note_id: str, short: str) -> None:
    located = repo.locate_note(root, note_id)
    if located is not None and located[1]:
        raise AoastError(f"{short} is archived; run ./aoast unarchive {short} first")


def _validate_relate_args(kind: str, why: str | None) -> str | None:
    if kind not in notes.RELATION_KINDS:
        raise AoastError("relation kind must be one of rationale, evidence, related")
    if why is None:
        return None
    clean_why = why.strip()
    notes.validate_explanation(clean_why)
    return clean_why


def _load_relation_target(root: Path, to_id: str, to_short: str) -> notes.Note:
    _check_not_archived(root, to_id, to_short)
    try:
        return repo.load_note(root, to_id)
    except AoastError as exc:
        raise AoastError(f"{to_short} is unreadable; run ./aoast check") from exc


def _check_reverse_related(
    shorts: tuple[str, str],
    to_note: notes.Note,
    from_id: str,
    clean_why: str | None,
) -> bool:
    from_short, to_short = shorts
    reverse = next(
        (r for r in to_note.relations if r.target == from_id and r.kind == "related"),
        None,
    )
    if reverse is None:
        return False
    if clean_why is None or clean_why == reverse.why:
        return True
    raise AoastError(
        f"{from_short} and {to_short} are already related (stored on {to_short}); "
        f"to change the explanation run ./aoast relate {to_short} {from_short} "
        f'--kind related --why "{clean_why}"'
    )


def _updated_relations(
    existing: tuple[notes.Relation, ...],
    new_rel: notes.Relation,
    existing_idx: int | None,
    from_short: str,
) -> tuple[notes.Relation, ...]:
    if existing_idx is not None:
        return (*existing[:existing_idx], new_rel, *existing[existing_idx + 1 :])
    if len(existing) >= notes.MAX_RELATIONS:
        raise AoastError(
            f"{from_short} already has {notes.MAX_RELATIONS} relations; "
            f"run ./aoast unrelate {from_short} <target> to remove one"
        )
    return (*existing, new_rel)


def _resolve_relate_notes(
    root: Path, request: RelateRequest, ids: Sequence[str]
) -> tuple[notes.Note, notes.Note, str, str]:
    from_id = repo.resolve_id(ids, request.from_prefix)
    to_id = repo.resolve_id(ids, request.to_prefix)
    if from_id == to_id:
        raise AoastError("a note cannot be related to itself")
    from_short = notes.short_id(from_id, ids)
    to_short = notes.short_id(to_id, ids)
    _check_not_archived(root, from_id, from_short)
    return (
        repo.load_note(root, from_id),
        _load_relation_target(root, to_id, to_short),
        from_short,
        to_short,
    )


def _is_relate_noop(
    from_note: notes.Note,
    to_note: notes.Note,
    new_rel: notes.Relation,
    shorts: tuple[str, str],
) -> tuple[bool, int | None]:
    existing_idx = next(
        (i for i, r in enumerate(from_note.relations) if r.target == new_rel.target), None
    )
    if existing_idx is not None:
        return from_note.relations[existing_idx] == new_rel, existing_idx
    if new_rel.kind == "related":
        return _check_reverse_related(shorts, to_note, from_note.id, new_rel.why), None
    return False, None


def relate_notes(root: Path, request: RelateRequest) -> commands.StoreResult:
    """Add or replace a typed outgoing relation from one active note to another."""
    clean_why = _validate_relate_args(request.kind, request.why)
    ids = repo.list_note_ids(root, include_archived=True)
    from_note, to_note, from_short, to_short = _resolve_relate_notes(root, request, ids)
    new_rel = notes.Relation(kind=request.kind, target=to_note.id, why=clean_why)
    is_noop, existing_idx = _is_relate_noop(from_note, to_note, new_rel, (from_short, to_short))
    if is_noop:
        return commands.StoreResult(
            note=from_note, short=from_short, warnings=(), target_short=to_short
        )

    new_relations = _updated_relations(from_note.relations, new_rel, existing_idx, from_short)
    updated_note = replace(
        from_note,
        updated=timeutil.truncate_seconds(timeutil.utcnow()),
        relations=new_relations,
    )
    repo.write_note_file(root, updated_note)
    return commands.StoreResult(
        note=updated_note,
        short=from_short,
        warnings=(),
        target_short=to_short,
        written=(from_note.id,),
        replaced=existing_idx is not None,
    )


def _resolve_unrelate_target(ids: Sequence[str], from_note: notes.Note, to_prefix: str) -> str:
    normalized = notes.normalize_prefix(to_prefix)
    listed = [nid for nid in ids if nid.replace("-", "").startswith(normalized)]
    if listed:
        return repo.resolve_id(listed, to_prefix)
    dangling = [rel.target for rel in from_note.relations]
    return repo.resolve_id(dangling, to_prefix)


def _try_load_note(root: Path, note_id: str) -> notes.Note | None:
    if repo.locate_note(root, note_id) is None:
        return None
    try:
        return repo.load_note(root, note_id)
    except AoastError:
        return None


def _has_related_to(note: notes.Note | None, target_id: str) -> bool:
    return note is not None and any(
        r.target == target_id and r.kind == "related" for r in note.relations
    )


def _load_to_note_if_needed(
    root: Path, to_id: str, from_rel: notes.Relation | None
) -> notes.Note | None:
    if from_rel is not None and from_rel.kind != "related":
        return None
    return _try_load_note(root, to_id)


def _strip_relation(
    note: notes.Note, target_id: str, stamp: datetime, *, related_only: bool = False
) -> notes.Note:
    kept = tuple(
        r for r in note.relations if r.target != target_id or (related_only and r.kind != "related")
    )
    return replace(note, updated=stamp, relations=kept)


def _write_unrelate(
    root: Path,
    from_note: notes.Note,
    to_id: str,
    to_note: notes.Note | None,
) -> tuple[notes.Note, tuple[str, ...]]:
    stamp = timeutil.truncate_seconds(timeutil.utcnow())
    written: list[str] = []
    result_note = from_note
    if any(r.target == to_id for r in from_note.relations):
        result_note = _strip_relation(from_note, to_id, stamp)
        repo.write_note_file(root, result_note)
        written.append(from_note.id)
    if _has_related_to(to_note, from_note.id) and to_note is not None:
        repo.write_note_file(root, _strip_relation(to_note, from_note.id, stamp, related_only=True))
        written.append(to_note.id)
    return result_note, tuple(written)


def unrelate_notes(root: Path, from_prefix: str, to_prefix: str) -> commands.StoreResult:
    """Remove a relation between two notes (including both sides of a duplicate `related` pair)."""
    ids = repo.list_note_ids(root, include_archived=True)
    from_id = repo.resolve_id(ids, from_prefix)
    from_short = notes.short_id(from_id, ids)
    from_note = repo.load_note(root, from_id)
    to_id = _resolve_unrelate_target(ids, from_note, to_prefix)
    to_short = notes.short_id(to_id, [*ids, to_id])

    from_rel = next((r for r in from_note.relations if r.target == to_id), None)
    to_note = _load_to_note_if_needed(root, to_id, from_rel)
    has_to_related = _has_related_to(to_note, from_id)
    targets = tuple(
        (nid, sh)
        for nid, sh, cond in (
            (from_id, from_short, from_rel is not None),
            (to_id, to_short, has_to_related),
        )
        if cond
    )
    if not targets:
        raise AoastError(f"no relation between {from_short} and {to_short}")
    for nid, sh in targets:
        _check_not_archived(root, nid, sh)

    result_note, written = _write_unrelate(root, from_note, to_id, to_note)
    return commands.StoreResult(
        note=result_note,
        short=from_short,
        warnings=(),
        target_short=to_short,
        written=written,
    )
