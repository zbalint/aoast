"""Bridge sync mode for hosts without git."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from aoast import repo, scope
from aoast.errors import AoastError

_HEX40_RE = re.compile(r"[0-9a-f]{40}")
_STATE_REL = ".aoast/sync-state.json"
_REGULAR_MODE = "100644"
_MEMORY_DIR = "memory"
_ARCHIVE_DIR = "archive"
_TREE_CAP_BYTES = 8 * 1024 * 1024
_STATE_CAP_BYTES = 1024 * 1024
_MAX_TREE_ENTRIES = 100_000
_MAX_BLOB_BYTES = 65_536
_STATE_VERSION = 1
_STATE_KEYS = frozenset({"version", "commit", "entries", "conflicts", "skipped", "pending"})
_PENDING_KEYS = frozenset({"base", "changes"})
_TREE_KEYS = frozenset({"commit", "entries"})
_ENTRY_KEYS = frozenset({"path", "mode", "sha", "size"})


@dataclass(frozen=True)
class PendingPlan:
    """In-flight push plan awaiting `done`."""

    base: str
    changes: dict[str, str | None]


@dataclass
class SyncState:
    """Validated contents of `.aoast/sync-state.json`."""

    version: int
    commit: str | None
    entries: dict[str, str]
    conflicts: dict[str, str | None]
    skipped: list[str]
    pending: PendingPlan | None


@dataclass(frozen=True)
class _TreeData:
    commit: str
    remote_shas: dict[str, str]
    remote_skipped: dict[str, str]


@dataclass(frozen=True)
class _ApplyPlan:
    writes: dict[str, str]
    deletes: set[str]
    new_pin: dict[str, str]
    conflicts: dict[str, str | None]


def is_bridge(root: Path) -> bool:
    """Return True when `root` has no `.git` entry and therefore uses bridge sync."""
    return not (root / ".git").exists()


def blob_sha(data: bytes) -> str:
    """Compute the git blob SHA-1 object id for `data`."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _is_hex40(value: object) -> bool:
    return isinstance(value, str) and _HEX40_RE.fullmatch(value) is not None


def _is_non_bool_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unit_key(rel_path: str) -> str:
    note_id = scope.note_path_id(rel_path)
    return note_id if note_id is not None else rel_path


def _open_regular_capped(path: Path, cap: int, label: str) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise AoastError(f"{label}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AoastError(f"{label}: not a regular file")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(cap + 1)
    except OSError as exc:
        raise AoastError(f"{label}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > cap:
        raise AoastError(f"{label}: exceeds {cap} bytes")
    return data


def _load_json_file(path: Path, cap: int, label: str) -> object:
    raw = _open_regular_capped(path, cap, label)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AoastError(f"{label}: {exc}") from exc


def _state_error(reason: str) -> AoastError:
    return AoastError(
        f"invalid sync state {_STATE_REL}: {reason}; delete it and run the pull steps again"
    )


def _validate_sha_map(raw: object, label: str, *, allow_none: bool) -> dict[str, str | None]:
    if not isinstance(raw, dict):
        raise _state_error(f"{label} must be an object")
    result: dict[str, str | None] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not scope.in_scope(key):
            raise _state_error(f"out-of-scope path in {label}: {key!r}")
        if val is None and allow_none:
            result[key] = None
        elif _is_hex40(val):
            result[key] = str(val)
        else:
            raise _state_error(f"invalid sha in {label} for {key}")
    return result


def _validate_pending(raw: object) -> PendingPlan | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw.keys()) != _PENDING_KEYS:
        raise _state_error("pending must be null or {base, changes}")
    base = raw["base"]
    if not _is_hex40(base):
        raise _state_error("invalid pending.base")
    changes = _validate_sha_map(raw["changes"], "pending.changes", allow_none=True)
    return PendingPlan(base=str(base), changes=changes)


def _validate_skipped(raw: object) -> list[str]:
    if not isinstance(raw, list) or not all(isinstance(p, str) and scope.in_scope(p) for p in raw):
        raise _state_error("invalid skipped list")
    return list(raw)


def read_state(root: Path) -> SyncState:
    """Read and strictly validate `.aoast/sync-state.json` (empty state when missing)."""
    state_path = root / _STATE_REL
    if not state_path.exists() and not state_path.is_symlink():
        return SyncState(
            version=_STATE_VERSION, commit=None, entries={}, conflicts={}, skipped=[], pending=None
        )
    try:
        obj = _load_json_file(state_path, _STATE_CAP_BYTES, _STATE_REL)
    except AoastError as exc:
        raise _state_error(str(exc).removeprefix(f"{_STATE_REL}: ")) from exc
    if not isinstance(obj, dict) or set(obj.keys()) != _STATE_KEYS:
        raise _state_error("unexpected top-level structure")
    if obj["version"] != _STATE_VERSION or not _is_non_bool_int(obj["version"]):
        raise _state_error("unsupported version")
    commit = obj["commit"]
    if commit is not None and not _is_hex40(commit):
        raise _state_error("invalid commit")
    entries_raw = _validate_sha_map(obj["entries"], "entries", allow_none=False)
    return SyncState(
        version=_STATE_VERSION,
        commit=str(commit) if commit is not None else None,
        entries={k: str(v) for k, v in entries_raw.items()},
        conflicts=_validate_sha_map(obj["conflicts"], "conflicts", allow_none=True),
        skipped=_validate_skipped(obj["skipped"]),
        pending=_validate_pending(obj["pending"]),
    )


def _write_state(root: Path, state: SyncState) -> None:
    pending_obj = (
        None
        if state.pending is None
        else {"base": state.pending.base, "changes": state.pending.changes}
    )
    payload = {
        "version": _STATE_VERSION,
        "commit": state.commit,
        "entries": state.entries,
        "conflicts": state.conflicts,
        "skipped": state.skipped,
        "pending": pending_obj,
    }
    repo.write_bytes_atomic(
        root / _STATE_REL, (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    )


def _tree_error(reason: str) -> AoastError:
    return AoastError(f"invalid tree file: {reason}")


def _validate_tree_entry(entry: object, seen: set[str]) -> tuple[str, str, str, int]:
    if not isinstance(entry, dict) or set(entry.keys()) != _ENTRY_KEYS:
        raise _tree_error("malformed entry")
    path, mode, sha, size = entry["path"], entry["mode"], entry["sha"], entry["size"]
    if not isinstance(path, str) or not isinstance(mode, str):
        raise _tree_error("path and mode must be strings")
    if path in seen:
        raise _tree_error(f"duplicate path {path}")
    seen.add(path)
    if not _is_hex40(sha):
        raise _tree_error(f"invalid sha for {path}")
    if not _is_non_bool_int(size) or size < 0:
        raise _tree_error(f"invalid size for {path}")
    return path, mode, sha, size


def _classify_tree_entries(entries: list[object]) -> tuple[dict[str, str], dict[str, str]]:
    seen: set[str] = set()
    remote_shas: dict[str, str] = {}
    remote_skipped: dict[str, str] = {}
    for raw_entry in entries:
        path, mode, sha, size = _validate_tree_entry(raw_entry, seen)
        if not scope.in_scope(path):
            continue
        if mode != _REGULAR_MODE:
            remote_skipped[path] = f"unsupported mode {mode}"
        elif size > _MAX_BLOB_BYTES:
            remote_skipped[path] = f"exceeds {_MAX_BLOB_BYTES} bytes"
        else:
            remote_shas[path] = sha
    return remote_shas, remote_skipped


def _load_tree(tree_file: Path) -> _TreeData:
    try:
        obj = _load_json_file(tree_file, _TREE_CAP_BYTES, "invalid tree file")
    except AoastError as exc:
        raise _tree_error(str(exc).removeprefix("invalid tree file: ")) from exc
    if not isinstance(obj, dict) or set(obj.keys()) != _TREE_KEYS:
        raise _tree_error("unexpected top-level structure")
    commit = obj["commit"]
    if not _is_hex40(commit):
        raise _tree_error("invalid commit")
    entries = obj["entries"]
    if not isinstance(entries, list) or len(entries) > _MAX_TREE_ENTRIES:
        raise _tree_error("entries must be a list of at most 100000 items")
    remote_shas, remote_skipped = _classify_tree_entries(entries)
    return _TreeData(commit=str(commit), remote_shas=remote_shas, remote_skipped=remote_skipped)


def _require_real_dir(path: Path, label: str) -> bool:
    if path.is_symlink():
        raise AoastError(f"{label} directory must not be a symbolic link: {path}")
    if not path.exists():
        return False
    if not path.is_dir():
        raise AoastError(f"{label} path is not a directory: {path}")
    return True


def _scan_one(path: Path, rel: str, shas: dict[str, str], skipped: list[str]) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_BLOB_BYTES:
        skipped.append(rel)
        return
    try:
        data = _open_regular_capped(path, _MAX_BLOB_BYTES, rel)
    except AoastError:
        skipped.append(rel)
        return
    shas[rel] = blob_sha(data)


def _scan_dir(directory: Path, prefix: str, shas: dict[str, str], skipped: list[str]) -> None:
    for entry in directory.iterdir():
        rel = f"{prefix}{entry.name}"
        if scope.note_path_id(rel) is not None:
            _scan_one(entry, rel, shas, skipped)


def _scan(root: Path) -> tuple[dict[str, str], list[str]]:
    shas: dict[str, str] = {}
    skipped: list[str] = []
    _scan_one(root / scope.CONFIG_REL, scope.CONFIG_REL, shas, skipped)
    mem_dir = root / _MEMORY_DIR
    if _require_real_dir(mem_dir, _MEMORY_DIR):
        _scan_dir(mem_dir, scope.MEMORY_PREFIX, shas, skipped)
        arch_dir = mem_dir / _ARCHIVE_DIR
        if _require_real_dir(arch_dir, _ARCHIVE_DIR):
            _scan_dir(arch_dir, scope.ARCHIVE_PREFIX, shas, skipped)
    return shas, sorted(skipped)


def _local_changes(
    state: SyncState, local_shas: dict[str, str], local_skipped: list[str]
) -> list[str]:
    skipped_set = set(local_skipped)
    candidates = set(local_shas) | set(state.entries) | skipped_set
    changed = [
        p
        for p in candidates
        if p not in state.conflicts
        and (p in skipped_set or local_shas.get(p) != state.entries.get(p))
    ]
    return sorted(changed)


def local_changes(root: Path) -> list[str]:
    """Return sorted in-scope paths that differ from the pinned snapshot (excluding conflicts)."""
    state = read_state(root)
    local_shas, local_skipped = _scan(root)
    return _local_changes(state, local_shas, local_skipped)


def _waiting(root: Path, state: SyncState, scan_res: tuple[dict[str, str], list[str]]) -> list[str]:
    local_shas, local_skipped = scan_res
    blocked_units = {
        _unit_key(p) for p in (*state.conflicts.keys(), *state.skipped, *local_skipped)
    }
    local_skip_set = set(local_skipped)
    return [
        p
        for p in _local_changes(state, local_shas, local_skipped)
        if p not in local_skip_set
        and _unit_key(p) not in blocked_units
        and scope.is_publishable(root, p)
    ]


def waiting(root: Path) -> list[str]:
    """Return sorted local changes eligible for `plan` (excluding invalid and blocked units)."""
    state = read_state(root)
    return _waiting(root, state, _scan(root))


def need(root: Path, tree_file: Path) -> str:
    """Return JSON listing unique remote blob shas `apply` will write."""
    state = read_state(root)
    tree = _load_tree(tree_file)
    local_shas, local_skipped = _scan(root)
    plan_obj = _plan_apply(tree, state, local_shas, local_skipped)
    return json.dumps({"commit": tree.commit, "fetch": sorted(set(plan_obj.writes.values()))})


def _pin_if_present(new_pin: dict[str, str], path: str, sha: str | None) -> None:
    if sha is not None:
        new_pin[path] = sha


def _classify_apply_path(
    path: str, triple: tuple[str | None, str | None, str | None], plan_obj: _ApplyPlan
) -> None:
    r, l_sha, b = triple
    if r == l_sha:
        _pin_if_present(plan_obj.new_pin, path, r)
        return
    if l_sha == b:
        if r is not None:
            plan_obj.writes[path] = r
            plan_obj.new_pin[path] = r
        else:
            plan_obj.deletes.add(path)
        return
    _pin_if_present(plan_obj.new_pin, path, b)
    if r != b:
        plan_obj.conflicts[path] = r


def _plan_apply(
    tree: _TreeData, state: SyncState, local_shas: dict[str, str], local_skipped: list[str]
) -> _ApplyPlan:
    excluded = set(tree.remote_skipped) | set(local_skipped)
    universe = (set(tree.remote_shas) | set(local_shas) | set(state.entries)) - excluded
    new_pin = {p: s for p, s in state.entries.items() if p in excluded}
    plan_obj = _ApplyPlan(writes={}, deletes=set(), new_pin=new_pin, conflicts={})
    diffs: dict[str, tuple[str | None, str | None, str | None]] = {}
    for path in universe:
        triple = (tree.remote_shas.get(path), local_shas.get(path), state.entries.get(path))
        diffs[path] = triple
        _classify_apply_path(path, triple, plan_obj)
    _apply_unit_rule(diffs, plan_obj)
    return plan_obj


def _apply_unit_rule(
    diffs: dict[str, tuple[str | None, str | None, str | None]], plan_obj: _ApplyPlan
) -> None:
    conflict_units = {_unit_key(p) for p in plan_obj.conflicts}
    if not conflict_units:
        return
    for path, (r, l_sha, b) in diffs.items():
        if _unit_key(path) not in conflict_units or r == l_sha:
            continue
        plan_obj.writes.pop(path, None)
        plan_obj.deletes.discard(path)
        if b is None:
            plan_obj.new_pin.pop(path, None)
        else:
            plan_obj.new_pin[path] = b
        plan_obj.conflicts[path] = r


def _read_staging_blob(staging_dir: Path, path: str, sha: str) -> bytes:
    if not _is_hex40(sha):
        raise AoastError(f"staging blob {sha} for {path}: corrupt")
    blob_path = staging_dir / sha
    try:
        raw = _open_regular_capped(blob_path, _MAX_BLOB_BYTES, "corrupt")
    except AoastError as exc:
        kind = "missing" if isinstance(exc.__cause__, FileNotFoundError) else "corrupt"
        raise AoastError(f"staging blob {sha} for {path}: {kind}") from exc
    if blob_sha(raw) != sha:
        raise AoastError(f"staging blob {sha} for {path}: corrupt")
    return raw


def _require_note_id(path: str) -> str:
    note_id = scope.note_path_id(path)
    if note_id is None:
        raise AoastError(f"out-of-scope path: {path}")
    return note_id


def _write_or_delete(root: Path, blobs: dict[str, bytes], deletes: set[str]) -> None:
    for path in sorted(blobs):
        data = blobs[path]
        if path == scope.CONFIG_REL:
            repo.write_bytes_atomic(root / scope.CONFIG_REL, data)
        else:
            repo.write_note_bytes(
                root, _require_note_id(path), data, archived=path.startswith(scope.ARCHIVE_PREFIX)
            )
    for path in sorted(deletes):
        if path == scope.CONFIG_REL:
            cfg = root / scope.CONFIG_REL
            if cfg.exists():
                os.unlink(cfg)
        else:
            repo.remove_note_file(
                root, _require_note_id(path), archived=path.startswith(scope.ARCHIVE_PREFIX)
            )


def apply(root: Path, tree_file: Path, staging_dir: Path) -> str:
    """Verify staged blobs and apply remote changes, holding conflicts by unit."""
    state = read_state(root)
    tree = _load_tree(tree_file)
    local_shas, local_skipped = _scan(root)
    plan_obj = _plan_apply(tree, state, local_shas, local_skipped)
    blobs = {
        path: _read_staging_blob(staging_dir, path, sha)
        for path, sha in sorted(plan_obj.writes.items())
    }
    _write_or_delete(root, blobs, plan_obj.deletes)
    for path in sorted(tree.remote_skipped):
        sys.stderr.write(f"skipped {path}: {tree.remote_skipped[path]}\n")
    new_state = SyncState(
        version=_STATE_VERSION,
        commit=tree.commit,
        entries=plan_obj.new_pin,
        conflicts=plan_obj.conflicts,
        skipped=sorted(tree.remote_skipped),
        pending=state.pending,
    )
    _write_state(root, new_state)
    applied_count = len(plan_obj.writes) + len(plan_obj.deletes)
    lines = [f"Applied {applied_count} remote changes, {len(plan_obj.conflicts)} conflicts."]
    lines.extend(f"conflict {path}" for path in sorted(plan_obj.conflicts))
    return "\n".join(lines) + "\n"


def plan(root: Path) -> str:
    """Build and persist the push plan JSON from `waiting(root)`."""
    state = read_state(root)
    if state.commit is None:
        raise AoastError("no remote snapshot yet: run the pull steps first")
    scan_res = _scan(root)
    local_shas = scan_res[0]
    paths = _waiting(root, state, scan_res)
    changes: list[dict[str, object]] = []
    pending_map: dict[str, str | None] = {}
    for path in paths:
        sha = local_shas.get(path)
        pending_map[path] = sha
        if sha is None:
            changes.append({"op": "delete", "path": path})
        else:
            size = (root / path).lstat().st_size
            changes.append(
                {"op": "put", "path": path, "sha": sha, "size": size, "mode": _REGULAR_MODE}
            )
    state.pending = PendingPlan(base=state.commit, changes=pending_map)
    _write_state(root, state)
    return json.dumps(
        {"base": state.commit, "message": f"Sync {len(changes)} changes", "changes": changes}
    )


def done(root: Path, commit: str) -> str:
    """Record a completed bridge push for `commit` and clear the pending plan."""
    if not _is_hex40(commit):
        raise AoastError(f"invalid commit id: {commit}")
    state = read_state(root)
    if state.pending is None:
        raise AoastError("no pending plan: run ./aoast sync plan first")
    if state.pending.base != state.commit:
        raise AoastError("stale plan: pull again and run ./aoast sync plan")
    count = len(state.pending.changes)
    for path, sha in state.pending.changes.items():
        if sha is None:
            state.entries.pop(path, None)
        else:
            state.entries[path] = sha
    state.commit = commit
    state.pending = None
    _write_state(root, state)
    return f"Synced {count} changes.\n"


def resolve(root: Path, path: str) -> str:
    """Resolve a conflicted unit in favor of the local version."""
    state = read_state(root)
    if path not in state.conflicts:
        raise AoastError(f"no conflict on {path}")
    unit = _unit_key(path)
    for conflict_path in list(state.conflicts):
        if _unit_key(conflict_path) != unit:
            continue
        remote_sha = state.conflicts.pop(conflict_path)
        if remote_sha is None:
            state.entries.pop(conflict_path, None)
        else:
            state.entries[conflict_path] = remote_sha
    _write_state(root, state)
    return (
        f"Resolved {path}: your version goes out with the next plan; "
        "the remote version stays in the remote's git history.\n"
    )
