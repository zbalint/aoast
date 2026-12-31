"""Shared helpers for usage label and report tests (spec 14)."""

from datetime import UTC, datetime
import json
from pathlib import Path
import re

from aoast import commands

NOW = datetime(2026, 12, 31, 9, 0, 0, tzinfo=UTC)
_EID_LINE_RE = re.compile(r"^Usage event: ([0-9a-f]{16})$", re.MULTILINE)


def store(clone: Path, title: str, body: str, *, tags: tuple[str, ...] = ()) -> str:
    return commands.store_note(clone, commands.NewNote(title=title, tags=tags, body=body)).note.id


def log_path(clone: Path) -> Path:
    return clone / ".aoast" / "usage" / "events.jsonl"


def extract_eid(stdout: str) -> str:
    match = _EID_LINE_RE.search(stdout)
    assert match is not None, f"missing Usage event line in:\n{stdout}"
    return match.group(1)


def search_entry(
    sec: int,
    query: str,
    ids: list[str],
    **extra: object,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "t": f"2026-12-31T09:00:{sec:02d}Z",
        "cmd": "search",
        "query": query,
        "tag": None,
        "limit": 5,
        "expired": False,
        "partial": False,
        "ids": ids,
    }
    entry.update(extra)
    return entry


def label_entry(sec: int, eid: str, **fields: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "t": f"2026-12-31T09:00:{sec:02d}Z",
        "cmd": "label",
        "eid": eid,
        "useful": [],
        "irrelevant": [],
        "missed": [],
        "no_answer": False,
    }
    entry.update(fields)
    return entry


def padded_search_line(sec: int, eid: str, ids: list[str], target_len: int) -> bytes:
    base = json.dumps(search_entry(sec, "", ids, eid=eid), separators=(",", ":")) + "\n"
    pad_len = target_len - len(base)
    assert pad_len >= 0, f"target_len {target_len} smaller than base {len(base)}"
    line = (
        json.dumps(search_entry(sec, "q" * pad_len, ids, eid=eid), separators=(",", ":")).encode(
            "ascii"
        )
        + b"\n"
    )
    assert len(line) == target_len
    return line
