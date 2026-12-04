"""Tests for aoast.sync."""

from pathlib import Path
import subprocess

from helpers import clone_origin, git, init_clone, make_repo
import pytest

from aoast import lock, sync
from aoast.errors import AoastError


def _commit_file(cwd: Path, rel_path: str, content: str, message: str) -> None:
    target = cwd / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(cwd, "add", "--", rel_path)
    git(cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", message)


def test_pull_no_remote_branch_returns_none(tmp_path: Path) -> None:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    clone = make_repo(tmp_path / "clone", origin=str(bare))
    git(clone, "branch", "-M", "main")
    _commit_file(clone, "a.txt", "one\n", "Initial")

    assert sync.pull(clone) is None


def test_pull_already_up_to_date_returns_none(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    assert sync.pull(clone) is None


def test_pull_local_ahead_only_short_circuits_with_dirty_tree(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    _commit_file(clone, "local.txt", "ahead\n", "Local ahead")
    readme = clone / "README.md"
    readme.write_text("dirty edit\n", encoding="utf-8")

    assert sync.pull(clone) is None
    assert readme.read_text(encoding="utf-8") == "dirty edit\n"


def test_pull_fast_forwards_when_behind(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_b, "from_b.txt", "hello\n", "From B")
    git(clone_b, "push", "origin", "HEAD")

    assert sync.pull(clone_a) is None
    assert (clone_a / "from_b.txt").read_text(encoding="utf-8") == "hello\n"


def test_pull_fast_forwards_even_with_merge_ff_false(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")
    git(clone_a, "config", "--local", "user.name", "Alice")
    git(clone_a, "config", "--local", "user.email", "alice@example.com")
    git(clone_a, "config", "--local", "merge.ff", "false")

    _commit_file(clone_b, "from_b.txt", "hello\n", "From B")
    git(clone_b, "push", "origin", "HEAD")

    assert sync.pull(clone_a) is None
    parents = git(clone_a, "rev-list", "--parents", "-n", "1", "HEAD").split()
    assert len(parents) == 2


def test_pull_rebases_when_diverged_without_conflict(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_b, "b.txt", "from b\n", "Commit B")
    git(clone_b, "push", "origin", "HEAD")
    _commit_file(clone_a, "a.txt", "from a\n", "Commit A")

    assert sync.pull(clone_a) is None
    assert (clone_a / "a.txt").read_text(encoding="utf-8") == "from a\n"
    assert (clone_a / "b.txt").read_text(encoding="utf-8") == "from b\n"
    log_lines = git(clone_a, "log", "--format=%s").splitlines()
    assert log_lines[:2] == ["Commit A", "Commit B"]


def test_pull_conflict_aborts_rebase_and_warns(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_b, ".aoast/config.toml", 'timezone = "Europe/Budapest"\n', "B tz")
    git(clone_b, "push", "origin", "HEAD")

    _commit_file(clone_a, ".aoast/config.toml", 'timezone = "Europe/Berlin"\n', "A tz")
    head_before = git(clone_a, "rev-parse", "HEAD")

    warning = sync.pull(clone_a)
    assert warning is not None
    assert warning.startswith(
        "warning: could not sync with origin (rebase onto origin/main failed:"
    )
    assert warning.endswith("); using local data")
    assert git(clone_a, "status", "--porcelain") == ""
    assert not (clone_a / ".git" / "rebase-merge").exists()
    assert not (clone_a / ".git" / "rebase-apply").exists()
    assert git(clone_a, "rev-parse", "HEAD") == head_before


def test_pull_dirty_tracked_file_warns_on_diverged_and_ff_overwrite(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_b, "README.md", "remote change\n", "Remote README")
    git(clone_b, "push", "origin", "HEAD")

    # Fast-forward would overwrite dirty README.md
    readme = clone_a / "README.md"
    readme.write_text("local dirty\n", encoding="utf-8")
    ff_warning = sync.pull(clone_a)
    assert ff_warning is not None
    assert ff_warning.startswith("warning: could not sync with origin (")
    assert readme.read_text(encoding="utf-8") == "local dirty\n"

    # Diverged with dirty README.md (rebase refuses)
    _commit_file(clone_a, "other.txt", "x\n", "Local other")
    readme.write_text("local dirty\n", encoding="utf-8")
    rebase_warning = sync.pull(clone_a)
    assert rebase_warning is not None
    assert rebase_warning.startswith(
        "warning: could not sync with origin (rebase onto origin/main failed:"
    )
    assert readme.read_text(encoding="utf-8") == "local dirty\n"


def test_pull_detached_head_and_offline(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    git(clone, "checkout", "--detach", "HEAD")
    detached_warning = sync.pull(clone)
    assert (
        detached_warning == "warning: could not sync with origin (detached HEAD); using local data"
    )

    git(clone, "checkout", "main")
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    offline_warning = sync.pull(clone)
    assert offline_warning is not None
    assert offline_warning.startswith("warning: could not sync with origin (")
    assert offline_warning.endswith("); using local data")


def test_pull_unborn_branch_empty_and_nonempty_origin(tmp_path: Path) -> None:
    empty_bare = tmp_path / "empty.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(empty_bare)], check=True)
    unborn = make_repo(tmp_path / "unborn", origin=str(empty_bare))
    git(unborn, "symbolic-ref", "HEAD", "refs/heads/main")
    assert sync.pull(unborn) is None

    seeded = init_clone(tmp_path / "seeded")
    seeded_origin = tmp_path / "seeded.origin.git"
    assert seeded.exists()
    unborn_two = make_repo(tmp_path / "unborn_two", origin=str(seeded_origin))
    git(unborn_two, "symbolic-ref", "HEAD", "refs/heads/main")
    warning = sync.pull(unborn_two)
    assert warning is not None
    assert warning.startswith("warning: could not sync with origin (")


def test_pull_strips_control_chars_from_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")

    def fake_run_git(_cwd: Path, *args: str) -> str:
        if args[0] == "symbolic-ref":
            return "main"
        raise AoastError("remote:\x1b[31mboom\x00\r\nline")

    monkeypatch.setattr(sync, "run_git", fake_run_git)
    warning = sync.pull(clone)
    assert (
        warning == "warning: could not sync with origin (remote: [31mboom line); using local data"
    )


def test_publish_pathspec_identity_and_dash_subject(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    staged = clone / "staged.txt"
    staged.write_text("keep staged\n", encoding="utf-8")
    git(clone, "add", "staged.txt")

    note_file = clone / "memory" / "n1.md"
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text("body\n", encoding="utf-8")

    subject = "Store n1: --amend"
    assert sync.publish(clone, ["memory/n1.md"], subject) is None
    assert git(clone, "log", "-1", "--format=%s") == subject
    assert git(clone, "log", "-1", "--format=%an <%ae>") == "aoast <aoast@localhost>"
    assert git(clone, "status", "--short") == "A  staged.txt"
    assert git(clone, "rev-parse", "HEAD") == git(
        tmp_path / "clone.origin.git", "rev-parse", "refs/heads/main"
    )


@pytest.mark.parametrize(
    ("rel_path", "message"),
    [
        ("-p", "Store n1: x"),
        ("../x", "Store n1: x"),
        ("/etc/x", "Store n1: x"),
        ("memory/n1.md", "--amend"),
        ("memory/n1.md", "Store n1: x\ny"),
        ("memory/n1.md", ""),
    ],
)
def test_publish_refuses_unsafe_path_or_message_without_running_git(
    tmp_path: Path, rel_path: str, message: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    head = git(clone, "rev-parse", "HEAD")

    warning = sync.publish(clone, [rel_path], message)

    assert warning == (
        "warning: saved locally but not pushed (commit: refusing an unsafe path or commit message)"
    )
    assert git(clone, "rev-parse", "HEAD") == head
    assert git(clone, "status", "--short") == ""


def test_publish_keeps_configured_identity_and_skips_unchanged_commit(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    git(clone, "config", "--local", "user.name", "Alice")
    git(clone, "config", "--local", "user.email", "alice@example.com")

    target = clone / "memory" / "n2.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("body\n", encoding="utf-8")
    assert sync.publish(clone, ["memory/n2.md"], "Store n2") is None
    assert git(clone, "log", "-1", "--format=%an <%ae>") == "Alice <alice@example.com>"

    _commit_file(clone, "earlier.txt", "e\n", "Earlier unpushed")
    head_before = git(clone, "rev-parse", "HEAD")
    assert sync.publish(clone, ["memory/n2.md"], "No-op") is None
    assert git(clone, "rev-parse", "HEAD") == head_before
    assert git(tmp_path / "clone.origin.git", "rev-parse", "refs/heads/main") == head_before


def test_publish_retries_after_pull_and_limits_to_two_pushes(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_b, "b.txt", "b\n", "B first")
    git(clone_b, "push", "origin", "HEAD")

    file_a = clone_a / "memory" / "a.md"
    file_a.parent.mkdir(parents=True, exist_ok=True)
    file_a.write_text("a\n", encoding="utf-8")
    assert sync.publish(clone_a, ["memory/a.md"], "A second") is None
    assert git(clone_a, "rev-list", "--count", "origin/main..HEAD") == "0"

    # Hook that rejects every push and logs attempts
    attempts_log = tmp_path / "push_attempts.log"
    hook = origin / "hooks" / "pre-receive"
    hook.write_text(f"#!/bin/sh\necho attempt >> {attempts_log}\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    file_a.write_text("a2\n", encoding="utf-8")
    warning = sync.publish(clone_a, ["memory/a.md"], "A third")
    assert warning is not None
    assert warning.startswith("warning: saved locally but not pushed (push:")
    assert attempts_log.read_text(encoding="utf-8").splitlines() == ["attempt", "attempt"]


def test_publish_offline_then_next_publish_pushes_both(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    origin = tmp_path / "clone.origin.git"
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))

    f1 = clone / "memory" / "n1.md"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text("one\n", encoding="utf-8")
    warning = sync.publish(clone, ["memory/n1.md"], "First offline")
    assert warning is not None
    assert warning.startswith("warning: saved locally but not pushed (push:")

    git(clone, "remote", "set-url", "origin", str(origin))
    f2 = clone / "memory" / "n2.md"
    f2.write_text("two\n", encoding="utf-8")
    assert sync.publish(clone, ["memory/n2.md"], "Second online") is None
    assert git(clone, "rev-list", "--count", "origin/main..HEAD") == "0"


def test_push_pending_pushes_ahead_retries_and_warns(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    _commit_file(clone_a, "memory/a.md", "a\n", "Offline A")
    _commit_file(clone_b, "memory/b.md", "b\n", "Online B")
    git(clone_b, "push", "origin", "HEAD")

    # push_pending pushes ahead commit after one pull-and-retry
    assert sync.push_pending(clone_a) is None
    assert git(clone_a, "rev-list", "--count", "origin/main..HEAD") == "0"
    assert git(origin, "rev-parse", "refs/heads/main") == git(clone_a, "rev-parse", "HEAD")

    # When remote is unreachable, push_pending returns the standard warning
    _commit_file(clone_a, "memory/a2.md", "a2\n", "Offline A2")
    origin_off = tmp_path / "origin.off"
    origin.rename(origin_off)
    warning = sync.push_pending(clone_a)
    origin_off.rename(origin)
    assert warning is not None
    assert warning.startswith("warning: saved locally but not pushed (push:")


def test_publish_reports_add_and_commit_step_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    add_warning = sync.publish(clone, ["does/not/exist.md"], "Missing")
    assert add_warning is not None
    assert add_warning.startswith("warning: saved locally but not pushed (add:")

    def fake_run_git(_cwd: Path, *args: str) -> str:
        if args[0] == "add":
            return ""
        if args[0] == "status":
            return "A  memory/x.md"
        if args[0] == "config":
            return "t@t"
        raise AoastError("commit exploded")

    monkeypatch.setattr(sync, "run_git", fake_run_git)
    commit_warning = sync.publish(clone, ["memory/x.md"], "Msg")
    assert commit_warning == "warning: saved locally but not pushed (commit: commit exploded)"


def test_clean_reason_sanitizes_and_truncates() -> None:
    dirty = "a\x1b[31m\x00\r\u2028\u2029   b"
    assert sync.clean_reason(dirty) == "a [31m b"

    exact = "x" * 300
    assert sync.clean_reason(exact) == exact
    assert len(sync.clean_reason("y" * 301)) == 300
    assert sync.clean_reason("y" * 301).endswith("...")

    long_line = sync.clean_reason("z" * 1000)
    assert len(long_line) <= 300
    assert long_line.endswith("...")


def test_hold_blocks_second_hold_even_when_pull_tracks_aoast_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone_a = init_clone(tmp_path / "a")
    clone_b = clone_origin(tmp_path / "a.origin.git", tmp_path / "b")

    lock_file = clone_b / ".aoast" / "lock"
    lock_file.write_text("tracked\n", encoding="utf-8")
    git(clone_b, "add", "-f", ".aoast/lock")
    git(clone_b, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Track lock")
    git(clone_b, "push", "origin", "HEAD")

    monkeypatch.setattr(lock, "LOCK_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(lock, "LOCK_POLL_SECONDS", 0.01)

    with lock.hold(clone_a):
        assert not (clone_a / ".aoast" / "lock").exists()
        assert sync.pull(clone_a) is None
        assert (clone_a / ".aoast" / "lock").exists()
        with pytest.raises(
            AoastError,
            match="another aoast command is running in this repository; try again in a moment",
        ):
            with lock.hold(clone_a):
                pass


def test_bridge_mode_pull_and_publish_run_no_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aoast import gitsync

    plain = tmp_path / "plain"
    (plain / ".aoast").mkdir(parents=True)

    def fail_git(*_a: object, **_kw: object) -> object:
        raise AssertionError("git must not run in bridge mode")

    monkeypatch.setattr(sync, "run_git", fail_git)
    monkeypatch.setattr(gitsync, "run_git", fail_git)
    monkeypatch.setattr(subprocess, "run", fail_git)

    assert sync.pull(plain) is None
    assert (
        sync.publish(plain, ["memory/x.md"], "Store x")
        == "warning: saved locally, not synced yet (bridge mode: the bridge must run ./aoast sync plan)"
    )
