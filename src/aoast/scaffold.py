"""Repository scaffolding, manifest generation, and rollback for `aoast init`."""

from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path

from aoast import __version__
from aoast.errors import AoastError
from aoast.gitsync import run_git

PACKAGE_DIR = Path(__file__).resolve().parent

_PROTECTED_PATHS = ("README.md", ".gitignore", "aoast", ".aoast")
_FILE_MODE = 0o644
_LAUNCHER_MODE = 0o755


@dataclass(frozen=True)
class InitResult:
    """Result returned by `init_repo`."""

    created: tuple[str, ...]
    first_message: str


@dataclass(frozen=True)
class _WriteEntry:
    """One planned file write in the initialized repository."""

    rel_posix: str
    data: bytes
    mode: int
    in_manifest: bool


def _check_contained(root: Path, dests: Iterable[Path]) -> None:
    """Refuse any destination that resolves outside `root`."""
    resolved_root = root.resolve()
    for dest in dests:
        if not dest.resolve().is_relative_to(resolved_root):
            raise AoastError(f"refusing to write outside the repository: {dest}")


def _write(path: Path, data: bytes, mode: int) -> None:
    """Write bytes to `path`, creating missing parent directories and setting `mode`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def _require_repo_root(target: Path) -> None:
    """Verify `target` is an existing directory at the root of a git repository."""
    if not target.is_dir():
        raise AoastError(f"not a directory: {target}")

    try:
        toplevel = run_git(target, "rev-parse", "--show-toplevel")
    except AoastError as exc:
        raise AoastError(f"not the root of a git repository: {target} ({exc})") from exc

    if Path(toplevel).resolve() != target.resolve():
        raise AoastError(f"not the root of a git repository: {target}")


def _origin_url(target: Path) -> str:
    """Read the `origin` remote URL or raise `AoastError`."""
    try:
        return run_git(target, "remote", "get-url", "origin")
    except AoastError as exc:
        raise AoastError(
            "repository has no usable 'origin' remote; clone the private repository instead of "
            f"using git init ({exc})"
        ) from exc


def _reject_credentials(origin_url: str) -> None:
    """Refuse `http` or `https` URLs that embed credentials in the authority."""
    if "://" not in origin_url:
        return
    scheme, rest = origin_url.split("://", 1)
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if scheme.lower() in ("http", "https") and "@" in authority:
        raise AoastError("origin remote URL must not contain credentials")


def _validate_origin(target: Path) -> str:
    """Verify `target` is a git repository root with a safe `origin` URL."""
    _require_repo_root(target)
    origin_url = _origin_url(target)
    _reject_credentials(origin_url)
    return origin_url


def _derive_repo_name(origin_url: str) -> str:
    """Extract repository name from `origin_url` or raise AoastError if empty."""
    trimmed = origin_url.rstrip("/")
    sep = max(trimmed.rfind("/"), trimmed.rfind(":"))
    name = (trimmed[sep + 1 :] if sep != -1 else trimmed).removesuffix(".git")
    if not name:
        raise AoastError("could not derive repository name from origin remote URL")
    return name


def _check_collisions(target: Path) -> None:
    """Refuse when any of the four aoast-managed root paths already exists."""
    collisions = [name for name in _PROTECTED_PATHS if os.path.lexists(target / name)]
    if collisions:
        joined = ", ".join(collisions)
        raise AoastError(
            "init needs a repository without README.md, .gitignore, aoast, or .aoast; "
            f"already present: {joined}"
        )


def _missing_dirs(root: Path, dest: Path) -> list[Path]:
    """Return missing ancestor directories between `root` and `dest.parent`, outermost first."""
    missing: list[Path] = []
    cur = dest.parent
    while cur != root and not cur.exists():
        missing.append(cur)
        cur = cur.parent
    return list(reversed(missing))


def _record_and_write(
    target_root: Path,
    entry: _WriteEntry,
    recorded: list[tuple[Path, bool]],
) -> None:
    """Record missing ancestor directories and `dest`, then invoke `_write`."""
    dest = target_root / entry.rel_posix
    for directory in _missing_dirs(target_root, dest):
        recorded.append((directory, True))
    recorded.append((dest, False))
    _write(dest, entry.data, entry.mode)


def _remove_entry(path: Path, is_dir: bool) -> bool:
    """Remove a recorded file or directory; return True if removal failed."""
    if not os.path.lexists(path):
        return False
    try:
        if is_dir:
            path.rmdir()
        else:
            path.unlink()
    except OSError:
        return True
    return False


def _rollback(recorded: list[tuple[Path, bool]], cause: OSError) -> AoastError:
    """Remove recorded files and directories in reverse order and return an AoastError."""
    failed = [str(path) for path, is_dir in reversed(recorded) if _remove_entry(path, is_dir)]
    message = f"init failed and was rolled back: {cause}"
    if failed:
        message = f"{message}; could not remove: {', '.join(failed)}"
    return AoastError(message)


def _collect_package_files(package_dir: Path) -> list[tuple[Path, bytes]]:
    """Read all non-bytecode files under `package_dir`."""
    files: list[tuple[Path, bytes]] = []
    for src_path in sorted(package_dir.rglob("*")):
        if not src_path.is_file():
            continue
        rel = src_path.relative_to(package_dir)
        if "__pycache__" in rel.parts or src_path.suffix == ".pyc":
            continue
        files.append((rel, src_path.read_bytes()))
    return files


def _render_templates(origin_url: str, repo_name: str) -> tuple[str, list[_WriteEntry]]:
    """Read template files, substitute placeholders, and return `(first_message, entries)`."""
    template_dir = PACKAGE_DIR / "template"
    first_message = (
        (template_dir / "first-message.txt")
        .read_text(encoding="utf-8")
        .replace("@@CLONE_URL@@", origin_url)
    )
    readme_text = (
        (template_dir / "README.md")
        .read_text(encoding="utf-8")
        .replace("@@REPO_NAME@@", repo_name)
        .replace("@@CLONE_URL@@", origin_url)
        .replace("@@FIRST_MESSAGE@@", first_message.removesuffix("\n"))
    )
    entries = [
        _WriteEntry("README.md", readme_text.encode("utf-8"), _FILE_MODE, False),
        _WriteEntry(".gitignore", (template_dir / "gitignore").read_bytes(), _FILE_MODE, False),
        _WriteEntry("aoast", (template_dir / "launcher").read_bytes(), _LAUNCHER_MODE, True),
        _WriteEntry(
            ".aoast/config.toml", (template_dir / "config.toml").read_bytes(), _FILE_MODE, False
        ),
    ]
    return first_message, entries


def _plan_entries(origin_url: str, repo_name: str) -> tuple[str, list[_WriteEntry]]:
    """Plan all template and package-copy writes before touching the target."""
    first_message, entries = _render_templates(origin_url, repo_name)
    for rel, data in _collect_package_files(PACKAGE_DIR):
        rel_posix = (Path(".aoast/tool/aoast") / rel).as_posix()
        entries.append(_WriteEntry(rel_posix, data, _FILE_MODE, True))
    return first_message, entries


def _write_entries(
    target: Path,
    entries: list[_WriteEntry],
    recorded: list[tuple[Path, bool]],
) -> tuple[list[str], dict[str, str]]:
    """Write planned entries and collect created paths and manifest digests."""
    created: list[str] = []
    manifest_files: dict[str, str] = {}
    for entry in entries:
        _record_and_write(target, entry, recorded)
        created.append(entry.rel_posix)
        if entry.in_manifest:
            manifest_files[entry.rel_posix] = hashlib.sha256(entry.data).hexdigest()
    return created, manifest_files


def _manifest_bytes(manifest_files: dict[str, str]) -> bytes:
    """Serialize `.aoast/manifest.json` deterministically."""
    payload = {"files": manifest_files, "version": __version__}
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_all(
    target: Path,
    origin_url: str,
    repo_name: str,
    recorded: list[tuple[Path, bool]],
) -> InitResult:
    """Read templates/package files, write layout, and emit manifest."""
    first_message, entries = _plan_entries(origin_url, repo_name)
    planned_dests = [target / entry.rel_posix for entry in entries] + [
        target / ".aoast/manifest.json"
    ]
    _check_contained(target, planned_dests)
    created, manifest_files = _write_entries(target, entries, recorded)
    manifest_entry = _WriteEntry(
        ".aoast/manifest.json", _manifest_bytes(manifest_files), _FILE_MODE, False
    )
    _record_and_write(target, manifest_entry, recorded)
    created.append(manifest_entry.rel_posix)
    return InitResult(created=tuple(sorted(created)), first_message=first_message)


def init_repo(target: Path) -> InitResult:
    """Initialize an empty private git repository clone with `aoast`."""
    origin_url = _validate_origin(target)
    repo_name = _derive_repo_name(origin_url)
    _check_collisions(target)

    recorded: list[tuple[Path, bool]] = []
    try:
        return _write_all(target, origin_url, repo_name, recorded)
    except OSError as exc:
        raise _rollback(recorded, exc) from exc
