"""Tests for optional local usage outcome labels and report (spec 14)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess

import pytest

from aoast import cli, commands, timeutil, usage
from helpers import init_clone
from usage_log_helpers import (
    NOW as _NOW,
    extract_eid as _extract_eid,
    log_path as _log_path,
    search_entry as _search_entry,
    store as _store,
)


def _read_lines(clone: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in _log_path(clone).read_text(encoding="utf-8").splitlines()]


def _run_launcher(clone: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(clone / "aoast"), *args],
        cwd=clone.parent,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_search_without_event_flag_preserves_output_and_log_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    _store(clone, "Alpha guide", "alpha beacon detail")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()

    assert cli.main(["search", "alpha"], root=clone) == 0
    captured = capsys.readouterr()
    assert "Usage event:" not in captured.out
    assert captured.err == ""

    entries = _read_lines(clone)
    assert len(entries) == 1
    assert set(entries[0].keys()) == {
        "t",
        "cmd",
        "query",
        "tag",
        "limit",
        "expired",
        "partial",
        "ids",
    }
    assert "eid" not in entries[0]


def test_two_identical_searches_get_distinct_handles_and_independent_labels(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id_a = _store(clone, "Alpha one", "quartz common")
    id_b = _store(clone, "Beta two", "quartz common")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()

    assert cli.main(["search", "--event", "quartz"], root=clone) == 0
    eid1 = _extract_eid(capsys.readouterr().out)
    assert cli.main(["search", "--event", "quartz"], root=clone) == 0
    eid2 = _extract_eid(capsys.readouterr().out)
    assert eid1 != eid2

    assert cli.main(["usage", "label", eid1, "--useful", id_a[:13]], root=clone) == 0
    assert "Labelled " in capsys.readouterr().out
    assert cli.main(["usage", "label", eid2, "--irrelevant", id_b[:13]], root=clone) == 0
    assert "Labelled " in capsys.readouterr().out

    lines = _read_lines(clone)
    assert [ln["cmd"] for ln in lines] == ["search", "search", "label", "label"]
    assert lines[2]["eid"] == eid1
    assert lines[2]["useful"] == [id_a]
    assert lines[2]["irrelevant"] == []
    assert lines[3]["eid"] == eid2
    assert lines[3]["irrelevant"] == [id_b]
    assert lines[3]["useful"] == []


def test_zero_result_search_prints_handle_and_can_label_no_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()

    assert cli.main(["search", "--event", "nonexistentwordxyz"], root=clone) == 0
    captured = capsys.readouterr()
    assert "No notes found." in captured.out
    eid = _extract_eid(captured.out)

    assert cli.main(["usage", "label", eid, "--no-answer"], root=clone) == 0
    out = capsys.readouterr().out
    assert out == f"Labelled {eid}: useful 0, irrelevant 0, unjudged 0, missed 0, no answer.\n"


@pytest.mark.parametrize(
    "state_kind",
    ["absent", "corrupt", "expired"],
)
def test_event_flag_with_inactive_state_keeps_results_warns_no_handle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state_kind: str,
) -> None:
    clone = init_clone(tmp_path / state_kind)
    _store(clone, "Beacon note", "unique beacon")
    monkeypatch.setattr(timeutil, "utcnow", lambda: _NOW)
    if state_kind == "corrupt":
        usage_dir = clone / ".aoast" / "usage"
        usage_dir.mkdir(mode=0o700)
        (usage_dir / "state.json").write_bytes(b"{bad")
    elif state_kind == "expired":
        usage.enable(clone, "1", _NOW - timedelta(days=2))

    assert cli.main(["search", "--event", "beacon"], root=clone) == 0
    captured = capsys.readouterr()
    assert "Beacon note" in captured.out
    assert "Usage event:" not in captured.out
    assert captured.err == "warning: no usage event: usage logging is off\n"


def test_event_flag_with_unsafe_log_path_and_failed_write_prints_no_handle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "repo")
    _store(clone, "Beacon note", "unique beacon")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()

    target = tmp_path / "outside.jsonl"
    target.write_text("", encoding="utf-8")
    _log_path(clone).symlink_to(target)
    assert cli.main(["search", "--event", "beacon"], root=clone) == 0
    captured = capsys.readouterr()
    assert "Beacon note" in captured.out
    assert "Usage event:" not in captured.out
    assert captured.err.startswith("warning: usage log not written:")

    _log_path(clone).unlink()

    def _boom(_fd: int, _data: bytes) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(os, "write", _boom)
    assert cli.main(["search", "--event", "beacon"], root=clone) == 0
    captured = capsys.readouterr()
    assert "Beacon note" in captured.out
    assert "Usage event:" not in captured.out
    assert captured.err.startswith("warning: usage log not written:")


def _assert_refused_unchanged(
    clone: Path,
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    expected_bytes: bytes,
) -> None:
    assert cli.main(argv, root=clone) == 1, f"expected refusal for {argv}"
    assert capsys.readouterr().err.startswith("error:")
    assert _log_path(clone).read_bytes() == expected_bytes


def _label_refusal_cases(eid: str, id_hit: str, id_miss: str) -> list[list[str]]:
    return [
        ["usage", "label", eid],
        ["usage", "label", "BADHANDLE"],
        ["usage", "label", "0" * 16],
        ["usage", "label", eid, "--useful", id_miss[:13]],
        ["usage", "label", eid, "--irrelevant", id_miss[:13]],
        ["usage", "label", eid, "--missed", id_hit[:13]],
        ["usage", "label", eid, "--useful", id_hit[:13], "--irrelevant", id_hit[:13]],
        ["usage", "label", eid, "--no-answer", "--useful", id_hit[:13]],
        ["usage", "label", eid, "--no-answer", "--missed", id_miss[:13]],
        ["usage", "label", eid, "--useful", "deadbeef"],
    ]


def test_label_refusals_leave_log_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "repo")
    id_hit = _store(clone, "Hit note", "cobalt")
    id_miss = _store(clone, "Miss note", "zircon")
    id_arch = _store(clone, "Archived miss", "obsidian")
    commands.archive_note(clone, id_arch, archive=True)

    monkeypatch.setattr(timeutil, "utcnow", lambda: _NOW)
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()
    assert cli.main(["search", "--event", "cobalt"], root=clone) == 0
    eid = _extract_eid(capsys.readouterr().out)
    log_file = _log_path(clone)
    before = log_file.read_bytes()

    for argv in _label_refusal_cases(eid, id_hit, id_miss):
        _assert_refused_unchanged(clone, argv, capsys, before)

    for flag in ("--useful", "--irrelevant"):
        assert cli.main(["usage", "label", eid, flag, id_miss[:13]], root=clone) == 1
        assert (
            capsys.readouterr().err
            == f"error: among that search's returned results: no note starts with {id_miss[:13]}\n"
        )
    assert log_file.read_bytes() == before

    dup_eid = "abcdef0123456789"
    dup_line = (json.dumps(_search_entry(0, "cobalt", [id_hit], eid=dup_eid)) + "\n").encode(
        "ascii"
    )
    with log_file.open("ab") as fh:
        fh.write(dup_line + dup_line)
    before_dup = log_file.read_bytes()
    _assert_refused_unchanged(
        clone, ["usage", "label", dup_eid, "--useful", id_hit[:13]], capsys, before_dup
    )

    assert cli.main(["usage", "off"], root=clone) == 0
    capsys.readouterr()
    _assert_refused_unchanged(
        clone, ["usage", "label", eid, "--useful", id_hit[:13]], capsys, before_dup
    )

    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()
    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", 32)
    _assert_refused_unchanged(
        clone, ["usage", "label", eid, "--useful", id_hit[:13]], capsys, before_dup
    )

    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", 1_048_576)
    monkeypatch.setattr(os, "open", lambda *_a, **_k: (_ for _ in ()).throw(OSError("denied")))
    assert cli.main(["usage", "label", eid, "--useful", id_hit[:13]], root=clone) == 1
    assert capsys.readouterr().err.startswith("error:")
    monkeypatch.undo()
    assert log_file.read_bytes() == before_dup

    assert cli.main(["usage", "label", eid, "--missed", id_arch[:13]], root=clone) == 0
    assert "missed 1." in capsys.readouterr().out


def test_short_write_after_torn_line_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _store(clone, "Note", "body")
    usage.enable(clone, None, _NOW)
    torn = b'{"t":"2026-12-31T09:00:00Z","cmd":"get"'
    _log_path(clone).write_bytes(torn)

    real_write = os.write

    def _partial_write(fd: int, data: bytes) -> int:
        return real_write(fd, data[:5])

    monkeypatch.setattr(os, "write", _partial_write)
    warning = usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW)
    assert warning is not None
    assert "short write" in warning
    assert _log_path(clone).read_bytes() == torn


def test_append_after_torn_line_keeps_new_line_valid_and_torn_skipped(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _store(clone, "Note", "body")
    usage.enable(clone, None, _NOW)
    torn = b'{"t":"2026-12-31T09:00:00Z","cmd":"get"'
    _log_path(clone).write_bytes(torn)

    assert usage.record(clone, usage.UsageEvent(kind="get", ids=(nid,)), _NOW) is None
    raw = _log_path(clone).read_bytes()
    assert raw.startswith(torn + b"\n")
    out = usage.show(clone)
    assert f"get  {nid[:13]}" in out
    assert "skipped 1 unreadable lines" in out


def test_unjudged_relabel_and_identical_relabel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id1 = _store(clone, "One", "emerald")
    id2 = _store(clone, "Two", "emerald")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()
    assert cli.main(["search", "--event", "emerald"], root=clone) == 0
    eid = _extract_eid(capsys.readouterr().out)

    assert (
        cli.main(["usage", "label", eid, "--useful", id1[:13], "--useful", id1[:13]], root=clone)
        == 0
    )
    assert (
        capsys.readouterr().out
        == f"Labelled {eid}: useful 1, irrelevant 0, unjudged 1, missed 0.\n"
    )
    size_after_first = _log_path(clone).stat().st_size

    assert cli.main(["usage", "label", eid, "--useful", id1[:13]], root=clone) == 0
    assert capsys.readouterr().out == "Label unchanged.\n"
    assert _log_path(clone).stat().st_size == size_after_first

    assert cli.main(["usage", "label", eid, "--irrelevant", id2[:13]], root=clone) == 0
    assert (
        capsys.readouterr().out
        == f"Labelled {eid}: useful 0, irrelevant 1, unjudged 1, missed 0.\n"
    )


def test_usage_show_and_status_with_label_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id1 = _store(clone, "Note one", "amber")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()
    assert cli.main(["search", "--event", "amber"], root=clone) == 0
    eid = _extract_eid(capsys.readouterr().out)
    assert cli.main(["usage", "label", eid, "--useful", id1[:13]], root=clone) == 0
    capsys.readouterr()
    assert cli.main(["search", "--event", "nohitxyz"], root=clone) == 0
    eid_no_ans = _extract_eid(capsys.readouterr().out)
    assert cli.main(["usage", "label", eid_no_ans, "--no-answer"], root=clone) == 0
    capsys.readouterr()

    assert cli.main(["usage", "show"], root=clone) == 0
    show_lines = capsys.readouterr().out.splitlines()
    label_lines = [line for line in show_lines if "  label " in line]
    assert label_lines[0].endswith(f"label {eid}  useful=1 irrelevant=0 missed=0")
    assert label_lines[1].endswith(f"label {eid_no_ans}  useful=0 irrelevant=0 missed=0 no-answer")

    assert cli.main(["usage", "status"], root=clone) == 0
    status_out = capsys.readouterr().out
    assert "Log: 4 events," in status_out


def _search_eids(parsed: list[dict[str, object]]) -> list[object]:
    return [ln["eid"] for ln in parsed if ln["cmd"] == "search" and "eid" in ln]


def _assert_clear_result(argv: tuple[str, ...], res: subprocess.CompletedProcess[str]) -> None:
    if argv[1] == "label" and res.returncode == 1:
        assert "unknown usage event" in res.stderr
        return
    assert res.returncode == 0, res.stderr


def test_concurrent_searches_and_labels_without_clear(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo", via_subprocess=True)
    stored = _run_launcher(clone, "store", "Concurrent target", "--body", "cobaltbeacon")
    assert stored.returncode == 0
    short_id = stored.stdout.splitlines()[0].split()[1].rstrip(":")
    assert _run_launcher(clone, "usage", "on").returncode == 0

    seeded_eids = [
        _extract_eid(_run_launcher(clone, "search", "--event", "cobaltbeacon").stdout)
        for _ in range(4)
    ]
    tasks: list[tuple[str, ...]] = [("search", "--event", "cobaltbeacon") for _ in range(6)] + [
        ("usage", "label", eid, "--useful", short_id) for eid in seeded_eids
    ]

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        results = list(pool.map(lambda args: _run_launcher(clone, *args), tasks))

    for res in results:
        assert res.returncode == 0, res.stderr

    printed_eids = [_extract_eid(res.stdout) for res in results[:6]]
    assert len(set(printed_eids)) == 6
    parsed = _read_lines(clone)
    search_eids = _search_eids(parsed)
    assert all(search_eids.count(eid) == 1 for eid in printed_eids)
    assert set(seeded_eids).issubset({ln["eid"] for ln in parsed if ln["cmd"] == "label"})


def test_concurrent_searches_labels_and_clear(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo", via_subprocess=True)
    stored = _run_launcher(clone, "store", "Concurrent target", "--body", "amberbeacon")
    assert stored.returncode == 0
    short_id = stored.stdout.splitlines()[0].split()[1].rstrip(":")
    assert _run_launcher(clone, "usage", "on").returncode == 0

    seeded_eid = _extract_eid(_run_launcher(clone, "search", "--event", "amberbeacon").stdout)
    tasks: list[tuple[str, ...]] = [("search", "--event", "amberbeacon") for _ in range(4)] + [
        ("usage", "clear"),
        ("usage", "label", seeded_eid, "--useful", short_id),
        ("usage", "label", seeded_eid, "--irrelevant", short_id),
    ]

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        results = list(pool.map(lambda args: _run_launcher(clone, *args), tasks))

    for argv, res in zip(tasks, results, strict=True):
        _assert_clear_result(argv, res)

    printed_eids = [_extract_eid(res.stdout) for res in results[:4]]
    assert len(set(printed_eids)) == 4
    if _log_path(clone).exists():
        search_eids = _search_eids(_read_lines(clone))
        assert all(search_eids.count(eid) <= 1 for eid in printed_eids)
