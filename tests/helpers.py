"""Test helper that builds a git clone."""

from pathlib import Path
import subprocess

from aoast.scaffold import init_repo


def make_repo(path: Path, origin: str | None = "git@github.com:u/demo.git") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    if origin is not None:
        subprocess.run(["git", "remote", "add", "origin", origin], cwd=path, check=True)
    return path


def init_clone(path: Path) -> Path:
    repo = make_repo(path)
    init_repo(repo)
    return repo
