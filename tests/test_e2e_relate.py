"""End-to-end tests for typed note relations through the installed `./aoast` launcher."""

from pathlib import Path

from bridge_fake import FakeBridge
from helpers import bridge_pull, bridge_push, clone_origin, git, init_clone, run_aoast, short_id
import pytest


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    clone = init_clone(tmp_path / "clone", via_subprocess=True)
    return tmp_path / "clone.origin.git", clone


def test_relate_git_noop_rebuild_and_unrelate_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    s1 = run_aoast(clone_a, "store", "Note One", "--body", "alpha")
    s2 = run_aoast(clone_a, "store", "Note Two", "--body", "beta")
    s3 = run_aoast(clone_a, "store", "Note Three", "--body", "gamma")
    p1, p2, p3 = short_id(s1.stdout), short_id(s2.stdout), short_id(s3.stdout)

    r1 = run_aoast(clone_a, "relate", p1, p2, "--kind", "rationale", "--why", "why one")
    assert r1.returncode == 0
    assert f"Related {p1} -> {p2} (rationale): Note One" in r1.stdout
    r2 = run_aoast(clone_a, "relate", p1, p3)
    assert r2.returncode == 0
    assert f"Related {p1} -> {p3} (related): Note One" in r2.stdout

    head_before_noop = git(clone_a, "rev-parse", "HEAD")
    noop = run_aoast(clone_a, "relate", p3, p1)
    assert noop.returncode == 0
    assert f"Already related: {p3} and {p1}" in noop.stdout
    assert git(clone_a, "rev-parse", "HEAD") == head_before_noop

    g1 = run_aoast(clone_a, "get", p1)
    g2 = run_aoast(clone_a, "get", p2)
    assert f"rationale: {p2} Note Two - why one" in g1.stdout
    assert f"related: {p3} Note Three" in g1.stdout
    assert f"rationale for: {p1} Note One - why one" in g2.stdout

    (clone_a / ".aoast" / "index.db").unlink()
    assert run_aoast(clone_a, "get", p1).stdout == g1.stdout
    assert run_aoast(clone_a, "get", p2).stdout == g2.stdout

    clone_b = clone_origin(origin, tmp_path / "b")
    assert run_aoast(clone_b, "get", p1).stdout == g1.stdout
    assert run_aoast(clone_b, "get", p2).stdout == g2.stdout

    unrel = run_aoast(clone_a, "unrelate", p1, p2)
    assert unrel.returncode == 0
    assert f"Unrelated {p1} and {p2}" in unrel.stdout
    assert f"rationale for: {p1}" not in run_aoast(clone_a, "get", p2).stdout


def test_relate_bridge_round_trip_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, _clone = workspace
    plain_a = tmp_path / "plain_a"
    plain_a.mkdir()
    fb_a = FakeBridge(origin, plain_a)
    bridge_pull(fb_a, tmp_path / "work_a", bootstrap=True)

    s1 = run_aoast(plain_a, "store", "Bridge A", "--body", "cobalt")
    s2 = run_aoast(plain_a, "store", "Bridge B", "--body", "nickel")
    p1, p2 = short_id(s1.stdout), short_id(s2.stdout)
    res = run_aoast(plain_a, "relate", p1, p2, "--kind", "evidence", "--why", "bench")
    assert res.returncode == 0
    bridge_push(fb_a)

    plain_b = tmp_path / "plain_b"
    plain_b.mkdir()
    bridge_pull(FakeBridge(origin, plain_b), tmp_path / "work_b", bootstrap=True)
    assert f"evidence: {p2} Bridge B - bench" in run_aoast(plain_b, "get", p1).stdout
    assert f"evidence for: {p1} Bridge A - bench" in run_aoast(plain_b, "get", p2).stdout


def test_relate_two_clones_duplicate_pair_and_single_commit_unrelate_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    s_a = run_aoast(clone_a, "store", "Note A", "--body", "body a")
    s_b = run_aoast(clone_a, "store", "Note B", "--body", "body b")
    p_a, p_b = short_id(s_a.stdout), short_id(s_b.stdout)
    clone_b = clone_origin(origin, tmp_path / "b")

    origin_bak = origin.with_name("clone.origin.bak")
    origin.rename(origin_bak)
    assert run_aoast(clone_a, "relate", p_a, p_b).returncode == 0
    origin_bak.rename(origin)

    assert run_aoast(clone_b, "relate", p_b, p_a).returncode == 0
    chk = run_aoast(clone_a, "check")
    assert chk.returncode == 0
    assert "No problems." in chk.stdout

    assert run_aoast(clone_b, "get", p_a).stdout.count(f"related: {p_b} Note B") == 1
    assert run_aoast(clone_b, "get", p_b).stdout.count(f"related: {p_a} Note A") == 1

    commits_before = int(git(clone_a, "rev-list", "--count", "HEAD"))
    assert run_aoast(clone_a, "unrelate", p_b, p_a).returncode == 0
    assert int(git(clone_a, "rev-list", "--count", "HEAD")) == commits_before + 1
    changed = git(clone_a, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()
    assert len(changed) == 2

    assert "related:" not in run_aoast(clone_b, "get", p_a).stdout
    assert "related:" not in run_aoast(clone_b, "get", p_b).stdout
