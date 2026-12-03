"""Repository discovery and atomic note-file I/O."""

from collections.abc import Sequence
import os
from pathlib import Path
import stat

from aoast import notes
from aoast.errors import AoastError

PACKAGE_DIR = Path(__file__).resolve().parent

_MAX_NOTE_READ_BYTES = 65_536
_FILE_MODE = 0o644


def find_root() -> Path:
    """Locate the private aoast repository root from the installed package path."""
    root = PACKAGE_DIR.parents[2]
    if (root / ".aoast" / "manifest.json").is_file():
        return root
    raise AoastError("not inside an aoast repository: run ./aoast from the private repository")


def list_note_ids(root: Path) -> list[str]:
    """Return sorted canonical note ids found as regular `.md` files in `memory/`."""
    memory_dir = root / "memory"
    if memory_dir.is_symlink():
        raise AoastError(f"memory directory must not be a symbolic link: {memory_dir}")
    if not memory_dir.exists():
        return []
    if not memory_dir.is_dir():
        raise AoastError(f"memory path is not a directory: {memory_dir}")

    ids: list[str] = []
    for entry in memory_dir.iterdir():
        if not stat.S_ISREG(entry.lstat().st_mode):
            continue
        if entry.suffix == ".md" and notes.is_canonical_id(entry.stem):
            ids.append(entry.stem)
    return sorted(ids)


def resolve_id(ids: Sequence[str], prefix: str) -> str:
    """Resolve `prefix` to a unique full note id from `ids`."""
    normalized = notes.normalize_prefix(prefix)
    matches = [nid for nid in ids if nid.replace("-", "").startswith(normalized)]
    if not matches:
        raise AoastError(f"no note starts with {prefix}")
    if len(matches) > 1:
        raise AoastError(f"{prefix} matches several notes: {', '.join(matches)}")
    return matches[0]


def _read_regular_bytes(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise AoastError(f"cannot read {path}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AoastError(f"{path}: not a regular file")
        chunks: list[bytes] = []
        total = 0
        while total <= _MAX_NOTE_READ_BYTES:
            chunk = os.read(fd, _MAX_NOTE_READ_BYTES + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError as exc:
        raise AoastError(f"cannot read {path}: {exc}") from exc
    finally:
        os.close(fd)

    data = b"".join(chunks)
    if len(data) > _MAX_NOTE_READ_BYTES:
        raise AoastError(f"{path}: note file exceeds {_MAX_NOTE_READ_BYTES} bytes")
    return data


def load_note(root: Path, note_id: str) -> notes.Note:
    """Load and parse `memory/<note_id>.md`, refusing symlinks and oversized files."""
    path = root / "memory" / f"{note_id}.md"
    raw = _read_regular_bytes(path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AoastError(f"{path}: invalid UTF-8: {exc}") from exc
    note = notes.parse_note(text, str(path))
    if note.id != note_id:
        raise AoastError(f"{path}: front-matter id {note.id!r} does not match filename")
    return note


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Atomically write `data` to `path` via an exclusive temporary file in the same directory."""
    tmp_path = path.with_name(f".{path.name}.tmp")
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _FILE_MODE)
    except OSError as exc:
        raise AoastError(f"cannot create temporary file {tmp_path}: {exc}") from exc

    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except OSError as exc:
        try:
            tmp_path.unlink()
        except OSError as cleanup_exc:
            raise AoastError(
                f"cannot write {path}: {exc}; failed to remove temporary file {tmp_path}: {cleanup_exc}"
            ) from exc
        raise AoastError(f"cannot write {path}: {exc}") from exc


def write_note_file(root: Path, note: notes.Note) -> None:
    """Atomically write `note` to `memory/<note.id>.md`."""
    memory_dir = root / "memory"
    if memory_dir.is_symlink():
        raise AoastError(f"memory directory must not be a symbolic link: {memory_dir}")
    try:
        memory_dir.mkdir(exist_ok=True)
    except OSError as exc:
        raise AoastError(f"cannot create {memory_dir}: {exc}") from exc

    final_path = memory_dir / f"{note.id}.md"
    data = notes.render_note(note).encode("utf-8")
    write_bytes_atomic(final_path, data)
