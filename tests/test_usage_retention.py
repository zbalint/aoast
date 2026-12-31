"""Unit and contract tests for endless usage logging and retention (spec 11)."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path

import pytest

from aoast import cli, commands, usage
from aoast.errors import AoastError
from helpers import init_clone

_NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)


def _seed_note(clone: Path) -> str:
    result = commands.store_note(
        clone,
        commands.NewNote(
            title="Alpha beacon title",
            tags=("ops",),
            body="DistinctiveBodyAlphaWord details here.",
        ),
    )
    return result.note.id


def _event_line(nid: str, *, trailing_nl: bool = True) -> bytes:
    raw = json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": [nid]}).encode("ascii")
    return raw + b"\n" if trailing_nl else raw


def test_enable_without_days_writes_endless_state_and_records_later(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)

    msg = usage.enable(clone, None, _NOW)
    assert msg == (
        "Usage logging is on until turned off (./aoast usage off). Log: .aoast/usage/events.jsonl\n"
    )
    state_path = clone / ".aoast" / "usage" / "state.json"
    assert state_path.read_bytes() == b'{"until":null}'

    later = _NOW + timedelta(days=3650)
    assert usage.status(clone, later) == "Usage logging: on until turned off\nLog: empty\n"
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), later) is None
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 1

    usage.disable(clone)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), later) is None
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 1


def test_enable_switches_finite_window_to_endless(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    usage.enable(clone, "7", _NOW)
    assert usage.enable(clone, None, _NOW).startswith("Usage logging is on until turned off")
    assert (clone / ".aoast" / "usage" / "state.json").read_bytes() == b'{"until":null}'


@pytest.mark.parametrize("days", ["31", "3650"])
def test_enable_accepts_days_above_old_cap(tmp_path: Path, days: str) -> None:
    clone = init_clone(tmp_path / "repo")
    msg = usage.enable(clone, days, _NOW)
    expected_until = _NOW + timedelta(days=int(days))
    assert f"({days} days)" in msg
    state = json.loads((clone / ".aoast" / "usage" / "state.json").read_text(encoding="utf-8"))
    assert state == {"until": expected_until.strftime("%Y-%m-%dT%H:%M:%SZ")}


@pytest.mark.parametrize("huge_days", ["999999999999", "999999999"])
def test_enable_rejects_overflow_days_without_creating_dir(tmp_path: Path, huge_days: str) -> None:
    clone = init_clone(tmp_path / "repo")
    with pytest.raises(AoastError, match="^days is too large$"):
        usage.enable(clone, huge_days, _NOW)
    assert not (clone / ".aoast" / "usage").exists()


def test_cli_retrieval_with_no_state_writes_nothing(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    _seed_note(clone)
    assert cli.main(["search", "beacon"], root=clone) == 0
    assert not (clone / ".aoast" / "usage").exists()


@pytest.mark.parametrize(
    "case",
    [
        ("active", b'{"until":"2026-12-20T12:00:00Z"}', "on until 2026-12-20 12:00 UTC", 2),
        ("expired", b'{"until":"2026-12-01T12:00:00Z"}', "expired at 2026-12-01 12:00 UTC", 1),
    ],
)
def test_upgrade_preserves_spec10_state_and_log(
    tmp_path: Path,
    case: tuple[str, bytes, str, int],
) -> None:
    label, state_bytes, expected_status, expected_lines = case
    clone = init_clone(tmp_path / label)
    nid = _seed_note(clone)
    usage_dir = clone / ".aoast" / "usage"
    usage_dir.mkdir(mode=0o700)
    (usage_dir / "state.json").write_bytes(state_bytes)
    existing = _event_line(nid)
    (usage_dir / "events.jsonl").write_bytes(existing)

    assert f"Usage logging: {expected_status}" in usage.status(clone, _NOW)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW) is None
    assert (usage_dir / "state.json").read_bytes() == state_bytes
    after = (usage_dir / "events.jsonl").read_bytes()
    assert after.startswith(existing)
    assert len(after.splitlines()) == expected_lines


@pytest.mark.parametrize("bad_state", [b"{}", b'{"until":5}', b'{"until":false}'])
def test_corrupt_until_states_are_off(tmp_path: Path, bad_state: bytes) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage_dir = clone / ".aoast" / "usage"
    usage_dir.mkdir(mode=0o700)
    (usage_dir / "state.json").write_bytes(bad_state)
    log_path = usage_dir / "events.jsonl"
    existing = _event_line(nid)
    log_path.write_bytes(existing)

    assert "unreadable state file" in usage.status(clone, _NOW)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW) is None
    assert log_path.read_bytes() == existing


def test_log_over_one_mib_is_preserved_without_trimming(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)

    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    marker_old = (
        json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "search", "query": "OLD_MARKER", "ids": []})
        + "\n"
    ).encode("ascii")
    old_line = _event_line(nid)
    initial = marker_old + old_line * (usage.SHOW_WINDOW_BYTES // len(old_line) + 5)
    assert len(initial) > usage.SHOW_WINDOW_BYTES
    log_path.write_bytes(initial)

    warn = usage.record(clone, usage.UsageEvent(kind="search", ids=(), query="NEWEST_MARKER"), _NOW)
    assert warn is None
    updated = log_path.read_bytes()
    assert updated.startswith(initial)
    added = updated[len(initial) :]
    assert len(added.splitlines()) == 1
    assert json.loads(added)["query"] == "NEWEST_MARKER"


def test_short_write_truncates_and_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    initial = _event_line(nid)
    log_path.write_bytes(initial)

    real_write = os.write
    monkeypatch.setattr(usage.os, "write", lambda fd, data: real_write(fd, data[: len(data) // 2]))
    warn = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW)
    assert warn is not None
    assert warn.startswith("warning: usage log not written:")
    assert log_path.read_bytes() == initial


def test_short_write_with_failed_truncate_includes_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    log_path.write_bytes(_event_line(nid))

    real_write = os.write

    def boom_truncate(_fd: int, _length: int) -> None:
        raise OSError("distinctive truncate boom")

    monkeypatch.setattr(usage.os, "write", lambda fd, data: real_write(fd, data[: len(data) // 2]))
    monkeypatch.setattr(usage.os, "ftruncate", boom_truncate)
    warn = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW)
    assert warn is not None
    assert warn.startswith("warning: usage log not written:")
    assert "distinctive truncate boom" in warn


def test_status_skips_multi_chunk_oversized_line(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"

    valid_nl = _event_line(nid)
    content = b" " * (usage.SHOW_WINDOW_BYTES + 1) + valid_nl + valid_nl
    log_path.write_bytes(content)
    assert usage.status(clone, _NOW) == (
        f"Usage logging: on until turned off\nLog: 1 events, {len(content)} bytes\n"
    )


def test_status_parses_exact_window_line_without_lf(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"

    valid_no_nl = _event_line(nid, trailing_nl=False)
    exact_line = b" " * (usage.SHOW_WINDOW_BYTES - len(valid_no_nl)) + valid_no_nl
    assert len(exact_line) == usage.SHOW_WINDOW_BYTES
    log_path.write_bytes(exact_line)
    assert usage.status(clone, _NOW) == (
        f"Usage logging: on until turned off\nLog: 1 events, {usage.SHOW_WINDOW_BYTES} bytes\n"
    )


def _assert_bad_lines_skipped(tmp_path: Path, bad_lines: list[bytes]) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _seed_note(clone)
    usage.enable(clone, None, _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    nid_bytes = nid.encode("ascii")
    rendered = [line.replace(b"<NID>", nid_bytes) for line in bad_lines]
    mixed = b"".join(rendered) + _event_line(nid)
    log_path.write_bytes(mixed)
    assert usage.status(clone, _NOW) == (
        f"Usage logging: on until turned off\nLog: 1 events, {len(mixed)} bytes\n"
    )
    assert usage.show(clone, 10).splitlines() == [
        f"2026-12-09T12:00:00Z  get  {nid[:13]}",
        f"skipped {len(bad_lines)} unreadable lines",
    ]


def test_status_and_show_skip_non_string_cmd(tmp_path: Path) -> None:
    bad_list = b'{"t":"2026-12-09T12:00:00Z","cmd":["get"],"ids":["<NID>"]}\n'
    bad_dict = b'{"t":"2026-12-09T12:00:00Z","cmd":{},"ids":["<NID>"]}\n'
    _assert_bad_lines_skipped(tmp_path, [bad_list, bad_dict])


def test_status_and_show_skip_oversized_integer_json(tmp_path: Path) -> None:
    huge_num_line = (
        b'{"t":"2026-12-09T12:00:00Z","cmd":"get","ids":["<NID>"],"n":' + b"9" * 5000 + b"}\n"
    )
    _assert_bad_lines_skipped(tmp_path, [huge_num_line])
