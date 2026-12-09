"""Unit and trust-boundary tests for `aoast.index`."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sqlite3
from typing import Any
import stat

from helpers import init_clone
import pytest

from aoast import commands, index, notes, repo, timeutil
from aoast.errors import AoastError

_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _note(note_id: str, title: str, body: str, **fields: Any) -> notes.Note:
    updated = fields.pop("updated", _NOW)
    return notes.Note(
        id=note_id,
        title=title,
        tags=fields.pop("tags", ()),
        created=updated,
        updated=updated,
        expiry=fields.pop("expiry", None),
        body=body,
        superseded_by=fields.pop("superseded_by", None),
        supersede_reason=fields.pop("supersede_reason", None),
    )


def _write_raw_note(clone: Path, note_id: str, title: str, body: str) -> Path:
    repo.write_note_file(clone, _note(note_id, title, body))
    return clone / "memory" / f"{note_id}.md"


def _make_id(seq: int) -> str:
    return f"019a0000-0000-7000-8000-{seq:012x}"


def test_refresh_stale_detection_add_touch_edit_delete_and_insert_or_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _NOW
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    res = commands.store_note(clone, commands.NewNote(title="Alpha", tags=(), body="uniqueoldword"))
    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    assert [h.id for h in index.search(clone, "uniqueoldword", filt)] == [res.note.id]

    note_path = clone / "memory" / f"{res.note.id}.md"
    old_stat = note_path.lstat()

    # Touch mtime with same size -> triggers re-index
    same_len_body = "uniquenewterm"  # exact same 13-byte length as "uniqueoldword"
    assert len(same_len_body) == len("uniqueoldword")
    _write_raw_note(clone, res.note.id, "Alpha", same_len_body)
    os.utime(note_path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 1_000_000))
    assert index.refresh(clone) == []
    assert index.search(clone, "uniqueoldword", filt) == []
    assert [h.id for h in index.search(clone, "uniquenewterm", filt)] == [res.note.id]

    # Edit size while restoring exact original mtime_ns -> triggers re-index
    after_touch_stat = note_path.lstat()
    _write_raw_note(clone, res.note.id, "Alpha", "sizechangedbodytext")
    os.utime(note_path, ns=(after_touch_stat.st_atime_ns, after_touch_stat.st_mtime_ns))
    assert index.refresh(clone) == []
    assert index.search(clone, "uniquenewterm", filt) == []
    assert [h.id for h in index.search(clone, "sizechangedbodytext", filt)] == [res.note.id]

    # Delete note file -> removed from index
    note_path.unlink()
    assert index.refresh(clone) == []
    assert index.search(clone, "sizechangedbodytext", filt) == []
    assert index.recent(clone, filt) == []

    # Re-add and verify no orphaned FTS rows across edits/deletes/re-adds
    _write_raw_note(clone, res.note.id, "Alpha", "readded body")
    assert index.refresh(clone) == []
    with sqlite3.connect(clone / index.INDEX_PATH) as conn:
        fts_count = conn.execute("SELECT count(*) FROM fts").fetchone()[0]
        note_count = conn.execute("SELECT count(*) FROM note").fetchone()[0]
        orphaned = conn.execute(
            "SELECT count(*) FROM fts WHERE rowid NOT IN (SELECT rowid FROM note)"
        ).fetchone()[0]
        assert fts_count == note_count == 1
        assert orphaned == 0


def test_refresh_handles_vanished_file_and_unreadable_notes_and_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    valid_id = _make_id(1)
    prefix_mate_id = _make_id(2)  # shares first 13 chars with valid_id!
    _write_raw_note(clone, valid_id, "Valid", "needle body")
    mate_path = _write_raw_note(clone, prefix_mate_id, "Bad", "bad body")
    assert index.refresh(clone) == []

    # Make prefix_mate unreadable (bad front matter): still listed by repo.list_note_ids,
    # so it must be deleted from index, warned, and short_id must still disambiguate against it.
    mate_path.write_text("not front matter", encoding="utf-8")
    warnings = index.refresh(clone)
    assert len(warnings) == 1
    assert f"warning: skipped unreadable note {prefix_mate_id}" in warnings[0]

    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    hits = index.search(clone, "needle", filt)
    assert len(hits) == 1
    assert hits[0].id == valid_id
    assert hits[0].short == notes.short_id(valid_id, [valid_id, prefix_mate_id])
    assert len(hits[0].short) > 13

    # Archived notes, FIFOs, symlinks, and non-canonical names are ignored
    archive_dir = clone / "memory" / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    _write_raw_note(clone, _make_id(3), "Archived", "needle archived")
    (clone / "memory" / f"{_make_id(3)}.md").rename(archive_dir / f"{_make_id(3)}.md")
    (clone / "memory" / "notes.txt").write_text("needle", encoding="utf-8")
    os.mkfifo(clone / "memory" / f"{_make_id(4)}.md")
    (clone / "memory" / f"{_make_id(5)}.md").symlink_to(tmp_path / "missing.md")

    # Vanished file between list_note_ids and lstat
    vanished_id = _make_id(6)
    orig_list = repo.list_note_ids
    monkeypatch.setattr(
        repo,
        "list_note_ids",
        lambda r, *, include_archived=False: [
            *orig_list(r, include_archived=include_archived),
            vanished_id,
        ],
    )
    warnings2 = index.refresh(clone)
    assert len(warnings2) == 1
    assert len(index.search(clone, "needle", filt)) == 1


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_refresh_unlinks_non_regular_index_files_before_connecting(
    tmp_path: Path, suffix: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    _write_raw_note(clone, _make_id(1), "Safe", "body")
    outside = tmp_path / "outside-target"
    assert not outside.exists()

    target = clone / f"{index.INDEX_PATH}{suffix}"
    target.symlink_to(outside)
    assert index.refresh(clone) == []
    assert not outside.exists()
    assert not target.is_symlink()


def test_refresh_rebuilds_corrupt_and_wrong_version_and_handles_missing_fts5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    nid = _make_id(1)
    _write_raw_note(clone, nid, "Rebuildable", "content")
    db_path = clone / index.INDEX_PATH

    # Random bytes -> SQLITE_NOTADB (26) -> rebuild
    db_path.write_bytes(b"not a sqlite database at all" * 10)
    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    assert [h.id for h in index.search(clone, "content", filt)] == [nid]

    # Wrong user_version -> rebuild
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 99")
    assert index.refresh(clone) == []
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == index.SCHEMA_VERSION

    # Missing FTS5 -> immediate AoastError, no rebuild
    db_path.unlink()

    def no_fts5(conn: sqlite3.Connection) -> None:
        conn.executescript("CREATE VIRTUAL TABLE fts USING fts5(title, tags, body);")

    # Simulate sqlite3 OperationalError("no such module: fts5")
    def fake_executescript(sql: str) -> None:
        raise sqlite3.OperationalError("no such module: fts5")

    class _FakeConn:
        def execute(self, sql: str) -> object:
            class _Cur:
                def fetchone(self) -> tuple[int]:
                    return (0,)

            return _Cur()

        def executescript(self, sql: str) -> None:
            fake_executescript(sql)

        def rollback(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: _FakeConn())
    with pytest.raises(AoastError, match="no FTS5"):
        index.refresh(clone)
    assert not db_path.exists()
    _ = no_fts5


def test_refresh_and_queries_raise_without_deleting_on_readonly_or_other_sqlite_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    _write_raw_note(clone, _make_id(1), "RO", "body")
    assert index.refresh(clone) == []
    db_path = clone / index.INDEX_PATH

    # Read-only index.db with a new note on disk -> OperationalError on write, DB not deleted
    _write_raw_note(clone, _make_id(2), "New", "body2")
    db_path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    try:
        with pytest.raises(AoastError, match="search index failed:"):
            index.refresh(clone)
        assert db_path.exists()
    finally:
        db_path.chmod(stat.S_IRUSR | stat.S_IWUSR)

    # Generic sqlite3.Error in refresh & rebuild failure
    def fail_connect(*_a: object, **_kw: object) -> object:
        raise sqlite3.InterfaceError("boom")

    monkeypatch.setattr(sqlite3, "connect", fail_connect)
    with pytest.raises(AoastError, match="search index failed: boom"):
        index.refresh(clone)
    filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    with pytest.raises(AoastError, match="search index failed: boom"):
        index.recent(clone, filt)
    missing_id = _make_id(1)
    with pytest.raises(AoastError, match="search index failed: boom"):
        index.backlinks(clone, missing_id)

    # Rebuild fails on second attempt -> raises AoastError without infinite loop
    monkeypatch.undo()
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 99")
    calls = 0

    def fail_on_rebuild(*_a: object) -> list[str]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise index._VersionMismatchError()
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(index, "_run_refresh", fail_on_rebuild)
    with pytest.raises(AoastError, match="search index failed: disk full"):
        index.refresh(clone)
    assert calls == 2

    # Non-fts5 OperationalError in _create_schema re-raises
    monkeypatch.undo()
    db_path.unlink(missing_ok=True)
    monkeypatch.setattr(index, "_SCHEMA_SQL", "CREATE TABLE bad syntax (")
    with pytest.raises(AoastError, match="search index failed:"):
        index.refresh(clone)


def test_backlinks_exact_ambiguous_missing_self_expired_and_archived(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    t1 = "019a0000-0001-7000-8000-000000000001"
    t2 = "019a0000-0002-7000-8000-000000000002"
    s_exact = _make_id(3)
    s_ambig = _make_id(4)
    s_self = t1
    s_expired = _make_id(5)
    s_archived = _make_id(6)

    repo.write_note_file(clone, _note(t1, "Target 1", f"self [[{s_self[:13]}]]", updated=_NOW))
    repo.write_note_file(clone, _note(t2, "Target 2", "other", updated=_NOW))
    repo.write_note_file(
        clone,
        _note(
            s_exact, "Exact", f"see [[{t1}]] and [[deadbeef]]", updated=_NOW + timedelta(seconds=1)
        ),
    )
    repo.write_note_file(
        clone,
        _note(s_ambig, "Ambiguous", f"ambig [[{t1[:8]}]]", updated=_NOW + timedelta(seconds=2)),
    )
    repo.write_note_file(
        clone,
        _note(
            s_expired,
            "Expired Src",
            f"expired [[{t1[:13]}]]",
            updated=_NOW + timedelta(seconds=3),
            expiry=_NOW - timedelta(days=1),
        ),
    )
    _write_raw_note(clone, s_archived, "Archived Src", f"arch [[{t1}]]")
    archive_dir = clone / "memory" / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    (clone / "memory" / f"{s_archived}.md").rename(archive_dir / f"{s_archived}.md")

    assert index.refresh(clone) == []
    hits = index.backlinks(clone, t1)
    assert [h.id for h in hits] == [s_expired, s_exact]


def test_same_title_normalization_and_sql_and_output_injection(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    id1 = "019a0000-0001-7000-8000-000000000001"
    id2 = "019a0000-0002-7000-8000-000000000002"
    id3 = _make_id(3)
    id4 = _make_id(4)

    repo.write_note_file(clone, _note(id1, "ﬁle   One", "body", updated=_NOW))
    repo.write_note_file(clone, _note(id2, "FILE ONE", "body", updated=_NOW + timedelta(seconds=1)))
    sql_title = "x'); DROP TABLE note;--"
    repo.write_note_file(
        clone, _note(id3, sql_title, "sql body", updated=_NOW + timedelta(seconds=2))
    )
    repo.write_note_file(
        clone,
        _note(
            id4,
            "Bad\x1b[31mTitle\r",
            "Line1\nLine2\r\x1b[32mGreen\x00End",
            updated=_NOW + timedelta(seconds=3),
        ),
    )
    assert index.refresh(clone) == []

    dups = index.same_title(clone, "file one")
    assert [h.id for h in dups] == [id2, id1]

    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    sql_hits = index.search(clone, "DROP", filt)
    assert [h.id for h in sql_hits] == [id3]

    esc_hits = index.search(clone, "Line1", filt)
    assert len(esc_hits) == 1
    assert "\x1b" not in esc_hits[0].title
    assert "\r" not in esc_hits[0].title
    assert "\x1b" not in esc_hits[0].snippet
    assert "\r" not in esc_hits[0].snippet
    assert "\n" not in esc_hits[0].snippet


def test_atomic_schema_creation_and_single_transaction_refresh_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    id1 = "019a0000-0001-7000-8000-000000000001"
    id2 = "019a0000-0002-7000-8000-000000000002"
    _write_raw_note(clone, id1, "First", "body one")
    _write_raw_note(clone, id2, "Second", "body two")
    db_path = clone / index.INDEX_PATH

    # 7(a): failing statement inside schema script leaves no tables and user_version 0, retry succeeds
    bad_schema = index._SCHEMA_SQL.replace("COMMIT;", "CREATE TABLE bad (;\nCOMMIT;")
    monkeypatch.setattr(index, "_SCHEMA_SQL", bad_schema)
    with pytest.raises(AoastError, match="search index failed:"):
        index.refresh(clone)
    with sqlite3.connect(db_path) as conn:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        assert tables == []
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0

    monkeypatch.undo()
    assert index.refresh(clone) == []

    # 7(b): mid-refresh failure rolls back the entire transaction (no partial rows)
    id3 = _make_id(3)
    id4 = _make_id(4)
    _write_raw_note(clone, id3, "Third", "body three")
    _write_raw_note(clone, id4, "Fourth", "body four")
    real_load = repo.load_note
    seen = 0

    def fail_on_second(root: Path, nid: str) -> notes.Note:
        nonlocal seen
        seen += 1
        if seen == 2:
            raise sqlite3.OperationalError("mid-refresh disk error")
        return real_load(root, nid)

    monkeypatch.setattr(repo, "load_note", fail_on_second)
    with pytest.raises(AoastError, match="search index failed: mid-refresh disk error"):
        index.refresh(clone)
    with sqlite3.connect(db_path) as conn:
        ids = [row[0] for row in conn.execute("SELECT id FROM note ORDER BY id")]
        assert ids == [id1, id2]


def test_queries_never_touch_filesystem_after_refresh(tmp_path: Path) -> None:
    import shutil

    clone = init_clone(tmp_path / "clone")
    id1 = "019a0000-0001-7000-8000-000000000001"
    id2 = "019a0000-0002-7000-8000-000000000002"
    _write_raw_note(clone, id1, "Target", "alpha beta")
    repo.write_note_file(
        clone, _note(id2, "Linker", f"links [[{id1[:13]}]]", updated=_NOW + timedelta(seconds=1))
    )
    assert index.refresh(clone) == []

    # Remove memory/ completely — all four query functions must still succeed from the index alone
    shutil.rmtree(clone / "memory")
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    assert [h.id for h in index.search(clone, "alpha", filt)] == [id1]
    assert [h.id for h in index.recent(clone, filt)] == [id2, id1]
    bl = index.backlinks(clone, id1)
    assert [h.id for h in bl] == [id2]
    assert bl[0].snippet == ""
    assert [h.id for h in index.same_title(clone, "target")] == [id1]


def test_sync_listed_deletes_removed_notes_for_shorts_and_backlinks(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    id_a = _make_id(1)
    id_b = _make_id(2)  # shares first 13 chars with id_a
    linker = "019a0000-0001-7000-8000-000000000003"
    _write_raw_note(clone, id_a, "Target A", "target a body")
    b_path = _write_raw_note(clone, id_b, "Target B", "target b body")
    repo.write_note_file(
        clone, _note(linker, "Linker", f"see [[{id_a[:13]}]]", updated=_NOW + timedelta(seconds=1))
    )

    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW)
    hit_a_before = next(h for h in index.search(clone, "Target", filt) if h.id == id_a)
    assert len(hit_a_before.short) > 13
    assert index.backlinks(clone, id_a) == []

    # Delete id_b directly and refresh: listed must drop id_b so short becomes 13 chars and backlink resolves
    b_path.unlink()
    assert index.refresh(clone) == []
    hit_a_after = next(h for h in index.search(clone, "Target", filt) if h.id == id_a)
    assert hit_a_after.short == id_a[:13]
    assert [h.id for h in index.backlinks(clone, id_a)] == [linker]


def test_rebuild_reindexes_even_with_matching_stat_and_excludes_archived(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    id_active = _make_id(1)
    id_arch = _make_id(2)
    _write_raw_note(clone, id_active, "Active", "active body")
    _write_raw_note(clone, id_arch, "Archived", "archived body")
    repo.move_note(clone, id_arch, archive=True)

    assert index.refresh(clone) == []
    snap = index.read_check_snapshot(clone)
    assert snap.listed_ids == (id_active, id_arch)
    assert [n.id for n in snap.notes] == [id_active]

    # Corrupt a note row while keeping file size and mtime unchanged
    with sqlite3.connect(clone / index.INDEX_PATH) as conn:
        conn.execute("UPDATE note SET title = 'Stale' WHERE id = ?", (id_active,))
    assert index.refresh(clone) == []
    assert index.read_check_snapshot(clone).notes[0].title == "Stale"

    assert index.rebuild(clone) == []
    assert index.read_check_snapshot(clone).notes[0].title == "Active"


def test_read_check_snapshot_raises_on_sqlite_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")

    def fail_connect(*_a: object, **_kw: object) -> object:
        raise sqlite3.DatabaseError("broken")

    monkeypatch.setattr(sqlite3, "connect", fail_connect)
    with pytest.raises(AoastError, match="search index failed: broken"):
        index.read_check_snapshot(clone)


def test_schema_version_2_porter_and_v1_rebuild(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    nid = _make_id(1)
    _write_raw_note(clone, nid, "Runner", "dogs run fast")
    assert index.refresh(clone) == []
    db_path = clone / index.INDEX_PATH
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == index.SCHEMA_VERSION
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'fts'"
        ).fetchone()
        assert row is not None
        assert "porter unicode61" in row[0]

    # Simulate an old version-1 cache and verify rebuild
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 1")
    assert index.refresh(clone) == []
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == index.SCHEMA_VERSION
    filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    assert [h.id for h in index.search(clone, "running", filt)] == [nid]


def test_v2_rebuild_predecessors_and_archived_successor_short_id(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    old_id = "019a0000-0001-7000-8000-000000000001"
    new_id = "019a0000-0002-7000-8000-000000000002"
    repo.write_note_file(
        clone,
        _note(
            old_id,
            "Old decision",
            "alpha",
            superseded_by=new_id,
            supersede_reason="updated",
        ),
    )
    repo.write_note_file(clone, _note(new_id, "New decision", "alpha"))
    assert index.refresh(clone) == []

    db_path = clone / index.INDEX_PATH
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 2")
    assert index.refresh(clone) == []
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == index.SCHEMA_VERSION

    preds = index.predecessors(clone, new_id)
    assert [h.id for h in preds] == [old_id]
    assert preds[0].superseded_by == new_id[:13]

    repo.move_note(clone, new_id, archive=True)
    assert index.refresh(clone) == []
    filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    hits = index.search(clone, "Old", filt)
    assert len(hits) == 1
    assert hits[0].superseded_by == new_id[:13]


def test_relations_in_order_v3_rebuild_and_reindex_delete(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    target_id = "019a0001-0000-7000-8000-000000000001"
    src_older = "019a0002-0000-7000-8000-000000000002"
    src_newer = "019a0003-0000-7000-8000-000000000003"
    repo.write_note_file(clone, _note(target_id, "Target", "t"))
    repo.write_note_file(
        clone,
        notes.Note(
            id=src_older,
            title="Older",
            tags=(),
            created=_NOW,
            updated=datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC),
            expiry=None,
            body="body",
            relations=(notes.Relation("rationale", target_id, "why older"),),
        ),
    )
    repo.write_note_file(
        clone,
        notes.Note(
            id=src_newer,
            title="Newer",
            tags=(),
            created=_NOW,
            updated=datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC),
            expiry=None,
            body="body",
            relations=(notes.Relation("evidence", target_id, None),),
        ),
    )
    assert index.refresh(clone) == []

    # Simulate v3 cache and verify rebuild to current keeps relations
    db_path = clone / index.INDEX_PATH
    for old_ver in (3, 4):
        with sqlite3.connect(db_path) as conn:
            conn.execute(f"PRAGMA user_version = {old_ver}")
        assert index.refresh(clone) == []
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == index.SCHEMA_VERSION

    incoming = index.relations_in(clone, target_id)
    assert incoming == [
        index.IncomingRelation(short=src_newer[:13], title="Newer", kind="evidence", why=None),
        index.IncomingRelation(
            short=src_older[:13], title="Older", kind="rationale", why="why older"
        ),
    ]
    snap = index.read_check_snapshot(clone)
    assert snap.relations == (
        (src_older, target_id, "rationale"),
        (src_newer, target_id, "evidence"),
    )

    # Re-index after removing relations deletes relation rows
    repo.write_note_file(
        clone,
        notes.Note(
            id=src_newer,
            title="Newer",
            tags=(),
            created=_NOW,
            updated=datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC),
            expiry=None,
            body="body",
            relations=(),
        ),
    )
    assert index.refresh(clone) == []
    assert [r.short for r in index.relations_in(clone, target_id)] == [src_older[:13]]
