"""Unit and contract tests for opt-in local usage logging (spec 10)."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path

import pytest

from aoast import cli, commands, usage
from aoast.errors import AoastError
from helpers import init_clone

_NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)


def _seed_notes(clone: Path) -> tuple[str, str]:
    r1 = commands.store_note(
        clone,
        commands.NewNote(
            title="Alpha beacon title",
            tags=("ops",),
            body="DistinctiveBodyAlphaWord details here.",
        ),
    )
    r2 = commands.store_note(
        clone,
        commands.NewNote(
            title="Beta beacon title",
            tags=("dev",),
            body="DistinctiveBodyBetaWord details here.",
        ),
    )
    return r1.note.id, r2.note.id


def test_off_by_default_and_empty_commands(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid, _ = _seed_notes(clone)

    commands.search_notes(clone, "beacon")
    commands.recent_notes(clone)
    commands.get_note(clone, nid[:13])

    assert not (clone / ".aoast" / "usage").exists()
    assert usage.status(clone, _NOW) == "Usage logging: off\nLog: empty\n"
    assert usage.disable(clone) == "Usage logging is already off.\n"
    assert usage.clear(clone) == "No usage log.\n"
    assert usage.show(clone) == "No usage events.\n"


def test_enable_creates_gitignore_state_and_updates_window(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    assert usage.DEFAULT_DAYS == 7
    assert usage.MAX_DAYS == 30

    msg = usage.enable(clone, "7", _NOW)
    assert msg == (
        "Usage logging is on until 2026-12-16 12:00 UTC (7 days). Log: .aoast/usage/events.jsonl\n"
    )
    gi = clone / ".aoast" / "usage" / ".gitignore"
    assert gi.read_bytes() == b"*\n"
    state = json.loads((clone / ".aoast" / "usage" / "state.json").read_text(encoding="utf-8"))
    assert state == {"until": "2026-12-16T12:00:00Z"}

    log_file = clone / ".aoast" / "usage" / "events.jsonl"
    log_file.write_text('{"t":"2026-12-09T12:00:00Z","cmd":"get","ids":[]}\n', encoding="utf-8")

    msg2 = usage.enable(clone, "2", _NOW)
    assert msg2 == (
        "Usage logging is on until 2026-12-11 12:00 UTC (2 days). Log: .aoast/usage/events.jsonl\n"
    )
    assert log_file.exists()

    gi.write_text("*.tmp\n", encoding="utf-8")
    usage.enable(clone, "3", _NOW)
    assert gi.read_bytes() == b"*\n"


@pytest.mark.parametrize("bad_days", ["0", "-1", "31", "abc", "7.5", ""])
def test_enable_rejects_invalid_days(tmp_path: Path, bad_days: str) -> None:
    clone = init_clone(tmp_path / "repo")
    with pytest.raises(AoastError, match="^days must be between 1 and 30$"):
        usage.enable(clone, bad_days, _NOW)


def test_record_search_recent_get_schemas_and_privacy(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, nid2 = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)

    q_special = 'alpha "quoted"\nline \u2603'
    ev_search = usage.UsageEvent(
        kind="search",
        ids=(nid2, nid1),
        query=q_special,
        tag="ops",
        limit=5,
        expired=True,
        partial=True,
    )
    assert usage.record(clone, ev_search, _NOW) is None
    assert (
        usage.record(clone, usage.UsageEvent(kind="search", ids=(), query="missing"), _NOW) is None
    )
    assert (
        usage.record(clone, usage.UsageEvent(kind="recent", ids=(nid1,), tag=None, limit=10), _NOW)
        is None
    )
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW) is None

    raw = (clone / ".aoast" / "usage" / "events.jsonl").read_text(encoding="utf-8")
    assert "Alpha beacon title" not in raw
    assert "DistinctiveBodyAlphaWord" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    assert list(rows[0].keys()) == [
        "t",
        "cmd",
        "query",
        "tag",
        "limit",
        "expired",
        "partial",
        "ids",
    ]
    assert rows[0]["query"] == q_special
    assert rows[0]["ids"] == [nid2, nid1]
    assert rows[1]["ids"] == []
    assert rows[1]["tag"] is None
    assert list(rows[2].keys()) == ["t", "cmd", "tag", "limit", "ids"]
    assert rows[2]["tag"] is None
    assert list(rows[3].keys()) == ["t", "cmd", "ids"]
    assert rows[3]["ids"] == [nid1]


def test_query_truncation_boundary(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    usage.enable(clone, "7", _NOW)

    exact = "a" * 1000
    over = "b" * 1001
    usage.record(clone, usage.UsageEvent(kind="search", ids=(), query=exact), _NOW)
    usage.record(clone, usage.UsageEvent(kind="search", ids=(), query=over), _NOW)

    rows = [
        json.loads(line)
        for line in (clone / ".aoast" / "usage" / "events.jsonl").read_text("utf-8").splitlines()
    ]
    assert "query_truncated" not in rows[0]
    assert rows[0]["query"] == exact
    assert list(rows[1].keys()) == [
        "t",
        "cmd",
        "query",
        "query_truncated",
        "tag",
        "limit",
        "expired",
        "partial",
        "ids",
    ]
    assert rows[1]["query"] == "b" * 1000
    assert rows[1]["query_truncated"] is True


def test_expiry_disable_and_clear(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "1", _NOW)
    until = _NOW + timedelta(days=1)

    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), until) is None
    assert not (clone / ".aoast" / "usage" / "events.jsonl").exists()
    assert usage.status(clone, until) == (
        "Usage logging: expired at 2026-12-10 12:00 UTC (run ./aoast usage on to resume)\n"
        "Log: empty\n"
    )

    usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW)
    off_msg = usage.disable(clone)
    assert off_msg == (
        "Usage logging is off. The log is kept; run ./aoast usage clear to delete it.\n"
    )
    assert not (clone / ".aoast" / "usage" / "state.json").exists()
    assert (clone / ".aoast" / "usage" / "events.jsonl").exists()

    usage.enable(clone, "1", _NOW)
    assert usage.clear(clone) == "Usage log cleared.\n"
    assert not (clone / ".aoast" / "usage" / "events.jsonl").exists()
    assert (clone / ".aoast" / "usage" / "state.json").exists()


def test_size_cap_trims_to_newest_whole_lines(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)
    assert usage.MAX_LOG_BYTES == 1_048_576
    assert usage.TRIM_TARGET_BYTES == 786_432

    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    # Exactly 1_048_576 bytes does not trim; exceeding it trims to <= 786_432
    boundary_line = b"a" * 63 + b"\n"
    log_path.write_bytes(boundary_line * (1_048_576 // 64 - 2))
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW) is None
    assert log_path.stat().st_size <= 1_048_576
    assert log_path.stat().st_size > 786_432

    (clone / ".aoast" / "usage" / ".events.jsonl.tmp").write_text("stale", encoding="utf-8")
    old_line = json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": [nid1]}) + "\n"
    marker_old = (
        json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "search", "query": "OLD_MARKER", "ids": []})
        + "\n"
    )
    pad = (old_line * (1_048_576 // len(old_line) + 5)).encode("ascii")
    log_path.write_bytes(marker_old.encode("ascii") + pad)

    warn = usage.record(
        clone,
        usage.UsageEvent(kind="search", ids=(), query="NEWEST_MARKER"),
        _NOW,
    )
    assert warn is None
    assert not (clone / ".aoast" / "usage" / ".events.jsonl.tmp").exists()
    trimmed = log_path.read_bytes()
    assert len(trimmed) <= 786_432
    lines = trimmed.decode("ascii").splitlines()
    parsed = [json.loads(line) for line in lines]
    assert parsed[-1]["query"] == "NEWEST_MARKER"
    assert all(row.get("query") != "OLD_MARKER" for row in parsed)


def test_symlinks_and_non_regular_files_refused_and_warned(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage_dir = clone / ".aoast" / "usage"
    target = tmp_path / "outside"
    target.mkdir()

    usage_dir.symlink_to(target)
    with pytest.raises(AoastError, match="usage path must not be a symbolic link"):
        usage.enable(clone, "7", _NOW)
    with pytest.raises(AoastError, match="usage path must not be a symbolic link"):
        usage.show(clone)
    with pytest.raises(AoastError, match="usage path must not be a symbolic link"):
        usage.clear(clone)
    assert "unreadable state file" in usage.status(clone, _NOW)
    assert "Log: unreadable" in usage.status(clone, _NOW)
    warn = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW)
    assert warn is not None
    assert warn.startswith("warning: usage log not written:")

    usage_dir.unlink()
    usage.enable(clone, "7", _NOW)
    fifo = usage_dir / "events.jsonl"
    os.mkfifo(fifo)
    with pytest.raises(AoastError, match="usage path is not a regular file"):
        usage.clear(clone)
    warn_fifo = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW)
    assert warn_fifo is not None
    assert warn_fifo.startswith("warning: usage log not written:")


def test_readonly_dir_warns_and_corrupt_state_is_off(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)
    usage_dir = clone / ".aoast" / "usage"
    usage_dir.chmod(0o500)
    try:
        warn = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW)
    finally:
        usage_dir.chmod(0o700)
    assert warn is not None
    assert warn.startswith("warning: usage log not written:")

    state_path = usage_dir / "state.json"
    state_path.write_text("{not-json", encoding="utf-8")
    assert "unreadable state file" in usage.status(clone, _NOW)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW) is None

    state_path.write_bytes(b"{" + b" " * 4096 + b"}")
    assert "unreadable state file" in usage.status(clone, _NOW)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW) is None

    valid_oversized = json.dumps({"until": "2026-12-16T12:00:00Z", "pad": "x" * 4096}).encode()
    assert len(valid_oversized) > 4096
    state_path.write_bytes(valid_oversized)
    assert "unreadable state file" in usage.status(clone, _NOW)
    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW) is None


def test_show_formatting_limits_hostile_and_midfile_read(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, nid2 = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)

    for bad_limit in (0, 51, True):
        with pytest.raises(AoastError, match="^limit must be between 1 and 50$"):
            usage.show(clone, bad_limit)

    usage.record(
        clone, usage.UsageEvent(kind="search", ids=(), query="bad\udce2q", tag="a\x1bb"), _NOW
    )
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("not-json\n")
        handle.write(json.dumps({"t": "bad", "cmd": "get", "ids": [nid1]}) + "\n")
        handle.write(
            json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": ["short"]}) + "\n"
        )
    usage.record(clone, usage.UsageEvent(kind="get", ids=(nid2,)), _NOW + timedelta(seconds=1))

    out = usage.show(clone, 10)
    lines = out.splitlines()
    assert lines[0] == '2026-12-09T12:00:00Z  search  "bad\\udce2q"  tag="a\\u001bb"  -> '
    assert lines[1] == f"2026-12-09T12:00:01Z  get  {nid2[:13]}"
    assert lines[2] == "skipped 3 unreadable lines"
    assert "\x1b" not in out

    # Oversized log (> MAX_LOG_BYTES): cut first line must not be counted as skipped
    filler = (
        json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": [nid1]}) + "\n"
    ).encode()
    log_path.write_bytes(b"corrupt-head\n" + filler * (1_048_576 // len(filler) + 20))
    out_big = usage.show(clone, 2)
    assert "skipped" not in out_big
    assert len(out_big.splitlines()) == 2


def test_stale_tmp_files_cleaned_and_stdout_before_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)

    usage_dir = clone / ".aoast" / "usage"
    (usage_dir / ".state.json.tmp").write_text("stale", encoding="utf-8")
    (usage_dir / ".events.jsonl.tmp").write_text("stale", encoding="utf-8")
    usage.enable(clone, "5", _NOW)
    assert not (usage_dir / ".state.json.tmp").exists()

    seen_stdout: list[str] = []

    def fake_record(root: Path, event: usage.UsageEvent, now: datetime) -> str | None:
        seen_stdout.append(capsys.readouterr().out)
        return None

    monkeypatch.setattr(usage, "record", fake_record)
    rc = cli.main(["search", "beacon"], root=clone)
    assert rc == 0
    assert seen_stdout
    assert "Alpha beacon title" in seen_stdout[0]

    rc_get = cli.main(["get", nid1[:13]], root=clone)
    assert rc_get == 0
    assert f"id: {nid1}" in seen_stdout[1]


def test_output_ids_and_partial_flag(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, nid2 = _seed_notes(clone)

    exact = commands.search_notes(clone, "Alpha beacon")
    assert exact.ids == (nid1,)
    assert exact.partial is False

    multi = commands.search_notes(clone, "beacon")
    assert len(multi.ids) == 2
    shown_shorts = [
        line.split()[0] for line in multi.text.splitlines() if line[:13] in {nid1[:13], nid2[:13]}
    ]
    assert [nid[:13] for nid in multi.ids] == shown_shorts

    partial = commands.search_notes(clone, "Alpha beacon missingword")
    assert partial.ids == (nid1,)
    assert partial.partial is True

    rec = commands.recent_notes(clone, limit=5)
    assert set(rec.ids) == {nid1, nid2}

    got = commands.get_note(clone, nid2[:13])
    assert got.ids == (nid2,)


def test_show_raw_window_blank_lines_and_recent_order(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"

    valid_line = json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": [nid1]}) + "\n"
    log_path.write_text("bad-oldest\n" + valid_line * 10, encoding="utf-8")
    out_top = usage.show(clone, 2)
    assert "skipped" not in out_top
    assert len(out_top.splitlines()) == 2

    log_path.write_text(valid_line * 5 + "bad\n" * 10, encoding="utf-8")
    assert usage.show(clone, 10) == "skipped 10 unreadable lines\n"

    log_path.write_text(valid_line + "\n", encoding="utf-8")
    assert usage.show(clone, 5).splitlines() == [
        f"2026-12-09T12:00:00Z  get  {nid1[:13]}",
        "skipped 1 unreadable lines",
    ]
    assert "Log: 1 events, " in usage.status(clone, _NOW)

    log_path.unlink()
    usage.record(clone, usage.UsageEvent(kind="recent", ids=(nid1,), tag="ops", limit=5), _NOW)
    assert (
        usage.show(clone, 5) == f'2026-12-09T12:00:00Z  recent  limit=5 tag="ops"  -> {nid1[:13]}\n'
    )


def test_symlink_state_and_log_refused_by_all_verbs(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    usage.enable(clone, "7", _NOW)
    usage_dir = clone / ".aoast" / "usage"
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")

    (usage_dir / "state.json").unlink()
    (usage_dir / "state.json").symlink_to(outside)
    for fn in (
        lambda: usage.enable(clone, "7", _NOW),
        lambda: usage.disable(clone),
        lambda: usage.show(clone),
        lambda: usage.clear(clone),
    ):
        with pytest.raises(AoastError, match="usage path must not be a symbolic link"):
            fn()

    (usage_dir / "state.json").unlink()
    (usage_dir / "events.jsonl").symlink_to(outside)
    for fn in (
        lambda: usage.enable(clone, "7", _NOW),
        lambda: usage.disable(clone),
        lambda: usage.show(clone),
        lambda: usage.clear(clone),
    ):
        with pytest.raises(AoastError, match="usage path must not be a symbolic link"):
            fn()


def test_trim_failure_warns_after_write_and_cli_locks_and_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)

    def boom(_path: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(usage, "_trim_log", boom)
    warn = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid1,)), _NOW)
    assert warn == "warning: usage log not trimmed: disk full"
    assert nid1 in (clone / ".aoast" / "usage" / "events.jsonl").read_text(encoding="utf-8")
    monkeypatch.undo()

    assert cli.main(["search", "Alpha beacon missingword"], root=clone) == 0
    last_row = json.loads(
        (clone / ".aoast" / "usage" / "events.jsonl").read_text("utf-8").splitlines()[-1]
    )
    assert last_row["partial"] is True

    held: list[str] = []
    real_hold = cli.lock.hold

    def spy_hold(root: Path):  # type: ignore[no-untyped-def]
        held.append("held")
        return real_hold(root)

    monkeypatch.setattr(cli.lock, "hold", spy_hold)
    for argv in (
        ["usage", "on"],
        ["usage", "status"],
        ["usage", "show"],
        ["usage", "off"],
        ["usage", "clear"],
    ):
        assert cli.main(argv, root=clone) == 0
    assert len(held) == 5

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["usage"], root=clone)
    assert exc_info.value.code != 0


def test_deeply_nested_json_line_skipped_by_show_and_status(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid1, _ = _seed_notes(clone)
    usage.enable(clone, "7", _NOW)
    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    valid_line = json.dumps({"t": "2026-12-09T12:00:00Z", "cmd": "get", "ids": [nid1]}) + "\n"
    nested_line = b"[" * 100_000 + b"]" * 100_000 + b"\n"
    log_path.write_bytes(valid_line.encode("ascii") + nested_line)

    assert usage.show(clone, 10).splitlines() == [
        f"2026-12-09T12:00:00Z  get  {nid1[:13]}",
        "skipped 1 unreadable lines",
    ]
    assert "Log: 1 events, " in usage.status(clone, _NOW)
