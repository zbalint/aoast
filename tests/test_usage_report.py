"""Tests for usage outcome report and log-line bounds (spec 14)."""

import json
from pathlib import Path

import pytest

from aoast import cli, usage
from helpers import init_clone
from usage_log_helpers import (
    NOW as _NOW,
    extract_eid as _extract_eid,
    label_entry as _label_entry,
    log_path as _log_path,
    padded_search_line as _padded_search_line,
    search_entry as _search_entry,
    store as _store,
)


def test_search_older_than_1mib_can_be_labelled_and_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id1 = _store(clone, "Deep note", "topaz")
    assert cli.main(["usage", "on"], root=clone) == 0
    capsys.readouterr()
    assert cli.main(["search", "--event", "topaz"], root=clone) == 0
    eid = _extract_eid(capsys.readouterr().out)

    filler_line = (
        json.dumps({"t": "2026-12-31T09:00:00Z", "cmd": "get", "ids": [id1]}) + "\n"
    ).encode("ascii")
    repeats = (usage.SHOW_WINDOW_BYTES // len(filler_line)) + 50
    with _log_path(clone).open("ab") as fh:
        fh.write(filler_line * repeats)

    assert cli.main(["usage", "label", eid, "--useful", id1[:13]], root=clone) == 0
    assert "useful 1" in capsys.readouterr().out
    assert cli.main(["usage", "report"], root=clone) == 0
    rep = capsys.readouterr().out
    assert "With a handle: 1, labelled 1, not labelled 0" in rep
    assert "Judged precision: 1/1" in rep


def _mixed_log_entries(ids: list[str]) -> list[dict[str, object]]:
    id1, id2, id3, id4, id5, id6 = ids
    return [
        _label_entry(0, "1111111111111111", useful=[id1]),
        _search_entry(1, "SecretQueryLegacy", [id1]),
        _search_entry(2, "SecretQueryBadEid", [id1, id2], eid="NOTHEX", partial=True),
        _search_entry(3, "SecretQueryOne", [id1, id2], eid="1111111111111111"),
        _label_entry(4, "1111111111111111", useful=[id1], irrelevant=[id2]),
        _label_entry(5, "1111111111111111", useful=[id1], irrelevant=[id1]),
        _search_entry(6, "SecretQueryTwo", ids, eid="2222222222222222", partial=True),
        _label_entry(7, "2222222222222222", useful=[id6]),
        _search_entry(8, "SecretQueryThree", [], eid="3333333333333333"),
        _label_entry(9, "3333333333333333", no_answer=True),
        _search_entry(10, "SecretQueryFour", [id1], eid="4444444444444444"),
        _label_entry(11, "4444444444444444", irrelevant=[id1], no_answer=True),
        _search_entry(12, "SecretQueryFive", [id1], eid="5555555555555555"),
        _search_entry(13, "SecretQueryDup", [id1], eid="9999999999999999"),
        _search_entry(14, "SecretQueryDup", [id1], eid="9999999999999999"),
        _label_entry(15, "9999999999999999", useful=[id1]),
        _search_entry(16, "SecretQuerySix", [id1, id2], eid="6666666666666666", partial=True),
        _label_entry(17, "6666666666666666", useful=[id2], missed=[id3]),
    ]


def test_report_mixed_log_doubled_and_inapplicable_labels_and_privacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    names = ("One", "Two", "Three", "Four", "Five", "Six")
    ids = [_store(clone, f"SecretTitle{name}", name.lower()) for name in names]

    assert cli.main(["usage", "report"], root=clone) == 0
    assert capsys.readouterr().out == "No usage events.\n"

    usage_dir = clone / ".aoast" / "usage"
    usage_dir.mkdir(mode=0o700)
    _log_path(clone).write_text(
        "\n".join(json.dumps(item) for item in _mixed_log_entries(ids)) + "\n", encoding="utf-8"
    )

    assert cli.main(["usage", "report"], root=clone) == 0
    rep = capsys.readouterr().out
    assert rep == (
        "Searches: 10 (exact 6, partial 3, no results 1)\n"
        "With a handle: 6, labelled 5, not labelled 1\n"
        "Without a usable handle: no handle 2, ambiguous handle 2\n"
        "Returned results in labelled searches: 11 (useful 3, irrelevant 2, unjudged 6)\n"
        "Fully judged labelled searches: 2 of 4\n"
        "Judged precision: 3/5\n"
        "First useful result at position: 1: 1, 2-5: 1, 6 or later: 1\n"
        "Labelled searches reporting a missed note: 1 (notes reported 1)\n"
        'Labelled "no answer": 1 returned results, 1 returned nothing\n'
    )
    for secret in ("SecretQuery", "SecretTitle", "1111111111111111", ids[0]):
        assert secret not in rep


def test_report_ignores_hand_written_outside_returned_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id_hit = _store(clone, "Hit note", "cobalt")
    id_other = _store(clone, "Other note", "zircon")
    eid_useful = "1111111111111111"
    eid_irrelevant = "2222222222222222"

    usage_dir = clone / ".aoast" / "usage"
    usage_dir.mkdir(mode=0o700)
    entries = [
        _search_entry(0, "q1", [id_hit], eid=eid_useful),
        _label_entry(1, eid_useful, useful=[id_hit]),
        _label_entry(2, eid_useful, useful=[id_other]),
        _search_entry(3, "q2", [id_hit], eid=eid_irrelevant),
        _label_entry(4, eid_irrelevant, irrelevant=[id_other]),
    ]
    _log_path(clone).write_text(
        "\n".join(json.dumps(item) for item in entries) + "\n", encoding="utf-8"
    )

    assert cli.main(["usage", "report"], root=clone) == 0
    rep = capsys.readouterr().out
    assert "With a handle: 2, labelled 1, not labelled 1" in rep
    assert "Returned results in labelled searches: 1 (useful 1, irrelevant 0, unjudged 0)" in rep
    assert "Judged precision: 1/1" in rep


def test_oversized_valid_line_skipped_by_report_and_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id_hit = _store(clone, "Hit note", "cobalt")
    usage.enable(clone, None, _NOW)
    eid_ok = "1111111111111111"
    eid_big_search = "2222222222222222"

    window = 220
    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", window)
    ok_search = (
        json.dumps(_search_entry(0, "ok", [id_hit], eid=eid_ok), separators=(",", ":")).encode(
            "ascii"
        )
        + b"\n"
    )
    assert len(ok_search) < window
    big_search = _padded_search_line(1, eid_big_search, [id_hit], window + 40)
    big_label_base = (
        json.dumps(_label_entry(2, eid_ok, irrelevant=[id_hit]), separators=(",", ":")) + "\n"
    )
    pad_len = (window + 40) - len(big_label_base)
    big_label_obj = _label_entry(2, eid_ok, irrelevant=[id_hit])
    big_label_obj["pad"] = "x" * (pad_len - len(',"pad":""'))
    big_label = json.dumps(big_label_obj, separators=(",", ":")).encode("ascii") + b"\n"
    assert len(big_label) == window + 40
    _log_path(clone).write_bytes(ok_search + big_search + big_label)

    assert cli.main(["usage", "report"], root=clone) == 0
    rep = capsys.readouterr().out
    assert "Searches: 1 (exact 1, partial 0, no results 0)" in rep
    assert "With a handle: 1, labelled 0, not labelled 1" in rep

    assert cli.main(["usage", "label", eid_big_search, "--useful", id_hit[:13]], root=clone) == 1
    assert capsys.readouterr().err == f"error: unknown usage event: {eid_big_search}\n"


def test_report_counts_no_handle_and_triple_ambiguous_handle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id1 = _store(clone, "Note one", "amber")
    usage_dir = clone / ".aoast" / "usage"
    usage_dir.mkdir(mode=0o700)
    shared = "aaaaaaaaaaaaaaaa"
    entries = [
        _search_entry(0, "legacy", [id1]),
        _search_entry(1, "bad", [id1], eid="NOTHEX"),
        _search_entry(2, "dup1", [id1], eid=shared),
        _search_entry(3, "dup2", [id1], eid=shared),
        _search_entry(4, "dup3", [id1], eid=shared),
    ]
    _log_path(clone).write_text(
        "\n".join(json.dumps(item) for item in entries) + "\n", encoding="utf-8"
    )

    assert cli.main(["usage", "report"], root=clone) == 0
    assert capsys.readouterr().out == (
        "Searches: 5 (exact 5, partial 0, no results 0)\n"
        "With a handle: 0, labelled 0, not labelled 0\n"
        "Without a usable handle: no handle 2, ambiguous handle 3\n"
        "Returned results in labelled searches: 0 (useful 0, irrelevant 0, unjudged 0)\n"
        "Fully judged labelled searches: 0 of 0\n"
        "Judged precision: 0/0\n"
        "First useful result at position: 1: 0, 2-5: 0, 6 or later: 0\n"
        "Labelled searches reporting a missed note: 0 (notes reported 0)\n"
        'Labelled "no answer": 0 returned results, 0 returned nothing\n'
    )


def test_append_bound_oversized_search_label_and_exact_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    id_hit = _store(clone, "Beacon note", "unique beacon")
    id_miss = _store(clone, "Miss note", "zircon only")
    usage.enable(clone, None, _NOW)
    assert cli.main(["search", "--event", "beacon"], root=clone) == 0
    eid = _extract_eid(capsys.readouterr().out)
    log_file = _log_path(clone)
    before = log_file.read_bytes()

    # Oversized search line: prints results, warning, no handle, exit 0, log unchanged.
    search_line_len = len(before)
    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", search_line_len - 1)
    assert cli.main(["search", "--event", "beacon"], root=clone) == 0
    captured = capsys.readouterr()
    assert "Beacon note" in captured.out
    assert "Usage event:" not in captured.out
    assert captured.err.startswith("warning: usage log not written:")
    assert log_file.read_bytes() == before

    # Oversized label line: refused exit 1, log unchanged, search line still readable.
    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", search_line_len)
    assert (
        cli.main(
            ["usage", "label", eid, "--useful", id_hit[:13], "--missed", id_miss[:13]],
            root=clone,
        )
        == 1
    )
    assert capsys.readouterr().err.startswith("error:")
    assert log_file.read_bytes() == before
    assert cli.main(["usage", "report"], root=clone) == 0
    assert "Searches: 1 (exact 1, partial 0, no results 0)" in capsys.readouterr().out

    # Exact bound line (newline included) is written even after a torn line separator.
    exact_line = _padded_search_line(5, "5555555555555555", [], search_line_len)
    assert len(exact_line) == search_line_len
    torn = b'{"t":"2026-12-31T09:00:00Z","cmd":"get"'
    log_file.write_bytes(torn)
    usage.append_line(clone, exact_line)
    assert log_file.read_bytes() == torn + b"\n" + exact_line
    assert cli.main(["usage", "report"], root=clone) == 0
    assert "Searches: 1 (exact 0, partial 0, no results 1)" in capsys.readouterr().out


def test_log_line_length_boundary_exact_vs_plus_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    usage.enable(clone, None, _NOW)
    eid_exact = "3333333333333333"
    eid_over = "4444444444444444"

    window = 200
    monkeypatch.setattr(usage, "SHOW_WINDOW_BYTES", window)
    exact_line = _padded_search_line(0, eid_exact, [], window)
    over_line = _padded_search_line(1, eid_over, [], window + 1)
    _log_path(clone).write_bytes(exact_line + over_line)

    assert cli.main(["usage", "report"], root=clone) == 0
    rep = capsys.readouterr().out
    assert "Searches: 1 (exact 0, partial 0, no results 1)" in rep
    assert "With a handle: 1, labelled 0, not labelled 1" in rep

    assert cli.main(["usage", "label", eid_over, "--no-answer"], root=clone) == 1
    assert capsys.readouterr().err == f"error: unknown usage event: {eid_over}\n"

    assert cli.main(["usage", "label", eid_exact, "--no-answer"], root=clone) == 0
    assert "Labelled 3333333333333333:" in capsys.readouterr().out


def test_report_drops_label_when_its_handle_appears_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "repo")
    nid = _store(clone, "Note", "body")
    eid = "1234567890abcdef"
    entries = [
        _search_entry(0, "q", [nid], eid=eid),
        _label_entry(1, eid, useful=[nid]),
        _search_entry(2, "q", [nid], eid=eid),
    ]
    (clone / ".aoast" / "usage").mkdir(mode=0o700)
    _log_path(clone).write_text(
        "".join(json.dumps(item) + "\n" for item in entries), encoding="utf-8"
    )

    assert cli.main(["usage", "report"], root=clone) == 0
    assert "With a handle: 0, labelled 0, not labelled 0" in capsys.readouterr().out
