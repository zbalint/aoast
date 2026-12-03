"""Local git command execution for aoast."""

import os
from pathlib import Path

# Local git invocation only.
import subprocess  # nosec B404

from aoast.errors import AoastError

GIT_TIMEOUT_SECONDS = 30


def _exec_git(cwd: Path, args: tuple[str, ...]) -> subprocess.CompletedProcess[bytes]:
    """Execute git with `args` in `cwd` and map OS/timeout errors to `AoastError`."""
    try:
        # Fixed git binary with argument list, no shell.
        return subprocess.run(  # nosec B603, B607
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            check=False,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise AoastError("git executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise AoastError(f"git command timed out after {GIT_TIMEOUT_SECONDS}s") from exc


def _decode_stdout(stdout: bytes) -> str:
    """Decode git stdout strictly as UTF-8 and strip surrounding whitespace."""
    try:
        return stdout.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise AoastError("git printed output that is not valid UTF-8") from exc


def run_git(cwd: Path, *args: str) -> str:
    """Run a local git command and return stripped stdout, or raise AoastError."""
    result = _exec_git(cwd, args)
    if result.returncode != 0:
        stderr_text = result.stderr.decode("utf-8", errors="replace").strip()
        detail = stderr_text or f"git {args[0]} failed with exit code {result.returncode}"
        raise AoastError(detail)
    return _decode_stdout(result.stdout)
