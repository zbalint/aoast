import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

import aoast
from aoast import gitsync, scaffold
from aoast.errors import AoastError
from aoast.guide import GUIDE


@pytest.fixture(autouse=True)
def _isolate_git_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _make_repo(path: Path, origin: str | None = "git@github.com:u/demo.git") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    if origin is not None:
        subprocess.run(["git", "remote", "add", "origin", origin], cwd=path, check=True)
    return path


def _snapshot_tree(root: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if rel == ".git" or rel.startswith(".git/"):
            continue
        kind = "dir" if p.is_dir() and not p.is_symlink() else "file"
        entries.append((rel, kind))
    return entries


def _expected_package_files(pkg_dir: Path) -> dict[str, bytes]:
    expected: dict[str, bytes] = {}
    for p in sorted(pkg_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(pkg_dir)
        if "__pycache__" in rel.parts or p.suffix == ".pyc":
            continue
        expected[rel.as_posix()] = p.read_bytes()
    return expected


def test_init_creates_expected_layout_and_modes(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    result = scaffold.init_repo(repo)

    expected_pkg = {
        f".aoast/tool/aoast/{rel}" for rel in _expected_package_files(scaffold.PACKAGE_DIR)
    }
    expected_files = {
        "README.md",
        ".gitignore",
        "aoast",
        ".aoast/config.toml",
        ".aoast/manifest.json",
        *expected_pkg,
    }
    actual_files = {
        p.relative_to(repo).as_posix()
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(repo).parts
    }
    assert actual_files == expected_files
    assert set(result.created) == expected_files
    assert list(result.created) == sorted(result.created)

    launcher_mode = stat.S_IMODE((repo / "aoast").stat().st_mode)
    assert launcher_mode == 0o755
    for rel in actual_files - {"aoast"}:
        mode = stat.S_IMODE((repo / rel).stat().st_mode)
        assert (mode & 0o111) == 0


def test_manifest_lists_owned_files_with_matching_hashes(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    scaffold.init_repo(repo)

    manifest_raw = (repo / ".aoast/manifest.json").read_text(encoding="utf-8")
    manifest = json.loads(manifest_raw)
    assert manifest_raw == json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    assert manifest["version"] == aoast.__version__

    tool_files = {
        p.relative_to(repo).as_posix() for p in (repo / ".aoast/tool").rglob("*") if p.is_file()
    }
    expected_manifest_paths = {"aoast", *tool_files}
    assert set(manifest["files"]) == expected_manifest_paths

    for rel, digest in manifest["files"].items():
        actual_digest = hashlib.sha256((repo / rel).read_bytes()).hexdigest()
        assert digest == actual_digest


def test_package_copy_matches_real_package_and_skips_bytecode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_repo = _make_repo(tmp_path / "real")
    scaffold.init_repo(real_repo)
    expected_real = _expected_package_files(scaffold.PACKAGE_DIR)
    copied_real = {
        p.relative_to(real_repo / ".aoast/tool/aoast").as_posix(): p.read_bytes()
        for p in sorted((real_repo / ".aoast/tool/aoast").rglob("*"))
        if p.is_file()
    }
    assert copied_real == expected_real

    fake_pkg = tmp_path / "fake_pkg"
    tpl_dir = fake_pkg / "template"
    tpl_dir.mkdir(parents=True)
    for name in ("README.md", "first-message.txt", "gitignore", "config.toml", "launcher"):
        (tpl_dir / name).write_bytes((scaffold.PACKAGE_DIR / "template" / name).read_bytes())
    (fake_pkg / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (fake_pkg / "nested/__pycache__").mkdir(parents=True)
    (fake_pkg / "nested/__pycache__/x.pyc").write_bytes(b"pyc-bytes")
    (fake_pkg / "y.pyc").write_bytes(b"stray-pyc")

    monkeypatch.setattr(scaffold, "PACKAGE_DIR", fake_pkg)
    syn_repo = _make_repo(tmp_path / "synthetic")
    scaffold.init_repo(syn_repo)

    copied_syn = {
        p.relative_to(syn_repo / ".aoast/tool/aoast").as_posix()
        for p in (syn_repo / ".aoast/tool/aoast").rglob("*")
        if p.is_file()
    }
    expected_syn = {
        "mod.py",
        "template/README.md",
        "template/first-message.txt",
        "template/gitignore",
        "template/config.toml",
        "template/launcher",
    }
    assert copied_syn == expected_syn
    manifest = json.loads((syn_repo / ".aoast/manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["files"]) == {"aoast", *(f".aoast/tool/aoast/{p}" for p in expected_syn)}


def test_readme_and_first_message_substitutions(tmp_path: Path) -> None:
    url = "git@github.com:u/my-memory.git"
    repo = _make_repo(tmp_path / "repo", origin=url)
    result = scaffold.init_repo(repo)

    expected_msg = (
        (scaffold.PACKAGE_DIR / "template/first-message.txt")
        .read_text(encoding="utf-8")
        .replace("@@CLONE_URL@@", url)
    )
    assert result.first_message == expected_msg

    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "# my-memory\n" in readme
    assert url in readme
    assert "@@" not in readme
    assert expected_msg.removesuffix("\n") in readme


@pytest.mark.parametrize(
    ("url", "expected_name"),
    [
        ("git@github.com:u/name.git", "name"),
        ("https://github.com/u/name.git", "name"),
        ("https://github.com/u/name/", "name"),
        ("/srv/git/name", "name"),
    ],
)
def test_repo_name_derivation(tmp_path: Path, url: str, expected_name: str) -> None:
    repo = _make_repo(tmp_path / "repo", origin=url)
    scaffold.init_repo(repo)
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert readme.startswith(f"# {expected_name}\n")


def test_refuses_missing_path_or_file(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    with pytest.raises(AoastError, match="not a directory"):
        scaffold.init_repo(missing)
    assert not missing.exists()

    file_path = tmp_path / "plain.txt"
    file_path.write_text("hi", encoding="utf-8")
    with pytest.raises(AoastError, match="not a directory"):
        scaffold.init_repo(file_path)


def test_refuses_non_git_dir_and_subdir(tmp_path: Path) -> None:
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    before = _snapshot_tree(plain_dir)
    with pytest.raises(AoastError, match="not the root of a git repository"):
        scaffold.init_repo(plain_dir)
    assert _snapshot_tree(plain_dir) == before

    repo = _make_repo(tmp_path / "repo")
    sub = repo / "sub"
    sub.mkdir()
    before_repo = _snapshot_tree(repo)
    with pytest.raises(AoastError, match="not the root of a git repository"):
        scaffold.init_repo(sub)
    assert _snapshot_tree(repo) == before_repo


def test_refuses_missing_origin_empty_name_and_https_credentials(tmp_path: Path) -> None:
    no_origin = _make_repo(tmp_path / "no-origin", origin=None)
    before = _snapshot_tree(no_origin)
    with pytest.raises(AoastError, match="origin"):
        scaffold.init_repo(no_origin)
    assert _snapshot_tree(no_origin) == before

    slash_origin = _make_repo(tmp_path / "slash-origin", origin="/")
    before_slash = _snapshot_tree(slash_origin)
    with pytest.raises(AoastError, match="repository name"):
        scaffold.init_repo(slash_origin)
    assert _snapshot_tree(slash_origin) == before_slash

    cred_origin = _make_repo(tmp_path / "cred-origin", origin="https://user:token@host/u/n.git")
    before_cred = _snapshot_tree(cred_origin)
    with pytest.raises(AoastError, match="credentials") as exc_info:
        scaffold.init_repo(cred_origin)
    assert "token" not in str(exc_info.value)
    assert _snapshot_tree(cred_origin) == before_cred


@pytest.mark.parametrize("colliding", ["README.md", ".gitignore", "aoast", ".aoast"])
def test_refuses_colliding_paths(tmp_path: Path, colliding: str) -> None:
    repo = _make_repo(tmp_path / "repo")
    target = repo / colliding
    if colliding == ".aoast":
        target.mkdir()
    else:
        target.write_text("existing", encoding="utf-8")
    before = _snapshot_tree(repo)

    with pytest.raises(AoastError, match=colliding):
        scaffold.init_repo(repo)
    assert _snapshot_tree(repo) == before


def test_refuses_broken_symlink_named_aoast(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    os.symlink(tmp_path / "nonexistent-target", repo / "aoast")
    before = _snapshot_tree(repo)

    with pytest.raises(AoastError, match="aoast"):
        scaffold.init_repo(repo)
    assert _snapshot_tree(repo) == before


def test_accepts_ssh_origin_and_existing_license(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo", origin="ssh://git@host/u/n.git")
    (repo / "LICENSE").write_text("AGPL\n", encoding="utf-8")

    result = scaffold.init_repo(repo)
    assert "README.md" in result.created
    assert (repo / "LICENSE").read_text(encoding="utf-8") == "AGPL\n"


def test_check_contained_accepts_inside_destinations(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    scaffold._check_contained(
        root,
        [root / "README.md", root / ".aoast/tool/aoast/cli.py"],
    )


@pytest.mark.parametrize("kind", ["dotdot", "absolute", "symlink-escape"])
def test_check_contained_rejects_outside_destinations(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    if kind == "dotdot":
        dest = root / "../x"
    elif kind == "absolute":
        dest = outside / "x"
    else:
        os.symlink(outside, root / "escape")
        dest = root / "escape/x"

    with pytest.raises(AoastError, match="refusing to write outside the repository"):
        scaffold._check_contained(root, [root / "README.md", dest])


def test_init_repo_refuses_outside_planned_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "repo")
    before = _snapshot_tree(repo)

    def bad_plan(_origin_url: str, _repo_name: str) -> tuple[str, list[scaffold._WriteEntry]]:
        return "msg\n", [scaffold._WriteEntry("../outside.txt", b"x", 0o644, False)]

    monkeypatch.setattr(scaffold, "_plan_entries", bad_plan)
    with pytest.raises(AoastError, match="refusing to write outside the repository"):
        scaffold.init_repo(repo)
    assert _snapshot_tree(repo) == before
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.parametrize(
    "write_before_fail",
    [False, True],
    ids=["before-io", "after-partial-write"],
)
def test_rollback_on_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    write_before_fail: bool,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    before = _snapshot_tree(repo)
    real_write = scaffold._write
    failed = False

    def fail_on_missing_parent(path: Path, data: bytes, mode: int) -> None:
        nonlocal failed
        if not failed and not path.parent.exists():
            failed = True
            if write_before_fail:
                real_write(path, data, mode)
            raise OSError("injected write failure")
        real_write(path, data, mode)

    monkeypatch.setattr(scaffold, "_write", fail_on_missing_parent)
    with pytest.raises(AoastError, match="rolled back"):
        scaffold.init_repo(repo)
    assert failed
    assert _snapshot_tree(repo) == before


def test_installed_copy_is_self_contained(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    scaffold.init_repo(repo)

    proc = subprocess.run(
        [sys.executable, "-I", "-S", str(repo / "aoast")],
        env={"PATH": os.environ.get("PATH", "")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == GUIDE


def test_run_git_maps_timeout_and_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def raise_timeout(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd=["git", "status"], timeout=30)

    monkeypatch.setattr(gitsync.subprocess, "run", raise_timeout)
    with pytest.raises(AoastError, match="timed out"):
        gitsync.run_git(tmp_path, "status")

    def raise_missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(gitsync.subprocess, "run", raise_missing)
    with pytest.raises(AoastError, match="not found"):
        gitsync.run_git(tmp_path, "status")


def _completed(
    returncode: int, stdout: bytes, stderr: bytes
) -> "subprocess.CompletedProcess[bytes]":
    return subprocess.CompletedProcess(
        args=["git", "status"], returncode=returncode, stdout=stdout, stderr=stderr
    )


@pytest.mark.parametrize(
    ("completed", "expected_match"),
    [
        (_completed(0, b"/srv/\xff.git\n", b""), "not valid UTF-8"),
        (_completed(1, b"", b"fatal: bad path \xff\n"), "fatal: bad path"),
    ],
    ids=["non-utf8-stdout", "non-utf8-stderr"],
)
def test_run_git_handles_non_utf8_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    completed: "subprocess.CompletedProcess[bytes]",
    expected_match: str,
) -> None:
    monkeypatch.setattr(gitsync.subprocess, "run", lambda *_a, **_k: completed)
    with pytest.raises(AoastError, match=expected_match):
        gitsync.run_git(tmp_path, "status")
