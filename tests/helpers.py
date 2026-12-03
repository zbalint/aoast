"""Test helper that builds a git clone."""

import os
from pathlib import Path
import subprocess
import sys

from aoast.scaffold import init_repo

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")


def make_repo(path: Path, origin: str | None = "git@github.com:u/demo.git") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    if origin is not None:
        subprocess.run(["git", "remote", "add", "origin", origin], cwd=path, check=True)
    return path


def init_clone(path: Path, *, via_subprocess: bool = False) -> Path:
    origin = path.parent / f"{path.name}.origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(origin)], check=True)
    repo = make_repo(path, origin=str(origin))
    if via_subprocess:
        env = {**os.environ, "PYTHONPATH": _SRC_DIR}
        subprocess.run(
            [sys.executable, "-m", "aoast", "init", str(repo)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
    else:
        init_repo(repo)
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "Add aoast"],
        cwd=repo,
        check=True,
    )
    subprocess.run(["git", "push", "-q", "origin", "HEAD"], cwd=repo, check=True)
    return repo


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
