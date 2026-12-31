"""End-to-end tests for opt-in usage logging through the launcher (spec 10)."""

import json
from pathlib import Path

from bridge_fake import FakeBridge

from helpers import bridge_pull, git, init_clone, run_aoast, short_id


def test_e2e_usage_lifecycle_and_git_ignore(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    s1 = run_aoast(clone, "store", "Zirconium note", "--tags", "ops", "--body", "UniqueBodyToken")
    assert s1.returncode == 0, s1.stderr
    sid = short_id(s1.stdout)

    assert run_aoast(clone, "usage", "on", "--days", "5").returncode == 0
    assert run_aoast(clone, "search", "Zirconium", "--tag", "ops").returncode == 0
    assert run_aoast(clone, "get", sid).returncode == 0
    assert run_aoast(clone, "recent", "--limit", "5").returncode == 0

    show_res = run_aoast(clone, "usage", "show")
    assert show_res.returncode == 0, show_res.stderr
    lines = show_res.stdout.splitlines()
    assert len(lines) == 3
    assert "  search  " in lines[0]
    assert '"Zirconium"' in lines[0]
    assert sid in lines[0]
    assert f"  get  {sid}" in lines[1]
    assert "  recent  " in lines[2]
    assert sid in lines[2]

    status_res = run_aoast(clone, "usage", "status")
    assert status_res.returncode == 0
    assert "Usage logging: on until " in status_res.stdout
    assert "Log: 3 events, " in status_res.stdout

    assert git(clone, "status", "--porcelain") == ""
    assert git(clone, "check-ignore", "-q", ".aoast/usage/events.jsonl") == ""
    assert git(clone, "check-ignore", "-q", ".aoast/usage/.gitignore") == ""
    git(clone, "add", "-A")
    assert git(clone, "status", "--porcelain") == ""
    assert run_aoast(clone, "usage", "off").returncode == 0
    assert run_aoast(clone, "search", "Zirconium").returncode == 0
    assert len(run_aoast(clone, "usage", "show").stdout.splitlines()) == 3
    assert run_aoast(clone, "usage", "clear").returncode == 0
    assert run_aoast(clone, "usage", "show").stdout == "No usage events.\n"


def test_e2e_usage_bridge_plan_excludes_usage_dir(tmp_path: Path) -> None:
    init_clone(tmp_path / "seed")
    fb = FakeBridge(bare_repo=tmp_path / "seed.origin.git", workspace=tmp_path / "bridge")
    bridge_pull(fb, tmp_path / "work", bootstrap=True)

    assert run_aoast(fb.workspace, "usage", "on").returncode == 0
    s1 = run_aoast(fb.workspace, "store", "Bridge note", "--body", "BridgeBodyToken")
    assert s1.returncode == 0, s1.stderr
    assert run_aoast(fb.workspace, "search", "Bridge").returncode == 0

    plan_res = run_aoast(fb.workspace, "sync", "plan")
    assert plan_res.returncode == 0, plan_res.stderr
    plan = json.loads(plan_res.stdout)
    paths = [entry["path"] for entry in plan.get("changes", [])]
    assert not any(".aoast/usage" in p for p in paths)


def test_e2e_usage_symlink_failure_still_returns_results(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    s1 = run_aoast(clone, "store", "Quartz note", "--body", "QuartzBodyToken")
    assert s1.returncode == 0, s1.stderr
    assert run_aoast(clone, "usage", "on").returncode == 0

    log_path = clone / ".aoast" / "usage" / "events.jsonl"
    log_path.symlink_to(tmp_path / "nonexistent")

    res = run_aoast(clone, "search", "Quartz")
    assert res.returncode == 0
    assert "Quartz note" in res.stdout
    assert "warning: usage log not written:" in res.stderr


def test_e2e_usage_endless_and_finite_window(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "repo")
    s1 = run_aoast(clone, "store", "Nickel note", "--body", "NickelBodyToken")
    assert s1.returncode == 0, s1.stderr

    on_res = run_aoast(clone, "usage", "on")
    assert on_res.returncode == 0, on_res.stderr
    assert on_res.stdout == (
        "Usage logging is on until turned off (./aoast usage off). Log: .aoast/usage/events.jsonl\n"
    )
    status_res = run_aoast(clone, "usage", "status")
    assert status_res.returncode == 0, status_res.stderr
    assert "Usage logging: on until turned off" in status_res.stdout

    assert run_aoast(clone, "search", "Nickel").returncode == 0
    show_before = run_aoast(clone, "usage", "show")
    assert show_before.returncode == 0, show_before.stderr
    assert len(show_before.stdout.splitlines()) == 1
    assert '"Nickel"' in show_before.stdout

    days_res = run_aoast(clone, "usage", "on", "--days", "90")
    assert days_res.returncode == 0, days_res.stderr
    assert "(90 days)" in days_res.stdout
    show_after = run_aoast(clone, "usage", "show")
    assert show_after.returncode == 0, show_after.stderr
    assert show_after.stdout == show_before.stdout


def test_e2e_non_utf8_argv_query_logged_escaped(tmp_path: Path) -> None:
    import subprocess

    clone = init_clone(tmp_path / "repo")
    assert run_aoast(clone, "usage", "on").returncode == 0
    res = subprocess.run(
        [bytes(clone / "aoast"), b"search", b"bad\xe2query"],
        cwd=clone.parent,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert res.returncode == 0
    raw = (clone / ".aoast" / "usage" / "events.jsonl").read_text(encoding="ascii")
    assert "\\udce2" in raw
