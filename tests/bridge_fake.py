"""Fake GitHub-connector bridge backed by a local bare git repository."""

from dataclasses import dataclass
import hashlib
from pathlib import Path
import subprocess


def _blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


@dataclass(frozen=True)
class _TreeEntry:
    mode: str
    sha: str


class FakeBridge:
    """Simulates a remote GitHub connector against a local bare git repository."""

    def __init__(self, bare_repo: Path, workspace: Path, branch: str = "main") -> None:
        self.bare_repo = bare_repo
        self.workspace = workspace
        self.branch = branch

    def _git(self, *args: str, stdin_bytes: bytes | None = None) -> bytes:
        res = subprocess.run(
            ["git", *args],
            cwd=self.bare_repo,
            input=stdin_bytes,
            capture_output=True,
            check=False,
        )
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or f"git {' '.join(args)} failed")
        return res.stdout

    def fetch_tree(self) -> dict[str, object]:
        """Return a tree JSON dict matching the bridge protocol for the current head."""
        ref = f"refs/heads/{self.branch}"
        commit = self._git("rev-parse", ref).decode("utf-8").strip()
        raw = self._git("ls-tree", "-r", "-l", "-z", commit)
        entries: list[dict[str, object]] = []
        for item in raw.split(b"\x00"):
            if not item:
                continue
            meta, path_bytes = item.split(b"\t", 1)
            mode, _kind, sha, size_text = meta.decode("utf-8").split()
            entries.append(
                {
                    "path": path_bytes.decode("utf-8"),
                    "mode": mode,
                    "sha": sha,
                    "size": int(size_text),
                }
            )
        return {"commit": commit, "entries": entries}

    def read_blob(self, sha: str) -> bytes:
        """Read raw blob bytes by object sha from the bare repository."""
        return self._git("cat-file", "blob", sha)

    def _base_entries(self, base_commit: str) -> dict[str, _TreeEntry]:
        raw = self._git("ls-tree", "-r", "-z", base_commit)
        entries: dict[str, _TreeEntry] = {}
        for item in raw.split(b"\x00"):
            if not item:
                continue
            meta, path_bytes = item.split(b"\t", 1)
            mode, _kind, sha = meta.decode("utf-8").split()
            entries[path_bytes.decode("utf-8")] = _TreeEntry(mode=mode, sha=sha)
        return entries

    def _write_tree(self, entries: dict[str, _TreeEntry]) -> str:
        files: dict[str, _TreeEntry] = {}
        subdirs: dict[str, dict[str, _TreeEntry]] = {}
        for path, entry in entries.items():
            if "/" not in path:
                files[path] = entry
            else:
                head, rest = path.split("/", 1)
                subdirs.setdefault(head, {})[rest] = entry
        lines: list[str] = []
        for name, entry in files.items():
            lines.append(f"{entry.mode} blob {entry.sha}\t{name}")
        for name, sub_entries in subdirs.items():
            sub_sha = self._write_tree(sub_entries)
            lines.append(f"040000 tree {sub_sha}\t{name}")
        lines.sort()
        payload = ("\n".join(lines) + "\n").encode("utf-8") if lines else b""
        return self._git("mktree", stdin_bytes=payload).decode("utf-8").strip()

    def push(self, plan: dict[str, object]) -> str:
        """Apply `plan` onto the bare repo if `base` is still the branch head."""
        base = str(plan["base"])
        message = str(plan["message"])
        changes = plan["changes"]
        assert isinstance(changes, list)
        entries = self._base_entries(base)
        for change in changes:
            path = str(change["path"])
            if change["op"] == "delete":
                entries.pop(path, None)
                continue
            data = (self.workspace / path).read_bytes()
            if _blob_sha(data) != change["sha"]:
                raise RuntimeError(f"local file changed after plan: {path}")
            sha = (
                self._git("hash-object", "-w", "--stdin", stdin_bytes=data).decode("utf-8").strip()
            )
            entries[path] = _TreeEntry(mode=str(change["mode"]), sha=sha)
        tree_sha = self._write_tree(entries)
        new_commit = (
            self._git(
                "-c",
                "user.name=bridge",
                "-c",
                "user.email=bridge@localhost",
                "commit-tree",
                tree_sha,
                "-p",
                base,
                "-m",
                message,
            )
            .decode("utf-8")
            .strip()
        )
        self._git("update-ref", f"refs/heads/{self.branch}", new_commit, base)
        return new_commit
