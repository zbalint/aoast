from datetime import UTC, datetime
import os
from pathlib import Path

import pytest

from helpers import init_clone, make_repo

from aoast import notes, repo
from aoast.errors import AoastError

_ID_A = "019ae4f1-2345-7000-8000-000000000001"
_ID_B = "019ae4f1-2345-7100-8000-000000000002"
_STAMP = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _sample_note(note_id: str = _ID_A) -> notes.Note:
    return notes.Note(
        id=note_id,
        title="Sample",
        tags=("a",),
        created=_STAMP,
        updated=_STAMP,
        expiry=None,
        body="hello",
    )


def test_find_root_inside_and_outside_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    installed_pkg = clone / ".aoast" / "tool" / "aoast"
    monkeypatch.setattr(repo, "PACKAGE_DIR", installed_pkg)
    assert repo.find_root() == clone

    plain = make_repo(tmp_path / "plain")
    monkeypatch.setattr(repo, "PACKAGE_DIR", plain / ".aoast" / "tool" / "aoast")
    with pytest.raises(AoastError, match="not inside an aoast repository"):
        repo.find_root()


def test_list_note_ids_filters_non_canonical_and_symlinks(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    assert repo.list_note_ids(clone) == []

    mem = clone / "memory"
    mem.mkdir()
    (mem / f"{_ID_B}.md").write_text("x", encoding="utf-8")
    (mem / f"{_ID_A}.md").write_text("x", encoding="utf-8")
    (mem / f".{_ID_A}.tmp").write_text("x", encoding="utf-8")
    (mem / "notes.md").write_text("x", encoding="utf-8")
    (mem / "019ae4f1-2345-7000-8000-000000000003.txt").write_text("x", encoding="utf-8")
    (mem / "019ae4f1-2345-7000-8000-000000000004.md").mkdir()
    (mem / "019ae4f1-2345-7000-8000-000000000005.md").symlink_to(tmp_path / "outside.md")

    assert repo.list_note_ids(clone) == [_ID_A, _ID_B]


def test_resolve_id_cases() -> None:
    ids = [_ID_A, _ID_B]
    assert repo.resolve_id(ids, "019ae4f1-2345-70") == _ID_A
    assert repo.resolve_id(ids, "019ae4f1234571") == _ID_B

    with pytest.raises(AoastError, match="no note starts with ffffffff"):
        repo.resolve_id(ids, "ffffffff")

    with pytest.raises(AoastError, match="no note starts with 23457000"):
        repo.resolve_id(ids, "23457000")

    with pytest.raises(AoastError, match=f"019ae4f1 matches several notes: {_ID_A}, {_ID_B}"):
        repo.resolve_id(ids, "019ae4f1")


def test_load_note_rejects_bad_targets_naming_file(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    mem = clone / "memory"
    mem.mkdir()

    outside = tmp_path / "outside.md"
    outside.write_text(notes.render_note(_sample_note(_ID_A)), encoding="utf-8")
    link_path = mem / f"{_ID_A}.md"
    link_path.symlink_to(outside)
    with pytest.raises(AoastError, match=str(link_path)):
        repo.load_note(clone, _ID_A)

    dir_id = "019ae4f1-2345-7000-8000-000000000003"
    dir_path = mem / f"{dir_id}.md"
    dir_path.mkdir()
    with pytest.raises(AoastError, match=str(dir_path)):
        repo.load_note(clone, dir_id)

    big_id = "019ae4f1-2345-7000-8000-000000000004"
    big_path = mem / f"{big_id}.md"
    big_path.write_bytes(b"a" * 70_000)
    with pytest.raises(AoastError, match=f"{big_path}.*exceeds 65536 bytes"):
        repo.load_note(clone, big_id)

    bad_utf8_id = "019ae4f1-2345-7000-8000-000000000005"
    bad_utf8_path = mem / f"{bad_utf8_id}.md"
    bad_utf8_path.write_bytes(b"\xff")
    with pytest.raises(AoastError, match=f"{bad_utf8_path}.*invalid UTF-8"):
        repo.load_note(clone, bad_utf8_id)

    mismatch_id = "019ae4f1-2345-7000-8000-000000000006"
    mismatch_path = mem / f"{mismatch_id}.md"
    mismatch_path.write_text(notes.render_note(_sample_note(_ID_A)), encoding="utf-8")
    with pytest.raises(AoastError, match=f"{mismatch_path}.*does not match filename"):
        repo.load_note(clone, mismatch_id)


def test_write_note_file_creates_memory_and_cleans_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    note = _sample_note(_ID_A)
    repo.write_note_file(clone, note)

    mem = clone / "memory"
    assert (mem / f"{_ID_A}.md").is_file()
    assert not (mem / f".{_ID_A}.md.tmp").exists()
    assert repo.load_note(clone, _ID_A) == note

    note_b = _sample_note(_ID_B)

    def fail_replace(src: Path, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(AoastError, match="cannot write"):
        repo.write_note_file(clone, note_b)
    assert not (mem / f"{_ID_B}.md").exists()
    assert not (mem / f".{_ID_B}.md.tmp").exists()


def test_write_note_file_refuses_symlink_memory_and_existing_tmp(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (clone / "memory").symlink_to(outside)

    note = _sample_note(_ID_A)
    with pytest.raises(AoastError, match="memory directory must not be a symbolic link"):
        repo.write_note_file(clone, note)
    assert list(outside.iterdir()) == []

    (clone / "memory").unlink()
    (clone / "memory").mkdir()
    preexisting_tmp = clone / "memory" / f".{_ID_A}.md.tmp"
    preexisting_tmp.write_text("keep", encoding="utf-8")
    with pytest.raises(AoastError, match="cannot create temporary file"):
        repo.write_note_file(clone, note)
    assert preexisting_tmp.read_text(encoding="utf-8") == "keep"


def test_write_bytes_atomic_reports_cleanup_failure_naming_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "note.md"
    expected_tmp = tmp_path / ".note.md.tmp"

    def fail_replace(src: Path, dst: Path) -> None:
        raise OSError("replace failed")

    def fail_unlink(self: Path) -> None:
        raise OSError("unlink failed")

    monkeypatch.setattr(os, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(AoastError, match=f"failed to remove temporary file {expected_tmp}"):
        repo.write_bytes_atomic(target, b"hello")


def test_memory_path_errors_for_symlink_and_regular_file(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    mem = clone / "memory"
    mem.symlink_to(tmp_path / "nowhere")
    with pytest.raises(AoastError, match="memory directory must not be a symbolic link"):
        repo.list_note_ids(clone)

    mem.unlink()
    mem.write_text("not a dir", encoding="utf-8")
    with pytest.raises(AoastError, match="memory path is not a directory"):
        repo.list_note_ids(clone)
    note = _sample_note(_ID_A)
    with pytest.raises(AoastError, match="memory path is not a directory"):
        repo.write_note_file(clone, note)
