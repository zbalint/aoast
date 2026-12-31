"""Disposable scratch repository creation, git isolation, and note loading."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from retrieval_bench import data

from aoast import index, notes, repo
from aoast.errors import AoastError
from aoast.scaffold import init_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = str(REPO_ROOT / "src")
SCRATCH_PARENT = REPO_ROOT / ".tmp" / "retrieval-bench"


class ScratchError(RuntimeError):
    """Error raised during scratch setup or snapshot loading."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(message)


@dataclass(frozen=True)
class SnapshotStore:
    """Scratch store built from a disposable private snapshot."""

    clone: Path
    all_source_ids: list[str]
    copied_ids: frozenset[str]
    note_count: int
    skipped_notes: int


@contextmanager
def isolated_git_env() -> Iterator[None]:
    """Clear inherited `GIT_*` variables and restrict git config/protocol for this process."""
    saved = {key: val for key, val in os.environ.items() if key.startswith("GIT_")}
    for key in saved:
        del os.environ[key]
    os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["GIT_ALLOW_PROTOCOL"] = "file"
    try:
        yield
    finally:
        for key in list(os.environ):
            if key.startswith("GIT_"):
                del os.environ[key]
        os.environ.update(saved)


def _git_quiet(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True)


def make_repo(path: Path, origin: str | None = "git@github.com:u/demo.git") -> Path:
    """Initialize a git repository at `path` with an optional `origin` remote."""
    path.mkdir(parents=True, exist_ok=True)
    _git_quiet(path, "init", "-q")
    if origin is not None:
        _git_quiet(path, "remote", "add", "origin", origin)
    return path


def init_clone(path: Path, *, via_subprocess: bool = False) -> Path:
    """Create a bare local origin sibling and initialize an aoast clone at `path`."""
    origin = path.parent / f"{path.name}.origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-q", "-b", "main", str(origin)],
        capture_output=True,
        check=True,
    )
    clone = make_repo(path, origin=str(origin))
    if via_subprocess:
        env = {**os.environ, "PYTHONPATH": _SRC_DIR}
        subprocess.run(
            [sys.executable, "-m", "aoast", "init", str(clone)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
    else:
        init_repo(clone)
    _git_quiet(clone, "branch", "-M", "main")
    _git_quiet(clone, "add", "-A")
    _git_quiet(
        clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "Add aoast"
    )
    _git_quiet(clone, "push", "-q", "origin", "HEAD")
    return clone


def create_scratch_dir(source: Path | None = None) -> Path:
    """Create a fresh scratch directory under `<repo>/.tmp/retrieval-bench/`."""
    tmp_root = REPO_ROOT / ".tmp"
    if tmp_root.is_symlink() or SCRATCH_PARENT.is_symlink():
        raise ScratchError("scratch", "scratch parent must not be a symlink")
    if source is not None:
        resolved_source = source.resolve()
        resolved_parent = SCRATCH_PARENT.resolve()
        if resolved_source.is_relative_to(resolved_parent) or resolved_parent.is_relative_to(
            resolved_source
        ):
            raise ScratchError("scratch", "snapshot source overlaps scratch directory")
    SCRATCH_PARENT.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=SCRATCH_PARENT))


def _stable_id(note: data.CorpusNote) -> str:
    entropy = hashlib.sha256(note.key.encode("utf-8")).digest()[:10]
    return notes.new_id(note.updated, rand=entropy)


def build_public_store(
    scratch_dir: Path, corpus: Sequence[data.CorpusNote]
) -> tuple[Path, dict[str, str]]:
    """Populate a fresh clone with synthetic corpus notes and verify clean index refresh."""
    clone = init_clone(scratch_dir / "clone")
    key_to_id = {note.key: _stable_id(note) for note in corpus}
    id_to_key = {nid: key for key, nid in key_to_id.items()}
    for note in corpus:
        note_id = key_to_id[note.key]
        superseded_by = key_to_id[note.superseded_by] if note.superseded_by else None
        rendered = data.render_corpus_note(note, note_id, superseded_by)
        repo.write_note_bytes(clone, note_id, rendered.encode("utf-8"), archived=note.archived)
    warnings = index.refresh(clone)
    if warnings:
        raise ScratchError("scratch", f"index refresh reported {len(warnings)} warning(s)")
    return clone, id_to_key


def _validate_snapshot_source(source: Path) -> None:
    if not source.exists() or not source.is_dir():
        raise ScratchError("snapshot", "snapshot directory does not exist")
    memory_dir = source / "memory"
    if memory_dir.is_symlink() or not memory_dir.is_dir():
        raise ScratchError("snapshot", "snapshot has no valid memory/ directory")


def _copy_snapshot_note(source: Path, clone: Path, note_id: str) -> bool:
    located = repo.locate_note(source, note_id)
    if located is None:
        return False
    note_path, is_archived = located
    try:
        note = repo.load_note_at(note_path, note_id)
    except (AoastError, OSError):
        return False
    repo.write_note_bytes(
        clone, note.id, notes.render_note(note).encode("utf-8"), archived=is_archived
    )
    return True


def build_snapshot_store(scratch_dir: Path, source: Path) -> SnapshotStore:
    """Copy notes read-only from `source` into a fresh scratch clone."""
    _validate_snapshot_source(source)
    try:
        all_ids = repo.list_note_ids(source, include_archived=True)
    except AoastError as exc:
        raise ScratchError("snapshot", "failed to list snapshot notes") from exc

    clone = init_clone(scratch_dir / "clone")
    copied: set[str] = set()
    skipped = 0
    for note_id in all_ids:
        if _copy_snapshot_note(source, clone, note_id):
            copied.add(note_id)
        else:
            skipped += 1

    index.refresh(clone)
    return SnapshotStore(
        clone=clone,
        all_source_ids=all_ids,
        copied_ids=frozenset(copied),
        note_count=len(copied),
        skipped_notes=skipped,
    )
