"""Shared file-reading helpers and corpus loading for the retrieval benchmark."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import re

from aoast import notes, timeutil
from aoast.errors import AoastError

MAX_FILE_BYTES = 1024 * 1024
MAX_NOTES = 2000
MAX_NOTE_BYTES = 65_536
SUPERSEDE_REASON = "replaced in the benchmark corpus"

EXPIRY_BEFORE = datetime(2020, 1, 1, tzinfo=UTC)
EXPIRY_AFTER = datetime(2100, 1, 1, tzinfo=UTC)

_KEBAB_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CORPUS_REQUIRED = frozenset({"key", "title", "tags", "body", "updated"})
_CORPUS_ALLOWED = _CORPUS_REQUIRED | frozenset({"expiry", "superseded_by", "archived"})


class DataError(ValueError):
    """Validation failure attributed to a file name and optional entry index."""

    def __init__(self, filename: str, message: str, index: int | None = None) -> None:
        self.filename = filename
        self.index = index
        self.reason = message
        full = f"{filename}: {message}" if index is None else f"{filename}[{index}]: {message}"
        super().__init__(full)


@dataclass(frozen=True)
class EntryRef:
    """File name and entry index for attributing validation errors."""

    filename: str
    index: int

    def fail(self, message: str) -> DataError:
        """Build a `DataError` anchored at this file and entry index."""
        return DataError(self.filename, message, self.index)

    def require(self, condition: bool, message: str) -> None:
        """Raise `self.fail(message)` when `condition` is false."""
        if not condition:
            raise self.fail(message)


@dataclass(frozen=True)
class CorpusNote:
    """Validated synthetic note from `corpus.json`."""

    key: str
    title: str
    tags: tuple[str, ...]
    body: str
    updated: datetime
    expiry: datetime | None = None
    superseded_by: str | None = None
    archived: bool = False


def sha256_file(path: Path) -> str:
    """Return the lowercase hex SHA-256 digest of `path`."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(MAX_NOTE_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_corpus_note(note: CorpusNote, note_id: str, superseded_by: str | None = None) -> str:
    """Render a `CorpusNote` into its canonical Markdown representation."""
    return notes.render_note(
        notes.Note(
            id=note_id,
            title=note.title,
            tags=note.tags,
            created=note.updated,
            updated=note.updated,
            expiry=note.expiry,
            body=note.body,
            superseded_by=superseded_by,
            supersede_reason=SUPERSEDE_REASON if superseded_by else None,
        )
    )


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"repeated JSON key {key!r}")
        obj[key] = value
    return obj


def _read_capped_utf8(path: Path) -> str:
    name = path.name
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise DataError(name, f"cannot read file: {exc}") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise DataError(name, f"file exceeds {MAX_FILE_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DataError(name, f"invalid UTF-8: {exc}") from exc


def load_json_checked(path: Path) -> object:
    """Load UTF-8 JSON within `MAX_FILE_BYTES`, rejecting duplicate keys and deep nesting."""
    text = _read_capped_utf8(path)
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError) as exc:
        raise DataError(path.name, f"invalid JSON: {exc}") from exc


def require_str(obj: dict[str, object], field: str, ref: EntryRef) -> str:
    """Return `obj[field]` as a `str` or raise `DataError`."""
    val = obj.get(field)
    if not isinstance(val, str):
        raise ref.fail(f"{field!r} must be a string")
    return val


def require_entry_keys(
    raw: object, allowed: frozenset[str], required: frozenset[str], ref: EntryRef
) -> dict[str, object]:
    """Validate that `raw` is a dict containing all `required` keys and only `allowed` keys."""
    if not isinstance(raw, dict):
        raise ref.fail("entry must be an object")
    keys = set(raw.keys())
    missing = sorted(required - keys)
    if missing:
        raise ref.fail(f"missing field(s): {', '.join(missing)}")
    extra = sorted(keys - allowed)
    if extra:
        raise ref.fail(f"unknown field(s): {', '.join(extra)}")
    return raw


def parse_optional_bool(obj: dict[str, object], field: str, ref: EntryRef) -> bool:
    """Return an optional boolean field, defaulting to `False`."""
    if field not in obj:
        return False
    val = obj[field]
    if not isinstance(val, bool):
        raise ref.fail(f"{field!r} must be a boolean")
    return val


def _parse_tags(raw: object, ref: EntryRef) -> tuple[str, ...]:
    if not isinstance(raw, list) or not (1 <= len(raw) <= 8):
        raise ref.fail("'tags' must be a list of 1 to 8 strings")
    if not all(isinstance(tag, str) for tag in raw):
        raise ref.fail("'tags' entries must be strings")
    return tuple(raw)


def _parse_timestamp(raw: str, field: str, ref: EntryRef) -> datetime:
    try:
        return timeutil.parse_utc(raw)
    except AoastError as exc:
        raise ref.fail(f"invalid {field}: {exc}") from exc


def _parse_expiry(obj: dict[str, object], ref: EntryRef) -> datetime | None:
    if "expiry" not in obj:
        return None
    dt = _parse_timestamp(require_str(obj, "expiry", ref), "expiry", ref)
    if EXPIRY_BEFORE <= dt <= EXPIRY_AFTER:
        raise ref.fail("'expiry' must be before 2020-01-01 or after 2100-01-01")
    return dt


def _validate_corpus_note_shape(note: CorpusNote, ref: EntryRef) -> None:
    try:
        notes.validate_new(note.title, note.tags, note.body)
    except AoastError as exc:
        raise ref.fail(str(exc)) from exc
    sample_id = notes.new_id(note.updated, rand=b"\x00" * 10)
    superseded = sample_id if note.superseded_by else None
    rendered = render_corpus_note(note, sample_id, superseded)
    if len(rendered.encode("utf-8")) > MAX_NOTE_BYTES:
        raise ref.fail(f"rendered note exceeds {MAX_NOTE_BYTES} bytes")


def _parse_corpus_entry(raw: object, ref: EntryRef) -> CorpusNote:
    obj = require_entry_keys(raw, _CORPUS_ALLOWED, _CORPUS_REQUIRED, ref)
    key = require_str(obj, "key", ref)
    if _KEBAB_RE.fullmatch(key) is None:
        raise ref.fail(f"invalid kebab-case key {key!r}")
    updated = _parse_timestamp(require_str(obj, "updated", ref), "updated", ref)
    superseded_by = require_str(obj, "superseded_by", ref) if "superseded_by" in obj else None
    note = CorpusNote(
        key=key,
        title=require_str(obj, "title", ref),
        tags=_parse_tags(obj["tags"], ref),
        body=require_str(obj, "body", ref),
        updated=updated,
        expiry=_parse_expiry(obj, ref),
        superseded_by=superseded_by,
        archived=parse_optional_bool(obj, "archived", ref),
    )
    _validate_corpus_note_shape(note, ref)
    return note


def _check_supersession_targets(corpus: Sequence[CorpusNote], keys: set[str], name: str) -> None:
    for idx, note in enumerate(corpus):
        target = note.superseded_by
        if target is None:
            continue
        ref = EntryRef(name, idx)
        if target == note.key:
            raise ref.fail("note cannot supersede itself")
        if target not in keys:
            raise ref.fail(f"unknown superseded_by key {target!r}")


def load_json_list(
    path: Path, max_items: int, label: str, *, allow_empty: bool = True
) -> list[object]:
    """Load a JSON list within `max_items`, optionally rejecting empty lists."""
    name = path.name
    raw = load_json_checked(path)
    if not isinstance(raw, list):
        raise DataError(name, "must be a JSON list")
    if not allow_empty and not raw:
        raise DataError(name, f"{label} file must not be empty")
    if len(raw) > max_items:
        raise DataError(name, f"too many {label} entries (max {max_items})")
    return raw


def register_unique(seen: set[str], value: str, label: str, ref: EntryRef) -> None:
    """Record `value` in `seen` or raise `DataError` when already present."""
    if value in seen:
        raise ref.fail(f"duplicate {label} {value!r}")
    seen.add(value)


def _load_corpus_file(
    file_path: Path, existing_count: int, keys: set[str], titles: set[str]
) -> list[CorpusNote]:
    name = file_path.name
    raw = load_json_list(file_path, MAX_NOTES, "notes")
    if existing_count + len(raw) > MAX_NOTES:
        raise DataError(name, f"too many notes entries (max {MAX_NOTES})")
    file_notes: list[CorpusNote] = []
    for idx, entry in enumerate(raw):
        ref = EntryRef(name, idx)
        note = _parse_corpus_entry(entry, ref)
        register_unique(keys, note.key, "key", ref)
        register_unique(titles, note.title, "title", ref)
        file_notes.append(note)
    return file_notes


def load_corpus_groups(path: Path, *extra: Path) -> list[list[CorpusNote]]:
    """Load and validate corpus files in order, returning notes grouped per file."""
    keys: set[str] = set()
    titles: set[str] = set()
    total = 0
    groups: list[list[CorpusNote]] = []
    files = (path, *extra)
    for file_path in files:
        file_notes = _load_corpus_file(file_path, total, keys, titles)
        total += len(file_notes)
        groups.append(file_notes)
    for file_path, file_notes in zip(files, groups, strict=True):
        _check_supersession_targets(file_notes, keys, file_path.name)
    return groups


def load_corpus(path: Path, *extra: Path) -> list[CorpusNote]:
    """Load and validate `corpus.json` and any extra note files as one corpus."""
    return [note for group in load_corpus_groups(path, *extra) for note in group]
