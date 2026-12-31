"""Test helper that builds a git clone and drives the launcher."""

import json
from pathlib import Path
import subprocess

from bridge_fake import FakeBridge
from retrieval_bench.scratch import init_clone as init_clone
from retrieval_bench.scratch import make_repo as make_repo


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def clone_origin(origin: Path, dest: Path) -> Path:
    subprocess.run(["git", "clone", "-q", str(origin), str(dest)], check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=dest, check=True)
    return dest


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


def short_id(stdout: str) -> str:
    first_line = stdout.splitlines()[0]
    assert first_line.startswith(("Stored ", "Added "))
    return first_line.split()[1].rstrip(":")


def _write_bootstrap_files(fb: FakeBridge, entries: list[dict[str, object]]) -> None:
    for entry in entries:
        rel_path = str(entry["path"])
        if rel_path.startswith("memory/"):
            continue
        dest = fb.workspace / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(fb.read_blob(str(entry["sha"])))
        if entry["mode"] == "100755":
            dest.chmod(0o755)


def bridge_pull(fb: FakeBridge, work: Path, *, bootstrap: bool = False) -> None:
    work.mkdir(parents=True, exist_ok=True)
    tree = fb.fetch_tree()
    if bootstrap:
        entries = tree["entries"]
        assert isinstance(entries, list)
        _write_bootstrap_files(fb, entries)
    tree_file = work / "tree.json"
    tree_file.write_text(json.dumps(tree), encoding="utf-8")
    need_res = run_aoast(fb.workspace, "sync", "need", str(tree_file))
    assert need_res.returncode == 0, need_res.stderr
    staging = work / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    for sha in json.loads(need_res.stdout)["fetch"]:
        (staging / sha).write_bytes(fb.read_blob(sha))
    apply_res = run_aoast(fb.workspace, "sync", "apply", str(tree_file), str(staging))
    assert apply_res.returncode == 0, apply_res.stderr


def bridge_push(fb: FakeBridge) -> str:
    plan_res = run_aoast(fb.workspace, "sync", "plan")
    assert plan_res.returncode == 0, plan_res.stderr
    commit = fb.push(json.loads(plan_res.stdout))
    done_res = run_aoast(fb.workspace, "sync", "done", commit)
    assert done_res.returncode == 0, done_res.stderr
    return commit
