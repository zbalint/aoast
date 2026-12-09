"""Note model, ids, Markdown serialization, and write-time validation."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import os
import re
import unicodedata
import uuid

from aoast import timeutil
from aoast.errors import AoastError

LINK_PATTERN = re.compile(r"\[\[([0-9a-f-]+)\]\]")

_CANONICAL_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
_PREFIX_RE = re.compile(r"[0-9a-f]{8,32}")
_TAG_RE = re.compile(r"[a-z0-9-]{1,40}")

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MS_DELTA = timedelta(milliseconds=1)

_REQUIRED_KEYS = frozenset({"id", "title", "tags", "created", "updated"})
_ALLOWED_KEYS = _REQUIRED_KEYS | frozenset({"expiry", "superseded_by", "supersede_reason"})
_SHORT_LENGTHS = (13, *range(16, 37))

_MAX_TITLE_LEN = 120
_MAX_TAGS = 8
_MAX_BODY_BYTES = 20_000
_MAX_REASON_LEN = 200
MAX_CHAIN_HOPS = 100


@dataclass(frozen=True)
class Note:
    """In-memory representation of a Markdown note."""

    id: str
    title: str
    tags: tuple[str, ...]
    created: datetime
    updated: datetime
    expiry: datetime | None
    body: str
    superseded_by: str | None = None
    supersede_reason: str | None = None


@dataclass(frozen=True)
class SuccessorChain:
    """Result of walking `superseded_by` links from a starting note."""

    ids: tuple[str, ...]
    cycle: bool


def is_canonical_id(text: str) -> bool:
    """Return True if `text` is a canonical lowercase UUIDv7 string."""
    return _CANONICAL_ID_RE.fullmatch(text) is not None


def new_id(now: datetime) -> str:
    """Generate a canonical lowercase UUIDv7 string from `now`."""
    ms = (now.astimezone(UTC) - _EPOCH) // _MS_DELTA
    rand = bytearray(os.urandom(10))
    raw = bytearray(ms.to_bytes(6, "big")) + rand
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(raw)))


def short_id(note_id: str, all_ids: Sequence[str]) -> str:
    """Return the shortest prefix of `note_id` (13 or 16..36) unique among `all_ids`."""
    others = [other for other in all_ids if other != note_id]
    for length in _SHORT_LENGTHS:
        prefix = note_id[:length]
        if not any(other.startswith(prefix) for other in others):
            return prefix
    return note_id


def normalize_prefix(text: str) -> str:
    """Normalize an id prefix by removing hyphens and validating 8..32 lowercase hex digits."""
    cleaned = text.replace("-", "")
    if not _PREFIX_RE.fullmatch(cleaned):
        raise AoastError("an id prefix is 8 to 32 hex digits, with or without hyphens")
    return cleaned


def render_note(note: Note) -> str:
    """Render `note` into its canonical Markdown representation."""
    tags_str = ", ".join(note.tags)
    lines = [
        "---",
        f"id: {note.id}",
        f"title: {note.title}",
        f"tags: [{tags_str}]",
        f"created: {timeutil.format_utc(note.created)}",
        f"updated: {timeutil.format_utc(note.updated)}",
    ]
    if note.expiry is not None:
        lines.append(f"expiry: {timeutil.format_utc(note.expiry)}")
    if note.superseded_by is not None:
        lines.append(f"superseded_by: {note.superseded_by}")
    if note.supersede_reason is not None:
        lines.append(f"supersede_reason: {note.supersede_reason}")
    lines.append("---")
    lines.append(note.body)
    return "\n".join(lines) + "\n"


def _strip_trailing_newline(body: str) -> str:
    return body[:-1] if body.endswith("\n") else body


def _find_closing_fence(lines: list[str], source: str) -> int:
    for idx in range(1, len(lines)):
        if lines[idx] == "---":
            return idx
    raise AoastError(f"{source}: missing closing '---' front-matter delimiter")


def _split_front_matter(text: str, source: str) -> tuple[list[str], str]:
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise AoastError(f"{source}: missing opening '---' front-matter delimiter")
    end_idx = _find_closing_fence(lines, source)
    body = _strip_trailing_newline("\n".join(lines[end_idx + 1 :]))
    return lines[1:end_idx], body


def _parse_kv_line(line: str, source: str) -> tuple[str, str]:
    if ": " in line:
        key, value = line.split(": ", 1)
        return key, value
    if line.endswith(":"):
        return line[:-1], ""
    raise AoastError(f"{source}: malformed front-matter line {line!r}")


def _parse_tag_item(part: str, source: str) -> str:
    tag = part.strip(" ")
    if not _TAG_RE.fullmatch(tag):
        raise AoastError(f"{source}: invalid tag {tag!r}")
    return tag


def _parse_tags(raw: str, source: str) -> tuple[str, ...]:
    if not (raw.startswith("[") and raw.endswith("]")):
        raise AoastError(f"{source}: malformed tags {raw!r}")
    inner = raw[1:-1]
    if inner == "":
        return ()
    return tuple(_parse_tag_item(part, source) for part in inner.split(","))


def _parse_timestamp_field(raw: str, field: str, source: str) -> datetime:
    try:
        return timeutil.parse_utc(raw)
    except AoastError as exc:
        raise AoastError(f"{source}: invalid {field}: {exc}") from exc


def _add_field(fields: dict[str, str], line: str, source: str) -> None:
    key, value = _parse_kv_line(line, source)
    if key not in _ALLOWED_KEYS:
        raise AoastError(f"{source}: unknown front-matter key {key!r}")
    if key in fields:
        raise AoastError(f"{source}: duplicate front-matter key {key!r}")
    fields[key] = value


def _parse_fields(fm_lines: list[str], source: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in fm_lines:
        _add_field(fields, line, source)
    missing = sorted(_REQUIRED_KEYS - fields.keys())
    if missing:
        raise AoastError(f"{source}: missing front-matter key(s): {', '.join(missing)}")
    return fields


def _validate_superseded_by(superseded_by: str, note_id: str, source: str) -> None:
    if not is_canonical_id(superseded_by):
        raise AoastError(f"{source}: invalid superseded_by {superseded_by!r}")
    if superseded_by == note_id:
        raise AoastError(f"{source}: note cannot supersede itself")


def _parse_supersession(
    fields: dict[str, str], note_id: str, source: str
) -> tuple[str | None, str | None]:
    has_by = "superseded_by" in fields
    has_reason = "supersede_reason" in fields
    if has_by != has_reason:
        raise AoastError(f"{source}: superseded_by and supersede_reason must appear together")
    if not has_by:
        return None, None
    superseded_by = fields["superseded_by"]
    _validate_superseded_by(superseded_by, note_id, source)
    try:
        validate_reason(fields["supersede_reason"])
    except AoastError as exc:
        raise AoastError(f"{source}: invalid supersede_reason: {exc}") from exc
    return superseded_by, fields["supersede_reason"]


def parse_note(text: str, source: str) -> Note:
    """Parse a note from `text`, attributing any format error to `source`."""
    fm_lines, body = _split_front_matter(text, source)
    fields = _parse_fields(fm_lines, source)
    note_id = fields["id"]
    if not is_canonical_id(note_id):
        raise AoastError(f"{source}: invalid note id {note_id!r}")
    expiry = (
        _parse_timestamp_field(fields["expiry"], "expiry", source) if "expiry" in fields else None
    )
    superseded_by, supersede_reason = _parse_supersession(fields, note_id, source)
    return Note(
        id=note_id,
        title=fields["title"],
        tags=_parse_tags(fields["tags"], source),
        created=_parse_timestamp_field(fields["created"], "created", source),
        updated=_parse_timestamp_field(fields["updated"], "updated", source),
        expiry=expiry,
        body=body,
        superseded_by=superseded_by,
        supersede_reason=supersede_reason,
    )


def _has_control_chars(text: str, categories: frozenset[str], allowed: str = "") -> bool:
    return any(unicodedata.category(ch) in categories and ch not in allowed for ch in text)


def _validate_short_line(text: str, label: str, max_len: int) -> None:
    if not text:
        raise AoastError(f"{label} must not be empty")
    if len(text) > max_len:
        raise AoastError(f"{label} must be at most {max_len} characters")
    if _has_control_chars(text, frozenset({"Cc", "Zl", "Zp"})):
        raise AoastError(f"{label} must not contain control or line-break characters")


def _validate_title(title: str) -> None:
    _validate_short_line(title, "title", _MAX_TITLE_LEN)


def _validate_tags(tags: Sequence[str]) -> None:
    if len(tags) > _MAX_TAGS:
        raise AoastError(f"at most {_MAX_TAGS} tags are allowed")
    seen: set[str] = set()
    for tag in tags:
        if not _TAG_RE.fullmatch(tag):
            raise AoastError(f"invalid tag {tag!r}: must match [a-z0-9-]{{1,40}}")
        if tag in seen:
            raise AoastError(f"duplicate tag {tag!r}")
        seen.add(tag)


def _validate_body_size(body: str) -> None:
    if not body:
        raise AoastError("body must not be empty")
    if len(body.encode("utf-8")) > _MAX_BODY_BYTES:
        raise AoastError(f"body must be at most {_MAX_BODY_BYTES} UTF-8 bytes")


def _validate_body(body: str) -> None:
    _validate_body_size(body)
    if _has_control_chars(body, frozenset({"Cc"}), "\n\t"):
        raise AoastError("body must not contain control characters other than newline and tab")


def validate_reason(reason: str) -> None:
    """Validate a one-line supersession reason."""
    _validate_short_line(reason, "supersede reason", _MAX_REASON_LEN)
    if reason != reason.strip():
        raise AoastError("supersede reason must not have leading or trailing whitespace")


def follow_successors(start: str, lookup: Callable[[str], str | None]) -> SuccessorChain:
    """Walk `superseded_by` links from `start`, stopping on None, cycle, or `MAX_CHAIN_HOPS`."""
    visited: set[str] = {start}
    chain: list[str] = []
    current = start
    for _ in range(MAX_CHAIN_HOPS):
        nxt = lookup(current)
        if nxt is None:
            return SuccessorChain(ids=tuple(chain), cycle=False)
        if nxt in visited:
            return SuccessorChain(ids=tuple(chain), cycle=True)
        visited.add(nxt)
        chain.append(nxt)
        current = nxt
    return SuccessorChain(ids=tuple(chain), cycle=False)


def validate_new(title: str, tags: Sequence[str], body: str) -> None:
    """Validate write-time rules for a new note."""
    _validate_title(title)
    _validate_tags(tags)
    _validate_body(body)
