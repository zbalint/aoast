"""Opt-in local usage logging for retrieval commands."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import errno
import json
import os
from pathlib import Path
import stat
from typing import Any

from aoast import notes, repo, timeutil
from aoast.errors import AoastError

DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_LOG_BYTES = 1_048_576
TRIM_TARGET_BYTES = 786_432
MAX_QUERY_CHARS = 1000
MAX_SHOW = 50

_MAX_STATE_BYTES = 4096
_DEFAULT_SHOW_LIMIT = 20
_LOG_EMPTY = "Log: empty"
_NO_EVENTS = "No usage events.\n"
_DIR_MODE = 0o700
_FILE_MODE = 0o644
_GITIGNORE_BYTES = b"*\n"

_EVENT_KEYS: dict[str, tuple[str, ...]] = {
    "search": ("t", "cmd", "query", "query_truncated", "tag", "limit", "expired", "partial", "ids"),
    "recent": ("t", "cmd", "tag", "limit", "ids"),
    "get": ("t", "cmd", "ids"),
}

_SHOW_EXTRA_ORDER: dict[str, tuple[str, ...]] = {
    "search": ("tag", "limit", "expired", "partial"),
    "recent": ("limit", "tag"),
}


@dataclass(frozen=True)
class UsageEvent:
    """One recorded retrieval command event."""

    kind: str
    ids: tuple[str, ...]
    query: str | None = None
    tag: str | None = None
    limit: int | None = None
    expired: bool = False
    partial: bool = False


def _usage_dir(root: Path) -> Path:
    return root / ".aoast" / "usage"


def _state_path(root: Path) -> Path:
    return _usage_dir(root) / "state.json"


def _log_path(root: Path) -> Path:
    return _usage_dir(root) / "events.jsonl"


def _gitignore_path(root: Path) -> Path:
    return _usage_dir(root) / ".gitignore"


def _format_display_utc(dt: datetime) -> str:
    utc = dt.astimezone(UTC)
    return f"{utc:%Y-%m-%d %H:%M} UTC"


def _check_dir(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        raise AoastError(f"usage path must not be a symbolic link: {path}")
    if not stat.S_ISDIR(st.st_mode):
        raise AoastError(f"usage path is not a regular file: {path}")
    return True


def _check_regular_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        raise AoastError(f"usage path must not be a symbolic link: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise AoastError(f"usage path is not a regular file: {path}")
    return True


def _check_usage_paths(root: Path) -> bool:
    if not _check_dir(_usage_dir(root)):
        return False
    _check_regular_file(_state_path(root))
    _check_regular_file(_log_path(root))
    return True


def _write_atomic(path: Path, data: bytes) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp")
    if _check_regular_file(tmp_path):
        tmp_path.unlink()
    repo.write_bytes_atomic(path, data)


def _open_regular_ro(path: Path) -> int | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise AoastError(f"usage path must not be a symbolic link: {path}") from exc
        raise AoastError(f"cannot read {path}: {exc}") from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise AoastError(f"usage path is not a regular file: {path}")
    return fd


def _read_state_until(root: Path) -> tuple[str, datetime | None]:
    if not _check_dir(_usage_dir(root)):
        return "absent", None
    fd = _open_regular_ro(_state_path(root))
    if fd is None:
        return "absent", None
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read(_MAX_STATE_BYTES + 1)
    if len(raw) > _MAX_STATE_BYTES:
        return "corrupt", None
    return _parse_until(raw)


def _parse_until(raw: bytes) -> tuple[str, datetime | None]:
    try:
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("until"), str):
            return "corrupt", None
        return "ok", timeutil.parse_utc(obj["until"])
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, AoastError):
        return "corrupt", None


def _parse_days(days: str) -> int:
    try:
        value = int(days)
    except ValueError as exc:
        raise AoastError("days must be between 1 and 30") from exc
    if value < 1 or value > MAX_DAYS:
        raise AoastError("days must be between 1 and 30")
    return value


def _ensure_usage_dir(root: Path) -> None:
    usage_dir = _usage_dir(root)
    if not _check_dir(usage_dir):
        usage_dir.mkdir(mode=_DIR_MODE, parents=False, exist_ok=True)
    gi_path = _gitignore_path(root)
    if not _check_regular_file(gi_path) or gi_path.read_bytes() != _GITIGNORE_BYTES:
        _write_atomic(gi_path, _GITIGNORE_BYTES)


def enable(root: Path, days: str, now: datetime) -> str:
    """Enable local usage logging for `days` (1..30) from `now`."""
    n_days = _parse_days(days)
    _check_usage_paths(root)
    _ensure_usage_dir(root)
    state_path = _state_path(root)
    until = now + timedelta(days=n_days)
    payload = json.dumps({"until": timeutil.format_utc(until)}, separators=(",", ":")).encode(
        "utf-8"
    )
    _write_atomic(state_path, payload)
    return (
        f"Usage logging is on until {_format_display_utc(until)} ({n_days} days). "
        "Log: .aoast/usage/events.jsonl\n"
    )


def disable(root: Path) -> str:
    """Disable local usage logging while keeping the existing log file."""
    if not _check_usage_paths(root):
        return "Usage logging is already off.\n"
    state_path = _state_path(root)
    if not _check_regular_file(state_path):
        return "Usage logging is already off.\n"
    state_path.unlink()
    return "Usage logging is off. The log is kept; run ./aoast usage clear to delete it.\n"


def clear(root: Path) -> str:
    """Delete the local usage log file without changing logging state."""
    if not _check_usage_paths(root):
        return "No usage log.\n"
    log_path = _log_path(root)
    if not _check_regular_file(log_path):
        return "No usage log.\n"
    log_path.unlink()
    return "Usage log cleared.\n"


def _status_state_line(root: Path, now: datetime) -> str:
    try:
        state, until = _read_state_until(root)
    except (AoastError, OSError, UnicodeError):
        return "Usage logging: off (unreadable state file; run ./aoast usage off)"
    if state == "absent":
        return "Usage logging: off"
    if state == "corrupt" or until is None:
        return "Usage logging: off (unreadable state file; run ./aoast usage off)"
    if until <= now:
        return f"Usage logging: expired at {_format_display_utc(until)} (run ./aoast usage on to resume)"
    return f"Usage logging: on until {_format_display_utc(until)}"


def _status_log_line(root: Path) -> str:
    try:
        if not _check_dir(_usage_dir(root)):
            return _LOG_EMPTY
        fd = _open_regular_ro(_log_path(root))
        if fd is None:
            return _LOG_EMPTY
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read()
    except (AoastError, OSError, UnicodeError):
        return "Log: unreadable"
    valid = sum(1 for line in raw.splitlines() if _parse_event_line(line) is not None)
    if valid == 0:
        return _LOG_EMPTY
    return f"Log: {valid} events, {len(raw)} bytes"


def status(root: Path, now: datetime) -> str:
    """Return the current usage logging state and log summary."""
    return f"{_status_state_line(root, now)}\n{_status_log_line(root)}\n"


def _build_event_line(event: UsageEvent, now: datetime) -> bytes:
    truncated = event.query is not None and len(event.query) > MAX_QUERY_CHARS
    query_val = (
        event.query[:MAX_QUERY_CHARS] if truncated and event.query is not None else event.query
    )
    values: dict[str, object] = {
        "t": timeutil.format_utc(now),
        "cmd": event.kind,
        "query": query_val,
        "tag": event.tag,
        "limit": event.limit,
        "expired": event.expired,
        "partial": event.partial,
        "ids": list(event.ids),
    }
    if truncated:
        values["query_truncated"] = True
    payload = {key: values[key] for key in _EVENT_KEYS[event.kind] if key in values}
    line = json.dumps(payload, separators=(",", ":"), ensure_ascii=True) + "\n"
    return line.encode("ascii")


def _append_line(log_path: Path, line_bytes: bytes) -> None:
    _check_regular_file(log_path)
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, _FILE_MODE)
    try:
        os.write(fd, line_bytes)
    finally:
        os.close(fd)


def _trim_log(log_path: Path) -> None:
    if log_path.stat().st_size <= MAX_LOG_BYTES:
        return
    fd = _open_regular_ro(log_path)
    if fd is None:
        return
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read()
    lines = raw.splitlines(keepends=True)
    kept: list[bytes] = []
    total = 0
    for line in reversed(lines):
        if total + len(line) > TRIM_TARGET_BYTES:
            break
        kept.append(line)
        total += len(line)
    kept.reverse()
    _write_atomic(log_path, b"".join(kept))


def record(root: Path, event: UsageEvent, now: datetime) -> str | None:
    """Append one usage event if logging is active; return a warning string on I/O or path errors."""
    try:
        _state, until = _read_state_until(root)
        if until is None or until <= now:
            return None
        log_path = _log_path(root)
        _append_line(log_path, _build_event_line(event, now))
    except (OSError, AoastError) as exc:
        return f"warning: usage log not written: {exc}"
    try:
        _trim_log(log_path)
    except (OSError, AoastError) as exc:
        return f"warning: usage log not trimmed: {exc}"
    return None


def _is_valid_ids(raw_ids: object, kind: str) -> bool:
    if not isinstance(raw_ids, list):
        return False
    if kind == "get" and len(raw_ids) != 1:
        return False
    return all(isinstance(item, str) and notes.is_canonical_id(item) for item in raw_ids)


def _decode_event_json(raw_line: bytes) -> dict[str, Any] | None:
    try:
        obj = json.loads(raw_line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _has_valid_timestamp(obj: dict[str, Any]) -> bool:
    t_val = obj.get("t")
    if not isinstance(t_val, str):
        return False
    try:
        timeutil.parse_utc(t_val)
    except AoastError:
        return False
    return True


def _parse_event_line(raw_line: bytes) -> dict[str, Any] | None:
    obj = _decode_event_json(raw_line)
    if obj is None or not _has_valid_timestamp(obj):
        return None
    cmd = obj.get("cmd")
    if cmd not in _EVENT_KEYS:
        return None
    if not _is_valid_ids(obj.get("ids"), cmd):
        return None
    if cmd == "search" and not isinstance(obj.get("query"), str):
        return None
    return obj


def _fmt_tag(val: Any) -> str | None:
    return f"tag={json.dumps(val)}" if isinstance(val, str) else None


def _fmt_limit(val: Any) -> str | None:
    if isinstance(val, bool):
        return None
    return f"limit={val}" if isinstance(val, int) else None


def _fmt_flag(name: str, val: Any) -> str | None:
    return name if val else None


_EXTRA_FORMATTERS: dict[str, Callable[[Any], str | None]] = {
    "tag": _fmt_tag,
    "limit": _fmt_limit,
    "expired": lambda v: _fmt_flag("expired", v),
    "partial": lambda v: _fmt_flag("partial", v),
}


def _format_extras(obj: dict[str, Any], cmd: str) -> list[str]:
    parts = (_EXTRA_FORMATTERS[key](obj.get(key)) for key in _SHOW_EXTRA_ORDER[cmd])
    return [part for part in parts if part is not None]


def _format_search_or_recent(obj: dict[str, Any]) -> str:
    cmd = obj["cmd"]
    ids_str = " ".join(nid[:13] for nid in obj["ids"])
    head = (
        f"{obj['t']}  search  {json.dumps(obj['query'])}"
        if cmd == "search"
        else f"{obj['t']}  recent"
    )
    extras = _format_extras(obj, cmd)
    if extras:
        head = f"{head}  {' '.join(extras)}"
    return f"{head}  -> {ids_str}"


def _format_event_line(obj: dict[str, Any]) -> str:
    if obj["cmd"] == "get":
        return f"{obj['t']}  get  {obj['ids'][0][:13]}"
    return _format_search_or_recent(obj)


def _read_log_tail(log_path: Path) -> bytes:
    fd = _open_regular_ro(log_path)
    if fd is None:
        return b""
    with os.fdopen(fd, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size > MAX_LOG_BYTES:
            handle.seek(size - MAX_LOG_BYTES)
            raw = handle.read(MAX_LOG_BYTES)
            nl = raw.find(b"\n")
            return raw[nl + 1 :] if nl != -1 else b""
        return handle.read()


def _validate_show_limit(limit: int) -> None:
    if isinstance(limit, bool) or not 1 <= limit <= MAX_SHOW:
        raise AoastError("limit must be between 1 and 50")


def _collect_events(lines: list[bytes]) -> tuple[list[dict[str, Any]], int]:
    events: list[dict[str, Any]] = []
    skipped = 0
    for line in lines:
        parsed = _parse_event_line(line)
        if parsed is None:
            skipped += 1
        else:
            events.append(parsed)
    return events, skipped


def _format_show_output(events: list[dict[str, Any]], skipped: int) -> str:
    out_lines = [_format_event_line(ev) for ev in events]
    if skipped > 0:
        out_lines.append(f"skipped {skipped} unreadable lines")
    return "\n".join(out_lines) + "\n"


def show(root: Path, limit: int = _DEFAULT_SHOW_LIMIT) -> str:
    """Format up to `limit` newest valid usage events, oldest first."""
    _validate_show_limit(limit)
    if not _check_usage_paths(root):
        return _NO_EVENTS
    log_path = _log_path(root)
    if not _check_regular_file(log_path):
        return _NO_EVENTS
    raw = _read_log_tail(log_path)
    lines = raw.splitlines()[-limit:]
    if not lines:
        return _NO_EVENTS
    events, skipped = _collect_events(lines)
    return _format_show_output(events, skipped)
