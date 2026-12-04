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


def _dir_state(path: Path, label: str) -> tuple[Path, bool]:
    if path.is_symlink():
        raise AoastError(f"{label} directory must not be a symbolic link: {path}")
    if not path.exists():
        return path, False
    if not path.is_dir():
        raise AoastError(f"{label} path is not a directory: {path}")
    return path, True


def _memory_dir_state(root: Path) -> tuple[Path, bool]:
    return _dir_state(root / "memory", "memory")


def _archive_dir_state(root: Path) -> tuple[Path, bool]:
    return _dir_state(root / "memory" / "archive", "archive")


def _is_note_file(entry: Path) -> bool:
    return (
        stat.S_ISREG(entry.lstat().st_mode)
        and entry.suffix == ".md"
        and notes.is_canonical_id(entry.stem)
    )


def _scan_note_dir(directory: Path) -> list[str]:
    return [entry.stem for entry in directory.iterdir() if _is_note_file(entry)]


def list_note_ids(root: Path, *, include_archived: bool = False) -> list[str]:
    """Return sorted canonical note ids found as regular `.md` files in `memory/`."""
    memory_dir, exists = _memory_dir_state(root)
    if not exists:
        return []
    ids = set(_scan_note_dir(memory_dir))
    if include_archived:
        archive_dir, archive_exists = _archive_dir_state(root)
        if archive_exists:
            ids.update(_scan_note_dir(archive_dir))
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


def _ensure_regular_fd(fd: int, path: Path) -> None:
    try:
        st = os.fstat(fd)
    except OSError as exc:
        os.close(fd)
        raise AoastError(f"cannot read {path}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise AoastError(f"{path}: not a regular file")


def _open_regular(path: Path) -> int:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise AoastError(f"cannot read {path}: {exc}") from exc
    _ensure_regular_fd(fd, path)
    return fd


def _read_capped(fd: int, path: Path) -> bytes:
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(_MAX_NOTE_READ_BYTES + 1)
    except OSError as exc:
        raise AoastError(f"cannot read {path}: {exc}") from exc
    if len(data) > _MAX_NOTE_READ_BYTES:
        raise AoastError(f"{path}: note file exceeds {_MAX_NOTE_READ_BYTES} bytes")
    return data


def _is_regular_lstat(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode)


def locate_note(root: Path, note_id: str) -> tuple[Path, bool] | None:
    """Return `(path, is_archived)` for `note_id`, preferring regular `memory/` over archive."""
    memory_dir, mem_exists = _memory_dir_state(root)
    if not mem_exists:
        return None
    active_path = memory_dir / f"{note_id}.md"
    if _is_regular_lstat(active_path):
        return active_path, False
    archive_dir, arch_exists = _archive_dir_state(root)
    if not arch_exists:
        return None
    archived_path = archive_dir / f"{note_id}.md"
    if _is_regular_lstat(archived_path):
        return archived_path, True
    return None


def load_note_at(path: Path, note_id: str) -> notes.Note:
    """Load and parse a note file at `path`, refusing symlinks, oversized files, and id mismatch."""
    fd = _open_regular(path)
    raw = _read_capped(fd, path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AoastError(f"{path}: invalid UTF-8: {exc}") from exc
    note = notes.parse_note(text, str(path))
    if note.id != note_id:
        raise AoastError(f"{path}: front-matter id {note.id!r} does not match filename")
    return note


def load_note(root: Path, note_id: str) -> notes.Note:
    """Load and parse `memory/<note_id>.md` (or `memory/archive/<note_id>.md`), refusing symlinks."""
    located = locate_note(root, note_id)
    path = located[0] if located is not None else root / "memory" / f"{note_id}.md"
    return load_note_at(path, note_id)


def _remove_temp(tmp_path: Path, path: Path, exc: OSError) -> AoastError:
    try:
        tmp_path.unlink()
    except OSError as cleanup_exc:
        return AoastError(
            f"cannot write {path}: {exc}; failed to remove temporary file {tmp_path}: {cleanup_exc}"
        )
    return AoastError(f"cannot write {path}: {exc}")


def _open_exclusive(tmp_path: Path) -> int:
    try:
        return os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _FILE_MODE)
    except OSError as exc:
        raise AoastError(f"cannot create temporary file {tmp_path}: {exc}") from exc


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Atomically write `data` to `path` via an exclusive temporary file in the same directory."""
    tmp_path = path.with_name(f".{path.name}.tmp")
    fd = _open_exclusive(tmp_path)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except OSError as exc:
        raise _remove_temp(tmp_path, path, exc) from exc


def write_note_bytes(root: Path, note_id: str, data: bytes, *, archived: bool = False) -> None:
    """Atomically write `data` to `memory/<note_id>.md` or `memory/archive/<note_id>.md`."""
    memory_dir, mem_exists = _memory_dir_state(root)
    if not mem_exists:
        memory_dir.mkdir(exist_ok=True)
    target_dir = memory_dir
    if archived:
        archive_dir, arch_exists = _archive_dir_state(root)
        if not arch_exists:
            archive_dir.mkdir(exist_ok=True)
        target_dir = archive_dir
    write_bytes_atomic(target_dir / f"{note_id}.md", data)


def write_note_file(root: Path, note: notes.Note) -> None:
    """Atomically write `note` to `memory/<note.id>.md`."""
    write_note_bytes(root, note.id, notes.render_note(note).encode("utf-8"))


def remove_note_file(root: Path, note_id: str, *, archived: bool = False) -> None:
    """Remove `memory/<note_id>.md` or `memory/archive/<note_id>.md` with dir and file guards."""
    memory_dir, mem_exists = _memory_dir_state(root)
    if not mem_exists:
        raise AoastError(f"missing source note: {memory_dir / f'{note_id}.md'}")
    target_dir = memory_dir
    if archived:
        archive_dir, arch_exists = _archive_dir_state(root)
        if not arch_exists:
            raise AoastError(f"missing source note: {archive_dir / f'{note_id}.md'}")
        target_dir = archive_dir
    target = target_dir / f"{note_id}.md"
    _require_regular_source(target)
    try:
        os.unlink(target)
    except OSError as exc:
        raise AoastError(f"cannot remove {target}: {exc}") from exc


def _require_regular_source(src: Path) -> None:
    try:
        st = src.lstat()
    except FileNotFoundError as exc:
        raise AoastError(f"missing source note: {src}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise AoastError(f"source note is not a regular file: {src}")


def _require_absent_dest(dst: Path) -> None:
    try:
        dst.lstat()
    except FileNotFoundError:
        return
    raise AoastError(f"destination already exists: {dst}")


def move_note(root: Path, note_id: str, *, archive: bool) -> None:
    """Move `note_id` between `memory/` and `memory/archive/` using `os.rename`."""
    memory_dir, mem_exists = _memory_dir_state(root)
    if not mem_exists:
        raise AoastError(f"missing source note: {memory_dir / f'{note_id}.md'}")
    archive_dir, _ = _archive_dir_state(root)
    filename = f"{note_id}.md"
    src, dst = (
        (memory_dir / filename, archive_dir / filename)
        if archive
        else (archive_dir / filename, memory_dir / filename)
    )
    _require_regular_source(src)
    if archive:
        archive_dir.mkdir(exist_ok=True)
    _require_absent_dest(dst)
    try:
        os.rename(src, dst)
    except OSError as exc:
        raise AoastError(f"cannot move {src} to {dst}: {exc}") from exc
