"""Local git command execution for aoast."""

from pathlib import Path

# Local git invocation only.
import subprocess  # nosec B404

from aoast.errors import AoastError

GIT_TIMEOUT_SECONDS = 30


def run_git(cwd: Path, *args: str) -> str:
    """Run a local git command and return stripped stdout, or raise AoastError."""
    try:
        # Fixed git binary with argument list, no shell.
        result = subprocess.run(  # nosec B603, B607
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise AoastError("git executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise AoastError(f"git command timed out after {GIT_TIMEOUT_SECONDS}s") from exc

    if result.returncode != 0:
        stderr_text = result.stderr.decode("utf-8", errors="replace").strip()
        detail = stderr_text or f"git {args[0]} failed with exit code {result.returncode}"
        raise AoastError(detail)

    try:
        return result.stdout.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise AoastError("git printed output that is not valid UTF-8") from exc
