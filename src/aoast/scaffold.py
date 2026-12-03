"""Repository scaffolding, manifest generation, and rollback for `aoast init`."""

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


def _write(path: Path, data: bytes, mode: int) -> None:
    """Write bytes to `path`, creating missing parent directories and setting `mode`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def _validate_origin(target: Path) -> str:
    """Verify `target` is a git repository root with a safe `origin` URL."""
    if not target.is_dir():
        raise AoastError(f"not a directory: {target}")

    try:
        toplevel = run_git(target, "rev-parse", "--show-toplevel")
    except AoastError as exc:
        raise AoastError(f"not the root of a git repository: {target} ({exc})") from exc

    if Path(toplevel).resolve() != target.resolve():
        raise AoastError(f"not the root of a git repository: {target}")

    try:
        origin_url = run_git(target, "remote", "get-url", "origin")
    except AoastError as exc:
        raise AoastError(
            "repository has no usable 'origin' remote; clone the private repository instead of "
            f"using git init ({exc})"
        ) from exc

    if "://" in origin_url:
        scheme, rest = origin_url.split("://", 1)
        authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if scheme.lower() in ("http", "https") and "@" in authority:
            raise AoastError("origin remote URL must not contain credentials")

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


def _record_and_write(
    target_root: Path,
    dest: Path,
    data: bytes,
    mode: int,
    recorded: list[tuple[Path, bool]],
) -> None:
    """Record missing ancestor directories and `dest`, then invoke `_write`."""
    missing_dirs: list[Path] = []
    cur = dest.parent
    while cur != target_root and not cur.exists():
        missing_dirs.append(cur)
        cur = cur.parent
    for directory in reversed(missing_dirs):
        recorded.append((directory, True))
    recorded.append((dest, False))
    _write(dest, data, mode)


def _rollback(recorded: list[tuple[Path, bool]], cause: OSError) -> AoastError:
    """Remove recorded files and directories in reverse order and return an AoastError."""
    failed: list[str] = []
    for path, is_dir in reversed(recorded):
        if not os.path.lexists(path):
            continue
        try:
            if is_dir:
                path.rmdir()
            else:
                path.unlink()
        except OSError:
            failed.append(str(path))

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


def _write_all(
    target: Path,
    origin_url: str,
    repo_name: str,
    recorded: list[tuple[Path, bool]],
) -> InitResult:
    """Read templates/package files, write layout, and emit manifest."""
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
    gitignore_bytes = (template_dir / "gitignore").read_bytes()
    config_bytes = (template_dir / "config.toml").read_bytes()
    launcher_bytes = (template_dir / "launcher").read_bytes()
    pkg_files = _collect_package_files(PACKAGE_DIR)

    manifest_files: dict[str, str] = {}
    created: list[str] = []

    static_entries = [
        ("README.md", readme_text.encode("utf-8"), _FILE_MODE, False),
        (".gitignore", gitignore_bytes, _FILE_MODE, False),
        ("aoast", launcher_bytes, _LAUNCHER_MODE, True),
        (".aoast/config.toml", config_bytes, _FILE_MODE, False),
    ]
    for rel_posix, data, mode, in_manifest in static_entries:
        _record_and_write(target, target / rel_posix, data, mode, recorded)
        created.append(rel_posix)
        if in_manifest:
            manifest_files[rel_posix] = hashlib.sha256(data).hexdigest()

    for rel, data in pkg_files:
        rel_posix = (Path(".aoast/tool/aoast") / rel).as_posix()
        _record_and_write(target, target / rel_posix, data, _FILE_MODE, recorded)
        created.append(rel_posix)
        manifest_files[rel_posix] = hashlib.sha256(data).hexdigest()

    manifest_payload = {"files": manifest_files, "version": __version__}
    manifest_bytes = (json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _record_and_write(target, target / ".aoast/manifest.json", manifest_bytes, _FILE_MODE, recorded)
    created.append(".aoast/manifest.json")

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
