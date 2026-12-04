"""Synced-path scope and publishability validation."""

from pathlib import Path

from aoast import config, notes, repo
from aoast.errors import AoastError

CONFIG_REL = ".aoast/config.toml"
MEMORY_PREFIX = "memory/"
ARCHIVE_PREFIX = "memory/archive/"
_MD_EXT = ".md"


def note_path_id(rel_path: str) -> str | None:
    """Return the canonical note id for `memory/<id>.md` or `memory/archive/<id>.md`."""
    if rel_path.startswith(ARCHIVE_PREFIX):
        name = rel_path.removeprefix(ARCHIVE_PREFIX)
    elif rel_path.startswith(MEMORY_PREFIX):
        name = rel_path.removeprefix(MEMORY_PREFIX)
    else:
        return None
    if "/" in name or not name.endswith(_MD_EXT):
        return None
    stem = name[: -len(_MD_EXT)]
    return stem if notes.is_canonical_id(stem) else None


def in_scope(rel_path: str) -> bool:
    """Return True if `rel_path` is a synced note or config path."""
    return note_path_id(rel_path) is not None or rel_path == CONFIG_REL


def validate_note_file(path: Path, note_id: str) -> bool:
    """Return True if `path` is absent (a deletion) or a valid note with `note_id`."""
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    try:
        repo.load_note_at(path, note_id)
    except AoastError:
        return False
    return True


def valid_config(root: Path) -> bool:
    """Return True if `.aoast/config.toml` is not a symlink and parses cleanly."""
    cfg_path = root / CONFIG_REL
    if cfg_path.is_symlink():
        return False
    try:
        config.load(root)
    except AoastError:
        return False
    return True


def is_publishable(root: Path, rel_path: str) -> bool:
    """Return True if `rel_path` is in scope and valid to publish."""
    if rel_path == CONFIG_REL:
        return valid_config(root)
    note_id = note_path_id(rel_path)
    if note_id is None:
        return False
    return validate_note_file(root / rel_path, note_id)
