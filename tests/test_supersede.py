"""Tests for explicit note supersession (commands, search ordering, check, cli)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from helpers import init_clone
import pytest

from aoast import cli, commands, index, maintain, notes, repo, timeutil
from aoast.errors import AoastError


def _make_note(clone: Path, seq: int, **fields: Any) -> notes.Note:
    stamp = fields.pop("updated", None) or datetime(2026, 12, 3, 12, 0, seq, tzinfo=UTC)
    nid = f"019a{seq:04x}-0000-7000-8000-{seq:012x}"
    note = notes.Note(
        id=nid,
        title=fields.pop("title", f"Title {seq}"),
        tags=fields.pop("tags", ()),
        created=stamp,
        updated=stamp,
        expiry=fields.pop("expiry", None),
        body=fields.pop("body", f"body {seq}"),
        superseded_by=fields.pop("superseded_by", None),
        supersede_reason=fields.pop("supersede_reason", None),
    )
    repo.write_note_file(clone, note)
    return note


def test_supersede_happy_path_get_and_chain_current(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old_exp = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    a = _make_note(clone, 1, title="Decision A", body="body a", tags=("arch",), expiry=old_exp)
    b = _make_note(clone, 2, title="Decision B", body="body b")
    c = _make_note(clone, 3, title="Decision C", body="body c")
    b_before = (clone / "memory" / f"{b.id}.md").read_text(encoding="utf-8")

    res = commands.supersede_note(clone, a.id[:8], b.id[:8], "  moved to B  ")
    assert res.short == a.id[:13]
    assert res.warnings == ()
    assert (clone / "memory" / f"{b.id}.md").read_text(encoding="utf-8") == b_before

    reloaded_a = repo.load_note(clone, a.id)
    assert reloaded_a.superseded_by == b.id
    assert reloaded_a.supersede_reason == "moved to B"
    assert reloaded_a.updated >= a.updated
    assert (
        reloaded_a.id,
        reloaded_a.title,
        reloaded_a.tags,
        reloaded_a.created,
        reloaded_a.expiry,
        reloaded_a.body,
    ) == (
        a.id,
        a.title,
        a.tags,
        a.created,
        a.expiry,
        a.body,
    )

    commands.supersede_note(clone, b.id[:8], c.id[:8], "moved to C")
    got_a = commands.get_note(clone, a.id[:8]).text
    assert f"superseded by: {b.id[:13]} Decision B - moved to B" in got_a
    assert f"current: {c.id[:13]} Decision C" in got_a
    got_b = commands.get_note(clone, b.id[:8]).text
    assert f"supersedes: {a.id[:13]} Decision A" in got_b
    assert "current:" not in got_b


def test_supersede_rejects_bad_reason(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], b.id[:8], "   ")
    assert str(exc.value) == "supersede reason must not be empty"


def test_supersede_rejects_self(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], a.id[:8], "self")
    assert str(exc.value) == "a note cannot supersede itself"


def test_supersede_rejects_archived_old(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    repo.move_note(clone, a.id, archive=True)
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], b.id[:8], "arch old")
    assert str(exc.value) == f"{a.id[:13]} is archived; run ./aoast unarchive {a.id[:13]} first"


def test_supersede_rejects_archived_new(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    repo.move_note(clone, b.id, archive=True)
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], b.id[:8], "arch new")
    assert str(exc.value) == f"{b.id[:13]} is archived; run ./aoast unarchive {b.id[:13]} first"


def test_supersede_rejects_expired_new(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    exp = _make_note(
        clone, 2, title="Expired", body="body e", expiry=timeutil.utcnow() - timedelta(days=1)
    )
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], exp.id[:8], "to expired")
    assert str(exc.value) == f"{exp.id[:13]} is expired; supersede with an active note"


def test_supersede_rejects_when_successor_available(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    c = _make_note(clone, 3, title="Note C", body="body c")
    commands.supersede_note(clone, a.id[:8], b.id[:8], "first")
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, a.id[:8], c.id[:8], "second")
    assert (
        str(exc.value)
        == f"{a.id[:13]} is already superseded by {b.id[:13]}; supersede that note instead"
    )


def test_supersede_rejects_cycle(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    commands.supersede_note(clone, a.id[:8], b.id[:8], "first")
    with pytest.raises(AoastError) as exc:
        commands.supersede_note(clone, b.id[:8], a.id[:8], "cycle")
    assert str(exc.value) == f"{a.id[:13]} already leads to {b.id[:13]}; this would make a cycle"


def test_supersede_replaces_unavailable_successor(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Note A", body="body a")
    b = _make_note(clone, 2, title="Note B", body="body b")
    c = _make_note(clone, 3, title="Note C", body="body c")
    commands.supersede_note(clone, a.id[:8], b.id[:8], "first")
    repo.move_note(clone, b.id, archive=True)
    commands.supersede_note(clone, a.id[:8], c.id[:8], "replace archived")
    assert (
        f"superseded by: {c.id[:13]} Note C - replace archived"
        in commands.get_note(clone, a.id[:8]).text
    )


def test_edit_preserves_supersession_fields(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Old", body="first")
    b = _make_note(clone, 2, title="New", body="second")
    commands.supersede_note(clone, a.id[:8], b.id[:8], "reason kept")
    commands.edit_note(clone, a.id[:8], commands.EditRequest(title="Old edited", append="more"))
    reloaded = repo.load_note(clone, a.id)
    assert reloaded.superseded_by == b.id
    assert reloaded.supersede_reason == "reason kept"


def test_search_ordering_pairwise_and_labels(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old = _make_note(clone, 1, title="Zephyr", body="zephyr decision", tags=("keep",))
    new = _make_note(clone, 2, title="Updated choice", body="zephyr", tags=("other",))
    unrelated = _make_note(clone, 3, title="Other notes", body="zephyr")
    commands.supersede_note(clone, old.id[:8], new.id[:8], "newer")

    out_5 = commands.search_notes(clone, "zephyr", commands.SearchOptions(limit=5)).text
    hit_lines = [line for line in out_5.splitlines() if line.startswith("019a")]
    assert [line[:13] for line in hit_lines] == [new.id[:13], old.id[:13], unrelated.id[:13]]
    assert f"(superseded by {new.id[:13]})" in hit_lines[1]

    out_1 = commands.search_notes(clone, "zephyr", commands.SearchOptions(limit=1)).text
    assert new.id[:13] in out_1
    assert old.id[:13] not in out_1

    # Tag filter excludes successor -> old keeps its BM25 position and label
    out_tag = commands.search_notes(
        clone, "zephyr", commands.SearchOptions(limit=5, tag="keep")
    ).text
    tag_lines = [line for line in out_tag.splitlines() if line.startswith("019a")]
    assert [line[:13] for line in tag_lines] == [old.id[:13]]
    assert f"(superseded by {new.id[:13]})" in tag_lines[0]

    # Archived successor does not demote old note
    repo.move_note(clone, new.id, archive=True)
    out_arch = commands.search_notes(clone, "zephyr", commands.SearchOptions(limit=5)).text
    arch_lines = [line for line in out_arch.splitlines() if line.startswith("019a")]
    assert arch_lines[0].startswith(old.id[:13])
    assert f"(superseded by {new.id[:13]})" in arch_lines[0]

    recent_out = commands.recent_notes(clone, limit=5).text
    assert f"(superseded by {new.id[:13]})" in recent_out


def test_search_chain_partial_unrelated_and_rebuild(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Kestrel", body="kestrel beta")
    b = _make_note(clone, 2, title="Mid", body="kestrel beta")
    c = _make_note(clone, 3, title="Final", body="kestrel gamma")
    u1 = _make_note(clone, 4, title="Other 1", body="kestrel kestrel")
    u2 = _make_note(clone, 5, title="Other 2", body="kestrel kestrel")
    commands.supersede_note(clone, a.id[:8], b.id[:8], "to b")
    commands.supersede_note(clone, b.id[:8], c.id[:8], "to c")

    # Window limit 3 cuts c below BM25 window, yet c is pulled in before b and a
    out = commands.search_notes(clone, "kestrel", commands.SearchOptions(limit=3)).text
    ids = [line[:13] for line in out.splitlines() if line.startswith("019a")]
    assert ids == [c.id[:13], b.id[:13], a.id[:13]]

    # Partial search: 3 query words, c only has 1 ('kestrel'), b has 2 ('kestrel','beta')
    partial = commands.search_notes(
        clone, "kestrel beta delta", commands.SearchOptions(limit=5)
    ).text
    p_ids = [line[:13] for line in partial.splitlines() if line.startswith("019a")]
    assert p_ids == [b.id[:13], a.id[:13]]

    # Rebuild preserves get and search
    (clone / index.INDEX_PATH).unlink()
    assert f"superseded by: {b.id[:13]}" in commands.get_note(clone, a.id[:8]).text
    assert commands.search_notes(clone, "kestrel", commands.SearchOptions(limit=3)).text == out
    assert u1.id != u2.id


def test_search_unrelated_when_successor_does_not_match(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old = _make_note(clone, 1, title="Falcon", body="falcon")
    unrel = _make_note(clone, 2, title="Notes", body="falcon")
    new = _make_note(clone, 3, title="Completely different", body="ostrich")
    commands.supersede_note(clone, old.id[:8], new.id[:8], "switched")

    out = commands.search_notes(clone, "falcon", commands.SearchOptions(limit=5)).text
    ids = [line[:13] for line in out.splitlines() if line.startswith("019a")]
    assert ids == [old.id[:13], unrel.id[:13]]
    assert f"(superseded by {new.id[:13]})" in out


def test_concurrent_cycle_terminates_in_get_and_search(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(
        clone,
        1,
        title="Cycle A",
        body="quasar",
        superseded_by="019a0002-0000-7000-8000-000000000002",
        supersede_reason="r1",
    )
    b = _make_note(
        clone, 2, title="Cycle B", body="quasar", superseded_by=a.id, supersede_reason="r2"
    )
    got = commands.get_note(clone, a.id[:8]).text
    assert "current: unknown (supersession cycle; run ./aoast check)" in got

    out = commands.search_notes(clone, "quasar", commands.SearchOptions(limit=5)).text
    ids = [line[:13] for line in out.splitlines() if line.startswith("019a")]
    assert len(ids) == 2
    assert set(ids) == {a.id[:13], b.id[:13]}


def test_check_unavailable_successors_and_clean_repo(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    now = datetime(2026, 12, 3, 13, 0, 0, tzinfo=UTC)
    t_ok = _make_note(clone, 10, title="Valid target", body="ok")
    s_ok = _make_note(
        clone, 1, title="Clean", body="c", superseded_by=t_ok.id, supersede_reason="r"
    )
    assert "No problems." in maintain.check_repository(clone, now).text
    assert s_ok.id != t_ok.id

    t_arch = _make_note(clone, 2, title="Arch target", body="a")
    s_arch = _make_note(
        clone, 3, title="S arch", body="b", superseded_by=t_arch.id, supersede_reason="r"
    )
    repo.move_note(clone, t_arch.id, archive=True)

    t_exp = _make_note(clone, 4, title="Exp target", body="e", expiry=now - timedelta(hours=1))
    s_exp = _make_note(
        clone, 5, title="S exp", body="b", superseded_by=t_exp.id, supersede_reason="r"
    )

    t_bad = _make_note(clone, 6, title="Bad target", body="b")
    (clone / "memory" / f"{t_bad.id}.md").write_text("not valid front matter", encoding="utf-8")
    s_bad = _make_note(
        clone, 7, title="S bad", body="b", superseded_by=t_bad.id, supersede_reason="r"
    )

    missing_id = "019a0099-0000-7000-8000-000000000099"
    s_miss = _make_note(
        clone, 8, title="S miss", body="b", superseded_by=missing_id, supersede_reason="r"
    )

    report = maintain.check_repository(clone, now).text
    assert f"unavailable successor {s_arch.id[:13]} -> {t_arch.id[:13]} (archived)" in report
    assert f"unavailable successor {s_exp.id[:13]} -> {t_exp.id[:13]} (expired)" in report
    assert f"unavailable successor {s_bad.id[:13]} -> {t_bad.id[:13]} (unreadable)" in report
    assert f"unavailable successor {s_miss.id[:13]} -> {missing_id[:13]} (no such note)" in report


def test_check_supersede_cycle_reports_cycle_and_lead_in(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    now = datetime(2026, 12, 3, 13, 0, 0, tzinfo=UTC)
    id_a = "019a0001-0000-7000-8000-000000000001"
    id_b = "019a0002-0000-7000-8000-000000000002"
    _make_note(clone, 1, title="A", body="a", superseded_by=id_b, supersede_reason="r")
    _make_note(clone, 2, title="B", body="b", superseded_by=id_a, supersede_reason="r")
    _make_note(clone, 3, title="C", body="c", superseded_by=id_a, supersede_reason="r")

    report = maintain.check_repository(clone, now).text
    assert f"supersede cycle at {id_a[:13]}" in report
    assert f"supersede cycle at {id_b[:13]}" in report
    assert "supersede cycle at 019a0003-0000" in report


def test_cli_supersede_and_guide(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="CLI Old", body="body a")
    b = _make_note(clone, 2, title="CLI New", body="body b")
    assert cli.main([], root=clone) == 0
    guide_out = capsys.readouterr().out
    assert "supersede <old> <new> --reason" in guide_out

    assert cli.main(["supersede", a.id[:8], b.id[:8], "--reason", "cli reason"], root=clone) == 0
    out = capsys.readouterr().out
    assert f"Superseded {a.id[:13]} by {b.id[:13]}: CLI Old" in out
    assert f"Next: ./aoast get {b.id[:13]}" in out


def test_search_case_d_only_old_matches(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old = _make_note(clone, 1, title="Obsidian", body="obsidian decision")
    new = _make_note(clone, 2, title="Quartz", body="quartz choice")
    commands.supersede_note(clone, old.id[:8], new.id[:8], "moved to quartz")

    out = commands.search_notes(clone, "obsidian", commands.SearchOptions(limit=5)).text
    hit_lines = [line for line in out.splitlines() if line.startswith("019a")]
    assert [line[:13] for line in hit_lines] == [old.id[:13]]
    assert f"(superseded by {new.id[:13]})" in hit_lines[0]


def test_search_with_expired_successor(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    exp = _make_note(
        clone,
        1,
        title="Expired",
        body="basalt",
        expiry=timeutil.utcnow() - timedelta(days=1),
    )
    old = _make_note(
        clone,
        2,
        title="Basalt",
        body="basalt basalt",
        superseded_by=exp.id,
        supersede_reason="expired target",
    )
    unrel = _make_note(clone, 3, title="Other", body="basalt")

    default_out = commands.search_notes(clone, "basalt", commands.SearchOptions(limit=5)).text
    default_ids = [line[:13] for line in default_out.splitlines() if line.startswith("019a")]
    assert default_ids == [old.id[:13], unrel.id[:13]]
    assert f"(superseded by {exp.id[:13]})" in default_out

    expired_out = commands.search_notes(
        clone, "basalt", commands.SearchOptions(limit=5, include_expired=True)
    ).text
    expired_ids = [line[:13] for line in expired_out.splitlines() if line.startswith("019a")]
    assert expired_ids == [exp.id[:13], old.id[:13], unrel.id[:13]]


def test_partial_search_excludes_filtered_or_expired_successor(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old = _make_note(clone, 1, title="Granite", body="granite feldspar", tags=("keep",))
    new = _make_note(clone, 2, title="Granite", body="granite feldspar", tags=("other",))
    unrel = _make_note(clone, 3, title="Other", body="granite feldspar", tags=("keep",))
    commands.supersede_note(clone, old.id[:8], new.id[:8], "retagged")

    tag_out = commands.search_notes(
        clone, "granite feldspar quartz", commands.SearchOptions(limit=5, tag="keep")
    ).text
    tag_ids = [line[:13] for line in tag_out.splitlines() if line.startswith("019a")]
    assert tag_ids == [old.id[:13], unrel.id[:13]]

    exp = _make_note(
        clone,
        4,
        title="Marble",
        body="marble slate",
        expiry=timeutil.utcnow() - timedelta(days=1),
    )
    old_exp = _make_note(
        clone,
        5,
        title="Marble",
        body="marble slate",
        superseded_by=exp.id,
        supersede_reason="expired",
    )
    exp_default = commands.search_notes(
        clone, "marble slate mica", commands.SearchOptions(limit=5)
    ).text
    exp_default_ids = [line[:13] for line in exp_default.splitlines() if line.startswith("019a")]
    assert exp_default_ids == [old_exp.id[:13]]

    exp_incl = commands.search_notes(
        clone, "marble slate mica", commands.SearchOptions(limit=5, include_expired=True)
    ).text
    exp_incl_ids = [line[:13] for line in exp_incl.splitlines() if line.startswith("019a")]
    assert exp_incl_ids == [exp.id[:13], old_exp.id[:13]]


@pytest.mark.parametrize(
    "specs",
    [
        (("Topaz", "topaz topaz"), ("Topaz", "topaz"), ("Choice", "topaz")),
        (("Topaz", "topaz topaz"), ("Other", "topaz"), ("Topaz", "topaz")),
        (("Other", "topaz"), ("Other", "topaz"), ("Topaz", "topaz topaz")),
    ],
)
def test_search_merging_two_old_notes_share_one_successor(
    tmp_path: Path, specs: tuple[tuple[str, str], ...]
) -> None:
    clone = init_clone(tmp_path / "clone")
    a, b, c = (
        _make_note(clone, number, title=title, body=body)
        for number, (title, body) in enumerate(specs, start=1)
    )
    commands.supersede_note(clone, a.id[:8], c.id[:8], "merged a")
    commands.supersede_note(clone, b.id[:8], c.id[:8], "merged b")

    out = commands.search_notes(clone, "topaz", commands.SearchOptions(limit=5)).text
    ids = [line[:13] for line in out.splitlines() if line.startswith("019a")]
    assert len(ids) == 3
    assert ids[0] == c.id[:13]
    assert set(ids) == {c.id[:13], a.id[:13], b.id[:13]}

    out_2 = commands.search_notes(clone, "topaz", commands.SearchOptions(limit=2)).text
    ids_2 = [line[:13] for line in out_2.splitlines() if line.startswith("019a")]
    assert len(ids_2) == 2
    assert ids_2[0] == c.id[:13]
    assert len(set(ids_2)) == 2


@pytest.mark.parametrize("kind", ["archived", "unreadable", "no_such_note", "cycle"])
def test_check_next_lines_for_each_single_problem(tmp_path: Path, kind: str) -> None:
    clone = init_clone(tmp_path / kind)
    now = datetime(2026, 12, 3, 13, 0, 0, tzinfo=UTC)
    if kind == "archived":
        t = _make_note(clone, 2, title="Arch", body="a")
        _make_note(clone, 1, title="S", body="b", superseded_by=t.id, supersede_reason="r")
        repo.move_note(clone, t.id, archive=True)
        expected_next = f"Next: ./aoast unarchive {t.id[:13]}"
    elif kind == "unreadable":
        t = _make_note(clone, 2, title="Bad", body="b")
        (clone / "memory" / f"{t.id}.md").write_text("not valid front matter", encoding="utf-8")
        _make_note(clone, 1, title="S", body="b", superseded_by=t.id, supersede_reason="r")
        expected_next = f"Next: ./aoast get {t.id[:13]}"
    elif kind == "no_such_note":
        missing_id = "019a0099-0000-7000-8000-000000000099"
        s = _make_note(
            clone, 1, title="S", body="b", superseded_by=missing_id, supersede_reason="r"
        )
        expected_next = f"Next: ./aoast get {s.id[:13]}"
    else:
        id_a = "019a0001-0000-7000-8000-000000000001"
        id_b = "019a0002-0000-7000-8000-000000000002"
        _make_note(clone, 1, title="A", body="a", superseded_by=id_b, supersede_reason="r")
        _make_note(clone, 2, title="B", body="b", superseded_by=id_a, supersede_reason="r")
        expected_next = f"Next: ./aoast get {id_a[:13]}"

    report = maintain.check_repository(clone, now).text
    assert expected_next in report.splitlines()


def test_check_expired_successor_next_cmd() -> None:
    id_s = "019a0001-0000-7000-8000-000000000001"
    id_t = "019a0002-0000-7000-8000-000000000002"
    s = index.CheckNote(id=id_s, title="S", expiry=None, superseded_by=id_t)
    t = index.CheckNote(id=id_t, title="Exp", expiry="2026-12-03T12:00:00Z", superseded_by=None)
    ctx = maintain._SuccessorContext(
        indexed_by_id={id_s: s, id_t: t},
        listed_set={id_s, id_t},
        archived_only=set(),
        cutoff="2026-12-03T13:00:00Z",
    )
    prob = maintain._unavailable_successor_problem(s, ctx, (id_s, id_t))
    assert prob is not None
    assert prob.next_cmd == f"./aoast get {id_s[:13]}"


def test_supersede_bumps_updated_and_recent_order(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old_stamp = datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC)
    a = _make_note(clone, 1, title="Old A", body="body a", updated=old_stamp)
    b = _make_note(clone, 2, title="New B", body="body b")
    _make_note(clone, 3, title="Unrelated C", body="body c")

    commands.supersede_note(clone, a.id[:8], b.id[:8], "bumped")
    reloaded = repo.load_note(clone, a.id)
    assert reloaded.updated > old_stamp
    assert reloaded.updated.microsecond == 0

    recent_out = commands.recent_notes(clone, limit=5).text
    recent_ids = [line[:13] for line in recent_out.splitlines() if line.startswith("019a")]
    assert recent_ids[0] == a.id[:13]
