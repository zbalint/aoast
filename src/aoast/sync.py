"""Git synchronization (pull and publish) against origin."""

from collections.abc import Sequence
from pathlib import Path
import re
import unicodedata

from aoast import bridge
from aoast.errors import AoastError
from aoast.gitsync import run_git

_BRIDGE_PUBLISH_WARNING = (
    "warning: saved locally, not synced yet (bridge mode: the bridge must run ./aoast sync plan)"
)

_CONTROL_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})
_MAX_REASON_CHARS = 300
_TRUNCATED_SUFFIX = "..."
_SAFE_COMPONENT = r"\.?[A-Za-z0-9_][A-Za-z0-9_.-]*"
_SAFE_PATH = re.compile(rf"{_SAFE_COMPONENT}(?:/{_SAFE_COMPONENT})*")
_SAFE_MESSAGE = re.compile(r"[A-Za-z][^\x00-\x1f\x7f]*")
_FALLBACK_IDENTITY = ["-c", "user.name=aoast", "-c", "user.email=aoast@localhost"]


def clean_reason(text: str) -> str:
    """Sanitize git or remote text for terminal display and cap its length."""
    replaced = "".join(
        " " if unicodedata.category(ch) in _CONTROL_CATEGORIES else ch for ch in text
    )
    collapsed = re.sub(r" +", " ", replaced).strip()
    if len(collapsed) <= _MAX_REASON_CHARS:
        return collapsed
    return collapsed[: _MAX_REASON_CHARS - len(_TRUNCATED_SUFFIX)] + _TRUNCATED_SUFFIX


def _pull_warning(reason: str) -> str:
    return f"warning: could not sync with origin ({clean_reason(reason)}); using local data"


def _publish_warning(step: str, detail: str) -> str:
    return f"warning: saved locally but not pushed ({clean_reason(f'{step}: {detail}')})"


def _identity_args(root: Path) -> list[str]:
    try:
        email = run_git(root, "config", "user.email")
    except AoastError:
        return list(_FALLBACK_IDENTITY)
    return [] if email else list(_FALLBACK_IDENTITY)


def _rebase_onto(root: Path, branch: str, remote_ref: str) -> None:
    identity = _identity_args(root)
    try:
        run_git(root, *identity, "rebase", remote_ref)
    except AoastError as exc:
        reason = f"rebase onto origin/{branch} failed: {clean_reason(str(exc))}"
        try:
            run_git(root, "rebase", "--abort")
        except AoastError as abort_exc:
            reason = f"{reason}; abort failed: {clean_reason(str(abort_exc))}"
        raise AoastError(reason) from exc


def _merge_remote(root: Path, branch: str, remote_ref: str) -> None:
    behind = int(run_git(root, "rev-list", "--count", f"HEAD..{remote_ref}"))
    if behind == 0:
        return
    ahead = int(run_git(root, "rev-list", "--count", f"{remote_ref}..HEAD"))
    if ahead == 0:
        run_git(root, "merge", "--ff-only", remote_ref)
        return
    _rebase_onto(root, branch, remote_ref)


def pull(root: Path) -> str | None:
    """Fetch origin and fast-forward or rebase onto the current branch's remote ref."""
    if bridge.is_bridge(root):
        return None
    try:
        branch = run_git(root, "symbolic-ref", "--short", "-q", "HEAD")
    except AoastError:
        return _pull_warning("detached HEAD")

    remote_ref = f"refs/remotes/origin/{branch}"
    try:
        run_git(root, "fetch", "origin")
        found = run_git(root, "for-each-ref", "--format=%(refname)", remote_ref)
        if found != remote_ref:
            return None
        _merge_remote(root, branch, remote_ref)
    except AoastError as exc:
        return _pull_warning(str(exc))
    return None


def _commit(root: Path, rel_paths: Sequence[str], message: str) -> str | None:
    if not (_SAFE_MESSAGE.fullmatch(message) and all(_SAFE_PATH.fullmatch(p) for p in rel_paths)):
        return _publish_warning("commit", "refusing an unsafe path or commit message")
    try:
        run_git(root, "add", "--", *rel_paths)
    except AoastError as exc:
        return _publish_warning("add", str(exc))

    try:
        status = run_git(root, "status", "--porcelain", "--", *rel_paths)
        if not status:
            return None
        identity = _identity_args(root)
        run_git(root, *identity, "commit", "-m", message, "--", *rel_paths)
    except AoastError as exc:
        return _publish_warning("commit", str(exc))
    return None


def push_pending(root: Path) -> str | None:
    """Push pending local commits to origin with one pull-and-retry."""
    try:
        run_git(root, "push", "origin", "HEAD")
        return None
    except AoastError as first_exc:
        if pull(root) is not None:
            return _publish_warning("push", str(first_exc))
        try:
            run_git(root, "push", "origin", "HEAD")
            return None
        except AoastError as retry_exc:
            return _publish_warning("push", str(retry_exc))


def publish(root: Path, rel_paths: Sequence[str], message: str) -> str | None:
    """Stage and commit `rel_paths`, then push to origin with one pull-and-retry."""
    if bridge.is_bridge(root):
        return _BRIDGE_PUBLISH_WARNING
    commit_warning = _commit(root, rel_paths, message)
    if commit_warning is not None:
        return commit_warning
    return push_pending(root)
