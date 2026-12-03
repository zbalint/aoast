"""Clock and timestamp utilities for aoast."""

from datetime import UTC, datetime
import re
from zoneinfo import ZoneInfo

from aoast.errors import AoastError

TIMEZONE_NOT_SET = (
    "time zone is not set: run ./aoast config set timezone <IANA name>, for example Europe/Budapest"
)

_STORED_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_AWARE_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
_NAIVE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")

_EXPIRY_FORMATS_MSG = (
    "invalid expiry {text!r}: expected YYYY-MM-DD, YYYY-MM-DDTHH:MM:SS, "
    "or YYYY-MM-DDTHH:MM:SSZ (or +HH:MM)"
)


def utcnow() -> datetime:
    """Return the current UTC time truncated to whole milliseconds."""
    now = datetime.now(UTC)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def truncate_seconds(dt: datetime) -> datetime:
    """Return `dt` with microseconds zeroed."""
    return dt.replace(microsecond=0)


def format_utc(dt: datetime) -> str:
    """Format a timezone-aware datetime as `YYYY-MM-DDTHH:MM:SSZ` in UTC."""
    utc = dt.astimezone(UTC)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
    )


def parse_utc(text: str) -> datetime:
    """Parse a strict `YYYY-MM-DDTHH:MM:SSZ` UTC timestamp."""
    if not _STORED_RE.fullmatch(text):
        raise AoastError(f"invalid UTC timestamp {text!r}: expected YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.fromisoformat(text).astimezone(UTC)
    except ValueError as exc:
        raise AoastError(f"invalid UTC timestamp {text!r}: {exc}") from exc


def _require_tz(tz: ZoneInfo | None) -> ZoneInfo:
    if tz is None:
        raise AoastError(TIMEZONE_NOT_SET)
    return tz


def _parse_date(text: str, tz: ZoneInfo) -> datetime:
    year, month, day = (int(part) for part in text.split("-"))
    local_end = datetime(year, month, day, 23, 59, 59, tzinfo=tz)
    return local_end.astimezone(UTC)


def _parse_naive(text: str, tz: ZoneInfo) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=tz).astimezone(UTC)


def _parse_aware(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def parse_expiry(text: str, tz: ZoneInfo | None) -> datetime:
    """Parse an expiry string (`DATE`, `NAIVE`, or `AWARE`) into a UTC datetime."""
    try:
        if _DATE_RE.fullmatch(text):
            return _parse_date(text, _require_tz(tz))
        if _NAIVE_RE.fullmatch(text):
            return _parse_naive(text, _require_tz(tz))
        if _AWARE_RE.fullmatch(text):
            return _parse_aware(text)
    except (ValueError, OverflowError) as exc:
        raise AoastError(f"invalid expiry {text!r}: {exc}") from exc
    raise AoastError(_EXPIRY_FORMATS_MSG.format(text=text))
