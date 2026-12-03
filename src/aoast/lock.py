"""Repository-level advisory locking on the .aoast directory."""

from collections.abc import Iterator
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import time

from aoast.errors import AoastError

LOCK_TIMEOUT_SECONDS = 150.0
LOCK_POLL_SECONDS = 0.05


def _open_lock_dir(lock_dir: Path) -> int:
    """Open `.aoast` without following symlinks, or raise `AoastError`."""
    try:
        return os.open(lock_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise AoastError(f"cannot open lock directory {lock_dir}: {detail}") from exc


def _acquire(fd: int) -> None:
    """Acquire an exclusive non-blocking flock on `fd` within `LOCK_TIMEOUT_SECONDS`."""
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            # shortcut: fcntl.flock is Linux/macOS only; add msvcrt.locking if Windows becomes a target.
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                raise AoastError(
                    "another aoast command is running in this repository; try again in a moment"
                ) from exc
            time.sleep(LOCK_POLL_SECONDS)


@contextmanager
def hold(root: Path) -> Iterator[None]:
    """Hold an exclusive lock on `<root>/.aoast` for the duration of a command."""
    fd = _open_lock_dir(root / ".aoast")
    try:
        _acquire(fd)
        yield
    finally:
        os.close(fd)
