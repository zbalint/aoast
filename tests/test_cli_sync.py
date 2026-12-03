"""Tests for CLI sync, locking, and git environment integration."""

import io
from pathlib import Path
import subprocess
import sys

from helpers import clone_origin, git, init_clone, make_repo
import pytest

from aoast import cli, gitsync, lock, sync


def test_store_pushes_and_second_clone_gets_with_stream_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone_a = init_clone(tmp_path / "a")
    clone_b = clone_origin(tmp_path / "a.origin.git", tmp_path / "b")

    shared = io.StringIO()
    monkeypatch.setattr(sys, "stdout", shared)
    monkeypatch.setattr(sys, "stderr", shared)
    code = cli.main(
        ["store", "Shared note", "--body", "See [[019000000000]]"],
        root=clone_a,
    )
    assert code == 0
    lines = shared.getvalue().splitlines()
    assert lines[0].startswith("Stored ")
    assert lines[1] == "warning: [[019000000000]] does not match exactly one note"
    assert lines[2].startswith("Next: ./aoast get ")

    short_id = lines[0].split()[1].rstrip(":")
    assert git(tmp_path / "a.origin.git", "log", "-1", "--format=%s", "refs/heads/main") == (
        f"Store {short_id}: Shared note"
    )

    monkeypatch.undo()
    assert cli.main(["get", short_id], root=clone_b) == 0
    assert "title: Shared note\n" in capsys.readouterr().out


def test_store_offline_emits_push_warning_before_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))

    shared = io.StringIO()
    monkeypatch.setattr(sys, "stdout", shared)
    monkeypatch.setattr(sys, "stderr", shared)
    code = cli.main(["store", "Offline note", "--body", "Body"], root=clone)
    assert code == 0
    lines = shared.getvalue().splitlines()
    assert lines[0].startswith("warning: could not sync with origin (")
    assert lines[1].startswith("Stored ")
    assert lines[2].startswith("warning: saved locally but not pushed (push:")
    assert lines[3].startswith("Next: ./aoast get ")
    assert git(clone, "log", "-1", "--format=%s").endswith(": Offline note")


def test_get_offline_emits_pull_warning_before_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    assert cli.main(["store", "Local note", "--body", "Hello"], root=clone) == 0
    short_id = git(clone, "log", "-1", "--format=%s").split()[1].rstrip(":")
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))

    shared = io.StringIO()
    monkeypatch.setattr(sys, "stdout", shared)
    monkeypatch.setattr(sys, "stderr", shared)
    code = cli.main(["get", short_id], root=clone)
    assert code == 0
    text = shared.getvalue()
    first_line, rest = text.split("\n", 1)
    assert first_line.startswith("warning: could not sync with origin (")
    assert "title: Local note\n" in rest


def test_config_set_syncs_and_pushes(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    assert cli.main(["config", "set", "timezone", "Europe/Budapest"], root=clone) == 0
    assert git(tmp_path / "clone.origin.git", "log", "-1", "--format=%s", "refs/heads/main") == (
        "Set timezone to Europe/Budapest"
    )


def test_readonly_config_init_and_guide_do_not_sync_or_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("should not be called")

    monkeypatch.setattr(sync, "pull", boom)
    monkeypatch.setattr(sync, "publish", boom)
    monkeypatch.setattr(lock, "hold", boom)

    assert cli.main([], root=clone) == 0
    assert cli.main(["config"], root=clone) == 0

    fresh = make_repo(tmp_path / "fresh")
    assert cli.main(["init", str(fresh)]) == 0


def test_get_does_not_push_unpushed_commits(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    origin = tmp_path / "clone.origin.git"
    origin_before = git(origin, "rev-parse", "refs/heads/main")

    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    assert cli.main(["store", "Unpushed", "--body", "Body"], root=clone) == 0
    short_id = git(clone, "log", "-1", "--format=%s").split()[1].rstrip(":")

    git(clone, "remote", "set-url", "origin", str(origin))
    assert cli.main(["get", short_id], root=clone) == 0
    assert git(origin, "rev-parse", "refs/heads/main") == origin_before


def test_store_leaves_unrelated_files_out_and_handles_dash_title(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    (clone / "untracked.txt").write_text("u\n", encoding="utf-8")
    staged = clone / "staged.txt"
    staged.write_text("s\n", encoding="utf-8")
    git(clone, "add", "staged.txt")

    assert cli.main(["store", "--body", "Body", "--", "--amend"], root=clone) == 0
    subject = git(clone, "log", "-1", "--format=%s")
    assert subject.endswith(": --amend")
    status = git(clone, "status", "--short").splitlines()
    assert "A  staged.txt" in status
    assert "?? untracked.txt" in status


def test_get_pulled_symlink_note_reports_not_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone_a = init_clone(tmp_path / "a")
    clone_b = clone_origin(tmp_path / "a.origin.git", tmp_path / "b")

    note_id = "019" + "0" * 5 + "-0000-7000-8000-" + "0" * 11 + "1"
    (clone_a / "memory").mkdir(parents=True, exist_ok=True)
    (clone_a / "memory" / f"{note_id}.md").symlink_to("/etc/passwd")
    git(clone_a, "add", f"memory/{note_id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Symlink")
    git(clone_a, "push", "origin", "HEAD")

    assert cli.main(["get", "01900000"], root=clone_b) == 1
    assert "no note starts with 01900000" in capsys.readouterr().err


def test_store_validation_failure_pulls_but_makes_no_commit(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    clone_b = clone_origin(tmp_path / "a.origin.git", tmp_path / "b")

    assert cli.main(["store", "From A", "--body", "Hello"], root=clone_a) == 0
    origin_head = git(tmp_path / "a.origin.git", "rev-parse", "refs/heads/main")

    assert cli.main(["store", "", "--body", "Invalid empty title"], root=clone_b) == 1
    assert git(clone_b, "rev-parse", "HEAD") == origin_head


@pytest.mark.parametrize(
    "argv",
    [
        ["store", "Blocked", "--body", "Body"],
        ["get", "01900000"],
        ["config", "set", "timezone", "Europe/Budapest"],
    ],
    ids=["store", "get", "config-set"],
)
def test_held_lock_exits_one_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(lock, "LOCK_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(lock, "LOCK_POLL_SECONDS", 0.01)

    with lock.hold(clone):
        code = cli.main(argv, root=clone)

    assert code == 1
    assert "another aoast command is running in this repository" in capsys.readouterr().err
    assert not (clone / "memory").exists()


def test_gitsync_sets_terminal_prompt_and_devnull_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        captured["args"] = args
        captured.update(kwargs)
        return subprocess.CompletedProcess(args=args, returncode=0, stdout=b"ok\n", stderr=b"")

    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    monkeypatch.setattr(gitsync.subprocess, "run", fake_run)
    assert gitsync.run_git(tmp_path, "status") == "ok"
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert captured["stdin"] is subprocess.DEVNULL
