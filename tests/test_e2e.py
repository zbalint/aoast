"""End-to-end tests driving the installed `./aoast` launcher out of process."""

from pathlib import Path
import subprocess

from helpers import clone_origin, git, init_clone
import pytest


def run_aoast(clone: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(clone / "aoast"), *args],
        cwd=clone.parent if cwd is None else cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _short_id(stdout: str) -> str:
    first_line = stdout.splitlines()[0]
    assert first_line.startswith("Stored ")
    return first_line.split()[1].rstrip(":")


@pytest.fixture()
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    clone = init_clone(tmp_path / "clone", via_subprocess=True)
    return tmp_path / "clone.origin.git", clone


def test_store_then_get(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    stored = run_aoast(clone, "store", "Hello", "--body", "World", "--tag", "t1")
    assert stored.returncode == 0
    prefix = _short_id(stored.stdout)

    got = run_aoast(clone, "get", prefix)
    assert got.returncode == 0
    assert "title: Hello\n" in got.stdout
    assert "tags: t1\n" in got.stdout
    assert "\nWorld\n" in got.stdout

    assert git(origin, "log", "-1", "--format=%s", "main").startswith(f"Store {prefix}:")
    tree_files = git(origin, "ls-tree", "-r", "--name-only", "main", "memory").splitlines()
    assert len(tree_files) == 1
    assert tree_files[0].startswith(f"memory/{prefix}")


def test_two_clones_linear_sync(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    res_a = run_aoast(clone_a, "store", "From A", "--body", "Body A")
    assert res_a.returncode == 0
    prefix_a = _short_id(res_a.stdout)

    res_b = run_aoast(clone_b, "store", "From B", "--body", "Body B")
    assert res_b.returncode == 0
    prefix_b = _short_id(res_b.stdout)

    got_a_from_b = run_aoast(clone_b, "get", prefix_a)
    assert got_a_from_b.returncode == 0
    assert "title: From A\n" in got_a_from_b.stdout

    got_b_from_a = run_aoast(clone_a, "get", prefix_b)
    assert got_b_from_a.returncode == 0
    assert "title: From B\n" in got_b_from_a.stdout

    assert git(origin, "log", "--merges", "--oneline", "main") == ""
    subjects = git(origin, "log", "--format=%s", "main").splitlines()
    assert any(s.startswith(f"Store {prefix_a}:") for s in subjects)
    assert any(s.startswith(f"Store {prefix_b}:") for s in subjects)


def test_offline_store_then_reconnect(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)

    offline = run_aoast(clone, "store", "Offline", "--body", "Local")
    assert offline.returncode == 0
    assert "warning: could not sync with origin" in offline.stderr
    assert "warning: saved locally but not pushed" in offline.stderr
    prefix = _short_id(offline.stdout)
    assert len(list((clone / "memory").glob(f"{prefix}*.md"))) == 1
    assert run_aoast(clone, "get", prefix).returncode == 0

    origin_off.rename(origin)
    online = run_aoast(clone, "store", "Online", "--body", "Synced")
    assert online.returncode == 0
    assert online.stderr == ""
    prefix_online = _short_id(online.stdout)

    subjects = git(origin, "log", "--format=%s", "main").splitlines()
    assert any(s.startswith(f"Store {prefix}:") for s in subjects)
    assert any(s.startswith(f"Store {prefix_online}:") for s in subjects)
    assert len(git(origin, "ls-tree", "--name-only", "main", "memory/").splitlines()) == 2


def test_conflict_aborts_rebase_and_keeps_local_commit(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    offline_cfg = run_aoast(clone_b, "config", "set", "timezone", "Asia/Tokyo")
    assert offline_cfg.returncode == 0
    assert "warning: saved locally but not pushed" in offline_cfg.stderr

    origin_off.rename(origin)
    online_cfg = run_aoast(clone_a, "config", "set", "timezone", "America/New_York")
    assert online_cfg.returncode == 0

    diverged = run_aoast(clone_b, "store", "X", "--body", "y")
    assert diverged.returncode == 0
    assert "warning: could not sync with origin (rebase onto origin/main failed" in diverged.stderr
    assert "warning: saved locally but not pushed" in diverged.stderr
    assert git(clone_b, "status", "--porcelain") == ""
    assert not (clone_b / ".git" / "rebase-merge").exists()
    assert "Asia/Tokyo" in git(clone_b, "log", "--format=%s")

    origin_subjects = git(origin, "log", "--format=%s", "main")
    assert "America/New_York" in origin_subjects
    assert "Asia/Tokyo" not in origin_subjects
    origin_config = git(origin, "show", "main:.aoast/config.toml")
    assert "America/New_York" in origin_config
    assert "Asia/Tokyo" not in origin_config


def test_concurrent_stores_on_one_clone(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    procs = [
        subprocess.Popen(
            [str(clone / "aoast"), "store", f"Note {i}", "--body", f"Body {i}"],
            cwd=clone.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(8)
    ]
    results = [(*proc.communicate(timeout=60), proc.returncode) for proc in procs]

    assert all(code == 0 and err == "" for _, err, code in results)
    prefixes = [_short_id(out) for out, _, _ in results]
    assert len(list((clone / "memory").glob("*.md"))) == 8
    assert all(run_aoast(clone, "get", prefix).returncode == 0 for prefix in prefixes)
    assert git(clone, "status", "--porcelain") == ""
    store_commits = [
        s for s in git(origin, "log", "--format=%s", "main").splitlines() if s.startswith("Store ")
    ]
    assert len(store_commits) == 8


def test_failure_contracts(workspace: tuple[Path, Path]) -> None:
    _, clone = workspace

    bad_get = run_aoast(clone, "get", "bad")
    assert bad_get.returncode == 1
    assert bad_get.stderr.startswith("error:")
    assert bad_get.stdout == ""

    unknown = run_aoast(clone, "unknown-cmd")
    assert unknown.returncode == 2

    empty_title = run_aoast(clone, "store", "", "--body", "x")
    assert empty_title.returncode != 0
    assert list((clone / "memory").glob("*.md")) == []
    assert git(clone, "status", "--porcelain") == ""
    assert git(clone, "rev-list", "--count", "HEAD") == "1"


def test_launcher_cwd_independence(workspace: tuple[Path, Path]) -> None:
    _, clone = workspace
    stored = run_aoast(clone, "store", "Hello", "--body", "World", "--tag", "t1")
    assert stored.returncode == 0
    prefix = _short_id(stored.stdout)

    from_parent = run_aoast(clone, "get", prefix, cwd=clone.parent)
    from_root = run_aoast(clone, "get", prefix, cwd=Path("/"))
    assert from_parent.returncode == 0
    assert from_root.returncode == 0
    assert from_root.stdout == from_parent.stdout
    assert "title: Hello\n" in from_root.stdout
