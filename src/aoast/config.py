"""Configuration file (`.aoast/config.toml`) loading and atomic updates."""

import json
from pathlib import Path
import tomllib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aoast import repo
from aoast.errors import AoastError

_HEADER = "# aoast settings, owned by you."
_VALID_KEYS = ("timezone",)


def _config_path(root: Path) -> Path:
    return root / ".aoast" / "config.toml"


def _read_toml(path: Path) -> dict[str, object] | None:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AoastError(f"cannot read {path}: {exc}") from exc
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise AoastError(f"invalid config file {path}: {exc}") from exc


def _require_strings(data: dict[str, object], path: Path) -> dict[str, str]:
    settings: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(value, str):
            raise AoastError(f"invalid config file {path}: {key!r} must be a string")
        settings[key] = value
    return settings


def load(root: Path) -> dict[str, str]:
    """Load `.aoast/config.toml` as a string-valued dict (`{}` if missing)."""
    path = _config_path(root)
    data = _read_toml(path)
    if data is None:
        return {}
    return _require_strings(data, path)


def _validate_timezone(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise AoastError(
            f"invalid timezone {value!r}: must be an IANA zone name, for example Europe/Budapest"
        ) from exc


def _render_config(settings: dict[str, str]) -> bytes:
    lines = [_HEADER]
    for key in sorted(settings):
        lines.append(f"{json.dumps(key)} = {json.dumps(settings[key])}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def set_value(root: Path, key: str, value: str) -> None:
    """Validate and atomically update a setting in `.aoast/config.toml`."""
    if key not in _VALID_KEYS:
        raise AoastError(f"unknown config key {key!r}; valid keys: {', '.join(_VALID_KEYS)}")
    _validate_timezone(value)
    settings = load(root)
    settings[key] = value
    repo.write_bytes_atomic(_config_path(root), _render_config(settings))


def timezone(root: Path) -> ZoneInfo | None:
    """Return the configured `ZoneInfo`, or `None` if unset."""
    settings = load(root)
    raw = settings.get("timezone")
    if raw is None:
        return None
    try:
        return ZoneInfo(raw)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise AoastError(f"invalid timezone in {_config_path(root)}: {raw!r}") from exc
