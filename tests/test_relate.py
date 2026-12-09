"""Tests for typed note relations (commands, get, check, cli)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from helpers import init_clone
import pytest

from aoast import cli, commands, maintain, notes, relations, repo, timeutil
from aoast.errors import AoastError


def _make_note(clone: Path, seq: int, **fields: Any) -> notes.Note:
    stamp = fields.pop("updated", None) or datetime(2026, 12, 3, 12, 0, seq, tzinfo=UTC)
    nid = f"019a{seq:04x}-0000-7000-8000-{seq:012x}"
    note = notes.Note(
        id=nid,
        title=fields.pop("title", f"Title {seq}"),
        tags=fields.pop("tags", ()),
        created=fields.pop("created", stamp),
        updated=stamp,
        expiry=fields.pop("expiry", None),
        body=fields.pop("body", f"body {seq}"),
        superseded_by=fields.pop("superseded_by", None),
        supersede_reason=fields.pop("supersede_reason", None),
        relations=fields.pop("relations", ()),
    )
    repo.write_note_file(clone, note)
    return note


def _relate(
    clone: Path,
    from_prefix: str,
    to_prefix: str,
    kind: str = "related",
) -> commands.StoreResult:
    return relations.relate_notes(
        clone, relations.RelateRequest(from_prefix=from_prefix, to_prefix=to_prefix, kind=kind)
    )


@pytest.mark.parametrize(
    ("kind", "why", "incoming_label"),
    [
        ("rationale", "explains it", "rationale for"),
        ("evidence", "measured 3 ms", "evidence for"),
        ("related", None, "related"),
    ],
)
def test_relate_happy_path_per_kind(
    tmp_path: Path, kind: str, why: str | None, incoming_label: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    old_stamp = datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC)
    src = _make_note(clone, 1, title="Source", tags=("arch",), updated=old_stamp)
    tgt = _make_note(clone, 2, title="Target")
    tgt_before = (clone / "memory" / f"{tgt.id}.md").read_text(encoding="utf-8")

    res = relations.relate_notes(clone, relations.RelateRequest(src.id[:8], tgt.id[:8], kind, why))
    assert res.short == src.id[:13]
    assert res.target_short == tgt.id[:13]
    assert res.written == (src.id,)
    assert res.replaced is False
    assert (clone / "memory" / f"{tgt.id}.md").read_text(encoding="utf-8") == tgt_before

    reloaded = repo.load_note(clone, src.id)
    assert reloaded.updated > old_stamp
    assert reloaded.updated.microsecond == 0
    assert (reloaded.title, reloaded.tags, reloaded.body, reloaded.created) == (
        src.title,
        src.tags,
        src.body,
        src.created,
    )
    assert reloaded.relations == (notes.Relation(kind=kind, target=tgt.id, why=why),)
    raw = (clone / "memory" / f"{src.id}.md").read_text(encoding="utf-8")
    expected_item = f"  - {kind} {tgt.id}" + (f" - {why}" if why else "")
    assert f"relations:\n{expected_item}\n---" in raw

    src_out = commands.get_note(clone, src.id[:8]).text
    expected_out = f"{kind}: {tgt.id[:13]} Target" + (f" - {why}" if why else "")
    assert expected_out in src_out.splitlines()

    tgt_out = commands.get_note(clone, tgt.id[:8]).text
    expected_in = f"{incoming_label}: {src.id[:13]} Source" + (f" - {why}" if why else "")
    assert expected_in in tgt_out.splitlines()


def test_relate_replace_in_place_and_20_cap(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    src = _make_note(clone, 1, title="Hub")
    targets = [_make_note(clone, i + 2, title=f"T{i}") for i in range(21)]
    for tgt in targets[:20]:
        _relate(clone, src.id[:8], tgt.id[:8])

    res = relations.relate_notes(
        clone, relations.RelateRequest(src.id[:8], targets[1].id[:8], "evidence", "updated why")
    )
    assert res.replaced is True
    assert res.written == (src.id,)
    reloaded = repo.load_note(clone, src.id)
    assert len(reloaded.relations) == 20
    assert reloaded.relations[1] == notes.Relation("evidence", targets[1].id, "updated why")

    with pytest.raises(AoastError) as exc_info:
        _relate(clone, src.id[:8], targets[20].id[:8])
    assert (
        str(exc_info.value)
        == f"{src.id[:13]} already has 20 relations; run ./aoast unrelate {src.id[:13]} <target> to remove one"
    )


def test_relate_no_ops_write_nothing(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="A")
    b = _make_note(clone, 2, title="B")
    relations.relate_notes(clone, relations.RelateRequest(a.id[:8], b.id[:8], "related", "same"))
    a_path = clone / "memory" / f"{a.id}.md"
    b_path = clone / "memory" / f"{b.id}.md"
    a_bytes = a_path.read_bytes()
    b_bytes = b_path.read_bytes()
    a_mtime = a_path.stat().st_mtime_ns
    b_mtime = b_path.stat().st_mtime_ns

    # Identical relation again -> no-op
    res1 = relations.relate_notes(
        clone, relations.RelateRequest(a.id[:8], b.id[:8], "related", "same")
    )
    assert res1.written == ()
    assert a_path.read_bytes() == a_bytes
    assert a_path.stat().st_mtime_ns == a_mtime

    # Symmetric related from other side without --why -> no-op
    res2 = _relate(clone, b.id[:8], a.id[:8])
    assert res2.written == ()
    assert b_path.read_bytes() == b_bytes
    assert b_path.stat().st_mtime_ns == b_mtime

    # Symmetric related from other side with equal --why -> no-op
    res3 = relations.relate_notes(
        clone, relations.RelateRequest(b.id[:8], a.id[:8], "related", "same")
    )
    assert res3.written == ()
    assert b_path.read_bytes() == b_bytes


def test_relate_rejections_full_messages(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="A")
    b = _make_note(clone, 2, title="B")
    arch = _make_note(clone, 3, title="Arch")
    repo.move_note(clone, arch.id, archive=True)
    bad = _make_note(clone, 4, title="Bad")
    (clone / "memory" / f"{bad.id}.md").write_text("not valid front matter", encoding="utf-8")

    with pytest.raises(AoastError) as e1:
        _relate(clone, a.id[:8], b.id[:8], "causes")
    assert str(e1.value) == "relation kind must be one of rationale, evidence, related"

    with pytest.raises(AoastError) as e2:
        relations.relate_notes(clone, relations.RelateRequest(a.id[:8], b.id[:8], "related", "  "))
    assert str(e2.value) == "explanation must not be empty"

    with pytest.raises(AoastError) as e3:
        _relate(clone, a.id[:8], a.id[:8])
    assert str(e3.value) == "a note cannot be related to itself"

    with pytest.raises(AoastError) as e4:
        _relate(clone, arch.id[:8], b.id[:8])
    assert (
        str(e4.value) == f"{arch.id[:13]} is archived; run ./aoast unarchive {arch.id[:13]} first"
    )

    with pytest.raises(AoastError) as e5:
        _relate(clone, a.id[:8], arch.id[:8])
    assert (
        str(e5.value) == f"{arch.id[:13]} is archived; run ./aoast unarchive {arch.id[:13]} first"
    )

    with pytest.raises(AoastError) as e6:
        _relate(clone, a.id[:8], bad.id[:8])
    assert str(e6.value) == f"{bad.id[:13]} is unreadable; run ./aoast check"

    relations.relate_notes(clone, relations.RelateRequest(a.id[:8], b.id[:8], "related", "first"))
    with pytest.raises(AoastError) as e7:
        relations.relate_notes(
            clone, relations.RelateRequest(b.id[:8], a.id[:8], "related", "second")
        )
    assert (
        str(e7.value)
        == f"{b.id[:13]} and {a.id[:13]} are already related (stored on {a.id[:13]}); "
        f'to change the explanation run ./aoast relate {a.id[:13]} {b.id[:13]} --kind related --why "second"'
    )


def test_unrelate_directional_symmetric_and_duplicate(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="A", tags=("keep",), body="body A")
    b = _make_note(clone, 2, title="B", tags=("keep-b",), body="body B")

    # Directional removal drops relations: block when last
    relations.relate_notes(
        clone, relations.RelateRequest(a.id[:8], b.id[:8], "rationale", "because")
    )
    res = relations.unrelate_notes(clone, a.id[:8], b.id[:8])
    assert res.written == (a.id,)
    assert "relations:" not in (clone / "memory" / f"{a.id}.md").read_text(encoding="utf-8")
    reloaded_a = repo.load_note(clone, a.id)
    assert (reloaded_a.title, reloaded_a.tags, reloaded_a.body) == (a.title, a.tags, a.body)

    # Related removed from either side
    _relate(clone, a.id[:8], b.id[:8])
    res_other = relations.unrelate_notes(clone, b.id[:8], a.id[:8])
    assert res_other.written == (a.id,)
    assert repo.load_note(clone, a.id).relations == ()

    # Duplicate related pair removed from both notes in one call
    repo.write_note_file(
        clone,
        notes.Note(
            id=a.id,
            title=a.title,
            tags=a.tags,
            created=a.created,
            updated=a.updated,
            expiry=None,
            body=a.body,
            relations=(notes.Relation("related", b.id),),
        ),
    )
    repo.write_note_file(
        clone,
        notes.Note(
            id=b.id,
            title=b.title,
            tags=b.tags,
            created=b.created,
            updated=b.updated,
            expiry=None,
            body=b.body,
            relations=(notes.Relation("related", a.id),),
        ),
    )
    res_both = relations.unrelate_notes(clone, a.id[:8], b.id[:8])
    assert res_both.written == (a.id, b.id)
    reloaded_a2 = repo.load_note(clone, a.id)
    reloaded_b2 = repo.load_note(clone, b.id)
    assert reloaded_a2.relations == ()
    assert reloaded_b2.relations == ()
    assert (reloaded_a2.title, reloaded_a2.tags, reloaded_a2.body) == (a.title, a.tags, a.body)
    assert (reloaded_b2.title, reloaded_b2.tags, reloaded_b2.body) == (b.title, b.tags, b.body)


def test_unrelate_dangling_no_relation_and_archived(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="A")
    c = _make_note(clone, 3, title="C")
    missing_id = "019a0099-0000-7000-8000-000000000099"

    repo.write_note_file(
        clone,
        notes.Note(
            id=a.id,
            title=a.title,
            tags=(),
            created=a.created,
            updated=a.updated,
            expiry=None,
            body=a.body,
            relations=(notes.Relation("evidence", missing_id),),
        ),
    )
    res_dang = relations.unrelate_notes(clone, a.id[:8], missing_id[:13])
    assert res_dang.written == (a.id,)
    assert res_dang.target_short == missing_id[:13]

    with pytest.raises(AoastError) as e_none:
        relations.unrelate_notes(clone, a.id[:8], c.id[:8])
    assert str(e_none.value) == f"no relation between {a.id[:13]} and {c.id[:13]}"

    _relate(clone, a.id[:8], c.id[:8])
    repo.move_note(clone, a.id, archive=True)
    with pytest.raises(AoastError) as e_arch:
        relations.unrelate_notes(clone, c.id[:8], a.id[:8])
    assert str(e_arch.value) == f"{a.id[:13]} is archived; run ./aoast unarchive {a.id[:13]} first"
    assert len(repo.load_note(clone, a.id).relations) == 1


@pytest.mark.parametrize("cmd_name", ["edit", "supersede", "relate", "unrelate"])
def test_commands_preserve_other_fields(tmp_path: Path, cmd_name: str) -> None:
    clone = init_clone(tmp_path / "clone")
    succ = _make_note(clone, 10, title="Successor")
    rel_t1 = _make_note(clone, 11, title="Rel 1")
    rel_t2 = _make_note(clone, 12, title="Rel 2")
    n = _make_note(
        clone,
        1,
        title="Original",
        superseded_by=succ.id,
        supersede_reason="old reason",
        relations=(notes.Relation("rationale", rel_t1.id, "why 1"),),
    )
    if cmd_name == "edit":
        commands.edit_note(clone, n.id[:8], commands.EditRequest(title="Edited"))
        reloaded = repo.load_note(clone, n.id)
        assert reloaded.superseded_by == succ.id
        assert reloaded.relations == (notes.Relation("rationale", rel_t1.id, "why 1"),)
    elif cmd_name == "supersede":
        n_plain = _make_note(
            clone,
            2,
            title="Plain",
            relations=(notes.Relation("rationale", rel_t1.id, "why 1"),),
        )
        succ2 = _make_note(clone, 13, title="Successor 2")
        commands.supersede_note(clone, n_plain.id[:8], succ2.id[:8], "newer")
        reloaded = repo.load_note(clone, n_plain.id)
        assert reloaded.superseded_by == succ2.id
        assert reloaded.relations == (notes.Relation("rationale", rel_t1.id, "why 1"),)
    elif cmd_name == "relate":
        _relate(clone, n.id[:8], rel_t2.id[:8], "evidence")
        reloaded = repo.load_note(clone, n.id)
        assert reloaded.superseded_by == succ.id
        assert reloaded.supersede_reason == "old reason"
        assert len(reloaded.relations) == 2
    else:
        relations.unrelate_notes(clone, n.id[:8], rel_t1.id[:8])
        reloaded = repo.load_note(clone, n.id)
        assert reloaded.superseded_by == succ.id
        assert reloaded.supersede_reason == "old reason"
        assert reloaded.relations == ()


def test_get_relations_suffixes_order_and_rebuild(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    past = timeutil.utcnow() - timedelta(days=1)
    exp = _make_note(clone, 2, title="Expired", expiry=past)
    arch = _make_note(clone, 3, title="Archived")
    repo.move_note(clone, arch.id, archive=True)
    unr = _make_note(clone, 4, title="Unreadable")
    (clone / "memory" / f"{unr.id}.md").write_text("bad", encoding="utf-8")
    missing_id = "019a0099-0000-7000-8000-000000000099"
    pred = _make_note(clone, 5, title="Pred")
    other = _make_note(clone, 6, title="Other")

    main = _make_note(
        clone,
        1,
        title="Main",
        body=f"See [[{other.id[:8]}]]",
        relations=(
            notes.Relation("rationale", exp.id, "exp why"),
            notes.Relation("evidence", arch.id, "arch why"),
            notes.Relation("related", unr.id, "unr why"),
            notes.Relation("related", missing_id, "miss why"),
            notes.Relation("rationale", other.id, "dir why"),
        ),
    )
    repo.write_note_file(
        clone,
        notes.Note(
            id=pred.id,
            title=pred.title,
            tags=(),
            created=pred.created,
            updated=pred.updated,
            expiry=None,
            body=pred.body,
            superseded_by=main.id,
            supersede_reason="replaced",
        ),
    )
    relations.relate_notes(
        clone, relations.RelateRequest(other.id[:8], main.id[:8], "related", "back")
    )

    out_lines = commands.get_note(clone, main.id[:8]).text.splitlines()
    sup_idx = next(i for i, line in enumerate(out_lines) if line.startswith("supersedes: "))
    out_idx = next(i for i, line in enumerate(out_lines) if line.startswith("rationale: "))
    in_idx = next(
        i for i, line in enumerate(out_lines) if line.startswith("related: ") and "back" in line
    )
    link_idx = next(i for i, line in enumerate(out_lines) if line.startswith("links: "))
    assert sup_idx < out_idx < in_idx < link_idx

    assert f"rationale: {exp.id[:13]} Expired (expired) - exp why" in out_lines
    assert f"evidence: {arch.id[:13]} Archived (archived) - arch why" in out_lines
    assert f"related: {unr.id[:13]} unknown (unreadable) - unr why" in out_lines
    assert f"related: {missing_id[:13]} unknown (not found) - miss why" in out_lines
    assert f"rationale: {other.id[:13]} Other - dir why" in out_lines
    assert f"related: {other.id[:13]} Other - back" in out_lines

    for p in (clone / ".aoast").glob("index.db*"):
        p.unlink()
    assert commands.get_note(clone, main.id[:8]).text.splitlines() == out_lines


def test_get_relations_incoming_cap_and_duplicate_omission(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    main = _make_note(clone, 1, title="Main")
    dup_rel = _make_note(clone, 2, title="DupRel")
    _relate(clone, main.id[:8], dup_rel.id[:8])
    repo.write_note_file(
        clone,
        notes.Note(
            id=dup_rel.id,
            title=dup_rel.title,
            tags=(),
            created=dup_rel.created,
            updated=dup_rel.updated,
            expiry=None,
            body=dup_rel.body,
            relations=(notes.Relation("related", main.id),),
        ),
    )
    for i in range(12):
        inc = _make_note(clone, 20 + i, title=f"Inc {i}")
        _relate(clone, inc.id[:8], main.id[:8], "evidence")

    out_lines = commands.get_note(clone, main.id[:8]).text.splitlines()
    assert out_lines.count(f"related: {dup_rel.id[:13]} DupRel") == 1
    assert "incoming relations: and 2 more" in out_lines
    assert len([line for line in out_lines if line.startswith("evidence for: ")]) == 10
    dup_lines = commands.get_note(clone, dup_rel.id[:8]).text.splitlines()
    assert dup_lines.count(f"related: {main.id[:13]} Main") == 1


@pytest.mark.parametrize(
    ("case", "expected_line", "expected_next"),
    [
        (
            "archived",
            "broken relation {src} -> rationale {tgt} (archived)",
            "./aoast unarchive {tgt}",
        ),
        ("unreadable", "broken relation {src} -> evidence {tgt} (unreadable)", "./aoast get {tgt}"),
        (
            "missing",
            "broken relation {src} -> related {tgt} (no such note)",
            "./aoast unrelate {src} {tgt}",
        ),
    ],
)
def test_check_broken_relations_and_unrelate_fix(
    tmp_path: Path, case: str, expected_line: str, expected_next: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = timeutil.utcnow()
    src = _make_note(clone, 1, title="Src")
    if case == "archived":
        tgt = _make_note(clone, 2, title="Tgt")
        _relate(clone, src.id[:8], tgt.id[:8], "rationale")
        repo.move_note(clone, tgt.id, archive=True)
        tgt_id = tgt.id
    elif case == "unreadable":
        tgt = _make_note(clone, 2, title="Tgt")
        _relate(clone, src.id[:8], tgt.id[:8], "evidence")
        (clone / "memory" / f"{tgt.id}.md").write_text("corrupt", encoding="utf-8")
        tgt_id = tgt.id
    else:
        tgt_id = "019a0099-0000-7000-8000-000000000099"
        repo.write_note_file(
            clone,
            notes.Note(
                id=src.id,
                title=src.title,
                tags=(),
                created=src.created,
                updated=src.updated,
                expiry=None,
                body=src.body,
                relations=(notes.Relation("related", tgt_id),),
            ),
        )

    report = maintain.check_repository(clone, now).text.splitlines()
    exp_line = expected_line.format(src=src.id[:13], tgt=tgt_id[:13])
    exp_nxt = f"Next: {expected_next.format(src=src.id[:13], tgt=tgt_id)}"
    assert exp_line in report
    assert exp_nxt in report

    if case == "missing":
        relations.unrelate_notes(clone, src.id[:13], tgt_id)
        clean_report = maintain.check_repository(clone, now).text.splitlines()
        assert "No problems." in clean_report


def test_check_broken_relation_next_disambiguates_shared_13_char_prefix(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    now = timeutil.utcnow()
    src_id = "01a25ab7-7d9c-7000-8000-000000000001"
    tgt1 = "019ae4f1-2345-7abc-8def-0123456789ab"
    tgt2 = "019ae4f1-2345-7abc-8def-0123456789ac"
    repo.write_note_file(
        clone,
        notes.Note(
            id=src_id,
            title="Src",
            tags=(),
            created=now,
            updated=now,
            expiry=None,
            body="body",
            relations=(notes.Relation("related", tgt1), notes.Relation("evidence", tgt2)),
        ),
    )

    for _ in range(2):
        report = maintain.check_repository(clone, now).text.splitlines()
        next_line = next(line for line in report if line.startswith("Next: "))
        assert next_line.startswith(
            f"Next: ./aoast unrelate {src_id[:13]} 019ae4f1-2345-7abc-8def-"
        )
        argv = next_line.removeprefix("Next: ./aoast ").split()
        assert cli.main(argv, root=clone) == 0

    assert repo.load_note(clone, src_id).relations == ()
    assert "No problems." in maintain.check_repository(clone, now).text.splitlines()


def test_check_tolerates_expired_target_and_duplicate_related_pair(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    now = timeutil.utcnow()
    exp = _make_note(clone, 1, title="Exp", expiry=now + timedelta(days=5))
    a = _make_note(clone, 2, title="A")
    b = _make_note(clone, 3, title="B")
    _relate(clone, a.id[:8], exp.id[:8], "rationale")
    repo.write_note_file(
        clone,
        notes.Note(
            id=a.id,
            title=a.title,
            tags=(),
            created=a.created,
            updated=a.updated,
            expiry=None,
            body=a.body,
            relations=(
                notes.Relation("rationale", exp.id),
                notes.Relation("related", b.id),
            ),
        ),
    )
    repo.write_note_file(
        clone,
        notes.Note(
            id=b.id,
            title=b.title,
            tags=(),
            created=b.created,
            updated=b.updated,
            expiry=None,
            body=b.body,
            relations=(notes.Relation("related", a.id),),
        ),
    )
    # Advance now past exp's expiry; exp itself would be reported as expired,
    # so test with future expiry for expired check? Wait: expired target is not a broken relation!
    # Check that no "broken relation" appears even when exp is expired:
    report = maintain.check_repository(clone, now + timedelta(days=10)).text
    assert "broken relation" not in report

    # Without expired note, clean repository reports No problems.
    relations.unrelate_notes(clone, a.id[:8], exp.id[:8])
    clean_report = maintain.check_repository(clone, now).text
    assert "No problems." in clean_report


def test_cli_relate_and_unrelate_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = init_clone(tmp_path / "clone")
    a = _make_note(clone, 1, title="Alpha")
    b = _make_note(clone, 2, title="Beta")

    assert (
        cli.main(["relate", a.id[:8], b.id[:8], "--kind", "rationale", "--why", "w"], root=clone)
        == 0
    )
    out1 = capsys.readouterr().out
    assert (
        out1
        == f"Related {a.id[:13]} -> {b.id[:13]} (rationale): Alpha\nNext: ./aoast get {a.id[:13]}\n"
    )

    assert cli.main(["relate", a.id[:8], b.id[:8], "--kind", "evidence"], root=clone) == 0
    out2 = capsys.readouterr().out
    assert (
        out2
        == f"Updated {a.id[:13]} -> {b.id[:13]} (evidence): Alpha\nNext: ./aoast get {a.id[:13]}\n"
    )

    assert cli.main(["relate", a.id[:8], b.id[:8], "--kind", "evidence"], root=clone) == 0
    out3 = capsys.readouterr().out
    assert out3 == f"Already related: {a.id[:13]} and {b.id[:13]}\nNext: ./aoast get {a.id[:13]}\n"

    assert cli.main(["unrelate", a.id[:8], b.id[:8]], root=clone) == 0
    out4 = capsys.readouterr().out
    assert out4 == f"Unrelated {a.id[:13]} and {b.id[:13]}\nNext: ./aoast get {a.id[:13]}\n"
