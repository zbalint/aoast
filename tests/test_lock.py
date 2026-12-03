"""Tests for aoast.lock."""

from pathlib import Path

from helpers import init_clone
import pytest

from aoast import lock
from aoast.errors import AoastError


def test_hold_acquires_and_releases_and_creates_no_file(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    before = sorted(p.name for p in (clone / ".aoast").iterdir())

    with lock.hold(clone):
        during = sorted(p.name for p in (clone / ".aoast").iterdir())

    after = sorted(p.name for p in (clone / ".aoast").iterdir())
    assert before == during == after
    assert not (clone / ".aoast" / "lock").exists()

    with lock.hold(clone):
        reacquired = True
    assert reacquired


def _fail_inside_lock(clone: Path) -> None:
    with lock.hold(clone):
        raise RuntimeError("boom")


def test_hold_times_out_when_already_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(lock, "LOCK_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(lock, "LOCK_POLL_SECONDS", 0.01)

    with (
        lock.hold(clone),
        pytest.raises(
            AoastError,
            match="another aoast command is running in this repository; try again in a moment",
        ),
    ):
        with lock.hold(clone):
            pass


def test_hold_releases_when_body_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(lock, "LOCK_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(lock, "LOCK_POLL_SECONDS", 0.01)

    with pytest.raises(RuntimeError, match="boom"):
        _fail_inside_lock(clone)

    with lock.hold(clone):
        reacquired = True
    assert reacquired


def test_hold_refuses_symlink_aoast_dir(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    target = tmp_path / "real-aoast"
    target.mkdir()
    (root / ".aoast").symlink_to(target)

    with pytest.raises(AoastError, match=str(root / ".aoast")):
        with lock.hold(root):
            pass

    assert list(target.iterdir()) == []


def test_hold_refuses_missing_aoast_dir(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    root.mkdir()

    with pytest.raises(AoastError, match=str(root / ".aoast")):
        with lock.hold(root):
            pass


def test_hold_unaffected_by_replaced_lock_file_inode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(lock, "LOCK_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(lock, "LOCK_POLL_SECONDS", 0.01)

    lock_file = clone / ".aoast" / "lock"
    lock_file.write_text("old\n", encoding="utf-8")
    old_inode = lock_file.stat().st_ino

    with lock.hold(clone):
        replacement = clone / ".aoast" / "lock.new"
        replacement.write_text("new\n", encoding="utf-8")
        replacement.replace(lock_file)
        assert lock_file.stat().st_ino != old_inode

        with pytest.raises(
            AoastError,
            match="another aoast command is running in this repository; try again in a moment",
        ):
            with lock.hold(clone):
                pass
