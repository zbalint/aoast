"""End-to-end tests for spec 9 task tracker through the installed `./aoast` launcher."""

from pathlib import Path

from bridge_fake import FakeBridge
from helpers import bridge_pull, bridge_push, clone_origin, git, init_clone, run_aoast, short_id
import pytest


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    clone = init_clone(tmp_path / "clone", via_subprocess=True)
    return tmp_path / "clone.origin.git", clone


def test_task_lifecycle_and_second_clone_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone_a = workspace
    bare = run_aoast(clone_a, "task")
    assert bare.returncode == 2

    note = run_aoast(clone_a, "store", "Architecture Note", "--body", "why we do it")
    note_id = short_id(note.stdout)
    added = run_aoast(clone_a, "task", "add", "Build tracker", "--tag", "cli")
    assert added.returncode == 0
    task_id = short_id(added.stdout)
    assert added.stdout.splitlines()[0] == f"Added {task_id}: Build tracker"
    assert "Next: ./aoast get " in added.stdout

    started = run_aoast(clone_a, "task", "start", task_id)
    assert started.returncode == 0
    assert f"Started {task_id}: Build tracker" in started.stdout

    noop = run_aoast(clone_a, "task", "start", task_id)
    assert noop.returncode == 0
    assert f"Already in-progress: {task_id}" in noop.stdout

    rel = run_aoast(clone_a, "relate", task_id, note_id, "--kind", "rationale")
    assert rel.returncode == 0

    clone_b = clone_origin(origin, tmp_path / "b")
    listed_b = run_aoast(clone_b, "task", "list")
    assert listed_b.returncode == 0
    assert f"{task_id}  [in-progress]  Build tracker" in listed_b.stdout

    done = run_aoast(clone_a, "task", "done", task_id)
    assert done.returncode == 0
    assert f"Finished {task_id}: Build tracker" in done.stdout

    head_before_list = git(clone_b, "rev-parse", "HEAD")
    done_list = run_aoast(clone_b, "task", "list", "--status", "done")
    assert done_list.returncode == 0
    assert f"{task_id}  [done]  Build tracker" in done_list.stdout
    assert git(clone_b, "rev-parse", "HEAD") != head_before_list  # pulled done commit

    reopened = run_aoast(clone_a, "task", "reopen", task_id)
    assert reopened.returncode == 0
    assert f"Reopened {task_id}: Build tracker" in reopened.stdout

    subjects = git(clone_a, "log", "-n", "6", "--format=%s").splitlines()
    for expected in (
        f"Task add {task_id}: Build tracker",
        f"Task start {task_id}",
        f"Task done {task_id}",
        f"Task reopen {task_id}",
    ):
        assert expected in subjects


def test_task_bridge_recovery_scenario_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, _clone = workspace
    plain_a = tmp_path / "plain_a"
    plain_a.mkdir()
    fb_a = FakeBridge(origin, plain_a)
    bridge_pull(fb_a, tmp_path / "work_a", bootstrap=True)

    note = run_aoast(plain_a, "store", "Rationale Note", "--body", "synthetic rationale")
    assert note.returncode == 0
    note_id = short_id(note.stdout)

    added = run_aoast(plain_a, "task", "add", "Bridge Task", "--body", "synthetic task")
    assert added.returncode == 0
    task_id = short_id(added.stdout)

    rel = run_aoast(plain_a, "relate", task_id, note_id, "--kind", "rationale")
    assert rel.returncode == 0
    started = run_aoast(plain_a, "task", "start", task_id)
    assert started.returncode == 0
    bridge_push(fb_a)

    plain_b = tmp_path / "plain_b"
    plain_b.mkdir()
    bridge_pull(FakeBridge(origin, plain_b), tmp_path / "work_b", bootstrap=True)

    got = run_aoast(plain_b, "get", task_id)
    assert got.returncode == 0
    assert task_id in got.stdout
    assert "status: in-progress" in got.stdout
    assert f"rationale: {note_id} Rationale Note" in got.stdout

    listed = run_aoast(plain_b, "task", "list")
    assert listed.returncode == 0
    assert f"{task_id}  [in-progress]  Bridge Task" in listed.stdout

    chk = run_aoast(plain_b, "check")
    assert chk.returncode == 0
    assert "No problems." in chk.stdout
