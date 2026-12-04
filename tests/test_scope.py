"""Tests for aoast.scope."""

from datetime import UTC, datetime
from pathlib import Path

from helpers import init_clone

from aoast import notes, repo, scope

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


def test_note_path_id_and_in_scope() -> None:
    assert scope.note_path_id(f"memory/{_ID_A}.md") == _ID_A
    assert scope.note_path_id(f"memory/archive/{_ID_A}.md") == _ID_A
    assert scope.note_path_id(f"{_ID_A}.md") is None
    assert scope.note_path_id(f"memory/sub/{_ID_A}.md") is None
    assert scope.note_path_id(f"memory/archive/sub/{_ID_A}.md") is None
    assert scope.note_path_id("memory/not-a-uuid.md") is None
    assert scope.note_path_id(f"memory/{_ID_A}.txt") is None
    assert scope.note_path_id(scope.CONFIG_REL) is None

    assert scope.in_scope(f"memory/{_ID_A}.md")
    assert scope.in_scope(f"memory/archive/{_ID_A}.md")
    assert scope.in_scope(scope.CONFIG_REL)
    assert not scope.in_scope(f"{_ID_A}.md")
    assert not scope.in_scope("README.md")
    assert not scope.in_scope("../memory/x.md")


def test_is_publishable_cases(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    repo.write_note_file(clone, _sample_note(_ID_A))
    assert scope.is_publishable(clone, f"memory/{_ID_A}.md")
    # Missing (deleted) canonical note path is publishable as a deletion.
    assert scope.is_publishable(clone, f"memory/{_ID_B}.md")
    assert scope.is_publishable(clone, scope.CONFIG_REL)

    # Corrupt note is not publishable.
    bad_rel = f"memory/{_ID_B}.md"
    (clone / bad_rel).write_text("not front matter", encoding="utf-8")
    assert not scope.is_publishable(clone, bad_rel)

    # Symlinked note or config is not publishable.
    outside = tmp_path / "outside.md"
    outside.write_text(notes.render_note(_sample_note(_ID_B)), encoding="utf-8")
    (clone / bad_rel).unlink()
    (clone / bad_rel).symlink_to(outside)
    assert not scope.is_publishable(clone, bad_rel)

    cfg = clone / scope.CONFIG_REL
    cfg.unlink()
    cfg.symlink_to(outside)
    assert not scope.is_publishable(clone, scope.CONFIG_REL)

    # Out-of-scope path is never publishable.
    assert not scope.is_publishable(clone, f"{_ID_A}.md")
    assert not scope.is_publishable(clone, "README.md")
