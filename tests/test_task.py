"""Unit and integration tests for spec 9 task tracker."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import io
import os
from pathlib import Path
import sqlite3
import time

from helpers import init_clone

from aoast import cli, commands, index, maintain, notes, relations, repo, tasks
from aoast.errors import AoastError
import pytest

_NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
_TAG_WORK = ("work",)


def _write_task_with_id(clone: Path, note_id: str, title: str, status: str) -> notes.Note:
    note = notes.Note(
        id=note_id,
        title=title,
        tags=_TAG_WORK,
        created=_NOW,
        updated=_NOW,
        expiry=None,
        body=title,
        status=status,
    )
    repo.write_note_file(clone, note)
    return note


def test_add_task_defaults_and_validation(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    r1 = tasks.add_task(clone, "Write docs", ["docs", "mvp"], None)
    assert r1.note.status == "planned"
    assert r1.note.tags == ("docs", "mvp")
    assert r1.note.body == "Write docs"

    r2 = tasks.add_task(clone, "Whitespace body", (), "   \n\t ")
    assert r2.note.body == "Whitespace body"

    r3 = tasks.add_task(clone, "Explicit body", (), "details here")
    assert r3.note.body == "details here"

    with pytest.raises(AoastError, match="title must not be empty"):
        tasks.add_task(clone, "   ", (), None)
    with pytest.raises(AoastError, match="invalid tag"):
        tasks.add_task(clone, "Bad tag", ["BAD"], None)


def test_change_status_allowed_transitions_and_preserved_fields(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    target = commands.store_note(clone, commands.NewNote("Design", (), "rationale body"))
    added = tasks.add_task(clone, "Ship feature", ["cli"], "ship it")
    relations.relate_notes(
        clone, relations.RelateRequest(added.short, target.short, kind="rationale", why="needed")
    )
    before = repo.load_note(clone, added.note.id)

    time.sleep(1.05)
    started = tasks.change_status(clone, added.short, "start")
    assert started.written == (added.note.id,)
    assert started.note.status == "in-progress"
    assert started.note.updated > before.updated
    assert started.note.title == before.title
    assert started.note.tags == before.tags
    assert started.note.body == before.body
    assert started.note.relations == before.relations

    done = tasks.change_status(clone, added.short, "done")
    assert done.note.status == "done"

    reopened = tasks.change_status(clone, added.short, "reopen")
    assert reopened.note.status == "planned"

    done_from_planned = tasks.change_status(clone, added.short, "done")
    assert done_from_planned.note.status == "done"


def test_change_status_reopen_from_in_progress_and_noop(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    added = tasks.add_task(clone, "Task A", (), None)
    note_path = clone / "memory" / f"{added.note.id}.md"

    noop_planned = tasks.change_status(clone, added.short, "reopen")
    assert noop_planned.written == ()
    assert noop_planned.note.status == "planned"

    tasks.change_status(clone, added.short, "start")
    raw_before = note_path.read_bytes()
    stat_before = os.stat(note_path)

    noop_started = tasks.change_status(clone, added.short, "start")
    assert noop_started.written == ()
    assert note_path.read_bytes() == raw_before
    assert os.stat(note_path).st_mtime_ns == stat_before.st_mtime_ns

    reopened = tasks.change_status(clone, added.short, "reopen")
    assert reopened.written == (added.note.id,)
    assert reopened.note.status == "planned"


def test_change_status_noop_done_and_disallowed_errors(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    added = tasks.add_task(clone, "Task B", (), None)
    tasks.change_status(clone, added.short, "done")
    note_path = clone / "memory" / f"{added.note.id}.md"
    raw_before = note_path.read_bytes()
    stat_before = os.stat(note_path)

    noop_done = tasks.change_status(clone, added.short, "done")
    assert noop_done.written == ()
    assert note_path.read_bytes() == raw_before
    assert os.stat(note_path).st_mtime_ns == stat_before.st_mtime_ns

    with pytest.raises(AoastError) as exc_start:
        tasks.change_status(clone, added.short, "start")
    assert str(exc_start.value) == f"{added.short} is done; cannot start"

    plain = commands.store_note(clone, commands.NewNote("Plain Note", (), "body"))
    with pytest.raises(AoastError) as exc_plain:
        tasks.change_status(clone, plain.short, "start")
    assert (
        str(exc_plain.value)
        == f'{plain.short} is not a task; create one with ./aoast task add "Plain Note"'
    )

    commands.archive_note(clone, added.short, archive=True)
    with pytest.raises(AoastError) as exc_arch:
        tasks.change_status(clone, added.short, "reopen")
    assert (
        str(exc_arch.value)
        == f"{added.short} is archived; run ./aoast unarchive {added.short} first"
    )


def test_list_tasks_order_filters_limit_expired_archived_and_empty(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    empty = tasks.list_tasks(clone)
    assert empty.text == 'No tasks.\nNext: ./aoast task add "<title>"\n'

    p_old = "019a0000-0001-7000-8000-000000000001"
    p_new = "019a0000-0002-7000-8000-000000000002"
    ip_old = "019a0000-0003-7000-8000-000000000003"
    done_id = "019a0000-0004-7000-8000-000000000004"
    arch_id = "019a0000-0005-7000-8000-000000000005"
    expired_task = _write_task_with_id(clone, p_old, "Planned old", "planned")
    repo.write_note_file(clone, replace(expired_task, expiry=_NOW - timedelta(days=1)))
    _write_task_with_id(clone, p_new, "Planned new", "planned")
    _write_task_with_id(clone, ip_old, "Active old", "in-progress")
    _write_task_with_id(clone, done_id, "Finished", "done")
    _write_task_with_id(clone, arch_id, "Archived", "planned")
    repo.move_note(clone, arch_id, archive=True)

    open_out = tasks.list_tasks(clone)
    assert open_out.text.splitlines() == [
        f"{ip_old[:13]}  [in-progress]  Active old",
        f"{p_old[:13]}  [planned]  Planned old",
        f"{p_new[:13]}  [planned]  Planned new",
        f"Next: ./aoast get {ip_old[:13]}",
    ]
    all_out = tasks.list_tasks(clone, status="all", limit=2)
    assert all_out.text.splitlines() == [
        f"{ip_old[:13]}  [in-progress]  Active old",
        f"{p_old[:13]}  [planned]  Planned old",
        "and 2 more",
        f"Next: ./aoast get {ip_old[:13]}",
    ]
    assert "Finished" in tasks.list_tasks(clone, status="done").text
    with pytest.raises(AoastError, match="limit must be between 1 and 50"):
        tasks.list_tasks(clone, limit=0)
    with pytest.raises(AoastError, match="limit must be between 1 and 50"):
        tasks.list_tasks(clone, limit=51)


def test_list_tasks_v4_rebuild_and_cache_delete(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    added = tasks.add_task(clone, "Rebuild check", (), None)
    tasks.change_status(clone, added.short, "start")
    baseline = tasks.list_tasks(clone).text

    db_path = clone / index.INDEX_PATH
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 4")
    rebuilt = tasks.list_tasks(clone).text
    assert rebuilt == baseline
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5

    db_path.unlink()
    assert tasks.list_tasks(clone).text == baseline


def test_get_edit_supersede_and_relate_preserve_status(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    rationale = commands.store_note(clone, commands.NewNote("Why", (), "design choice"))
    t1 = tasks.add_task(clone, "Old task", ["ops"], "v1")
    t2 = tasks.add_task(clone, "New task", ["ops"], "v2")
    relations.relate_notes(
        clone, relations.RelateRequest(t1.short, rationale.short, kind="rationale")
    )
    commands.edit_note(clone, t1.short, commands.EditRequest(title="Old task edited"))
    commands.supersede_note(clone, t1.short, t2.short, "replaced")

    loaded_t1 = repo.load_note(clone, t1.note.id)
    assert loaded_t1.status == "planned"
    got_t1 = commands.get_note(clone, t1.short).text
    assert "tags: ops\nstatus: planned\ncreated: " in got_t1
    assert f"rationale: {rationale.short} Why" in got_t1
    assert (
        f"rationale for: {t1.short} Old task edited"
        in commands.get_note(clone, rationale.short).text
    )

    listed = tasks.list_tasks(clone).text
    assert f"{t1.short}  [planned]  Old task edited  (superseded by {t2.short})" in listed


def test_search_recent_chains_backlinks_and_duplicate_titles(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    plain = commands.store_note(clone, commands.NewNote("Plain cobalt", ("a",), "cobalt nickel"))
    t_old = tasks.add_task(clone, "Old cobalt task", ["b"], "cobalt titanium")
    t_new = tasks.add_task(clone, "New cobalt task", ["b"], "cobalt titanium")
    tasks.change_status(clone, t_new.short, "start")
    commands.supersede_note(clone, t_old.short, t_new.short, "newer task")
    linker = commands.store_note(
        clone, commands.NewNote("Linker", (), f"see [[{t_new.short}]] cobalt")
    )
    # Duplicate title triggers _SAME_TITLE_SQL feeder
    dup = tasks.add_task(clone, "New cobalt task", (), "duplicate")
    assert any("already exists" in w for w in dup.warnings)

    search_out = commands.search_notes(clone, "cobalt").text
    assert f"{plain.short}  Plain cobalt  [a]  " in search_out
    assert "(task:" not in [line for line in search_out.splitlines() if plain.short in line][0]
    assert f"{t_new.short}  New cobalt task  [b]  (task: in-progress)  " in search_out
    assert (
        f"{t_old.short}  Old cobalt task  [b]  (task: planned)  (superseded by {t_new.short})"
        in search_out
    )

    recent_out = commands.recent_notes(clone, limit=10).text
    assert f"{t_new.short}  New cobalt task  [b]  (task: in-progress)  " in recent_out
    partial_out = commands.search_notes(clone, "cobalt titanium missingword").text
    assert "(task: in-progress)" in partial_out

    # get_note exercises _BACKLINKS_SQL and _PREDECESSORS_SQL feeders
    got_new = commands.get_note(clone, t_new.short).text
    assert f"supersedes: {t_old.short} Old cobalt task" in got_new
    assert f"linked from: {linker.short} Linker" in got_new


@pytest.mark.parametrize(
    ("bad_fm", "expected_err"),
    [
        ("status: bogus\n", "invalid status 'bogus'"),
        ("status:\n", "invalid status ''"),
        ("status: planned\nstatus: done\n", "duplicate front-matter key 'status'"),
    ],
)
def test_check_reports_unreadable_invalid_status_note(
    tmp_path: Path, bad_fm: str, expected_err: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    bad_id = "019a0000-0099-7000-8000-000000000099"
    (clone / "memory").mkdir(exist_ok=True)
    (clone / "memory" / f"{bad_id}.md").write_text(
        f"---\nid: {bad_id}\ntitle: Bad\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"{bad_fm}---\nbody\n",
        encoding="utf-8",
    )
    out = maintain.check_repository(clone, _NOW)
    assert f"memory/{bad_id}.md: {expected_err}" in out.text


def test_change_status_preserves_expiry_across_transitions(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    exp = datetime(2030, 1, 1, 0, 0, 0, tzinfo=UTC)
    added = tasks.add_task(clone, "Expiring task", (), None)
    repo.write_note_file(clone, replace(added.note, expiry=exp))

    for verb in ("start", "done", "reopen"):
        res = tasks.change_status(clone, added.short, verb)
        assert res.note.expiry == exp
        assert repo.load_note(clone, added.note.id).expiry == exp


def test_list_tasks_default_limit_20_and_exact_boundary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    for idx in range(1, 21):
        _write_task_with_id(
            clone, f"019a0000-{idx:04x}-7000-8000-000000000001", f"T{idx}", "planned"
        )

    exact = tasks.list_tasks(clone).text
    assert len(exact.splitlines()) == 21
    assert "and " not in exact

    _write_task_with_id(clone, "019a0000-0015-7000-8000-000000000001", "T21", "planned")
    over = tasks.list_tasks(clone).text
    assert len(over.splitlines()) == 22
    assert over.splitlines()[-2] == "and 1 more"

    capsys.readouterr()
    assert cli.main(["task", "list"], root=clone) == 0
    assert capsys.readouterr().out == over


def test_search_chain_only_task_successor_shows_status(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    t_succ = tasks.add_task(clone, "Successor", (), "obsidian")
    tasks.change_status(clone, t_succ.short, "start")
    plain_pred = commands.store_note(
        clone,
        commands.NewNote("Predecessor obsidian", (), "obsidian obsidian obsidian"),
    )
    commands.supersede_note(clone, plain_pred.short, t_succ.short, "replaced by task")

    out = commands.search_notes(clone, "obsidian", commands.SearchOptions(limit=1)).text
    assert f"{t_succ.short}  Successor  (task: in-progress)" in out


def test_task_cli_stdin_body_and_list_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    fake_stdin = io.TextIOWrapper(io.BytesIO(b"body from stdin"))
    monkeypatch.setattr("sys.stdin", fake_stdin)
    assert cli.main(["task", "add", "Stdin Task", "--body", "-"], root=clone) == 0
    out = capsys.readouterr().out
    short = out.splitlines()[0].split()[1].rstrip(":")
    note_id = repo.resolve_id(repo.list_note_ids(clone), short)
    assert repo.load_note(clone, note_id).body == "body from stdin"

    bad_id = "019a0000-0098-7000-8000-000000000098"
    (clone / "memory" / f"{bad_id}.md").write_text(
        f"---\nid: {bad_id}\ntitle: Bad\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"status: bogus\n---\nbody\n",
        encoding="utf-8",
    )
    assert cli.main(["task", "list"], root=clone) == 0
    captured = capsys.readouterr()
    assert f"{short}  [planned]  Stdin Task" in captured.out
    assert f"warning: skipped unreadable note {bad_id}" in captured.err
