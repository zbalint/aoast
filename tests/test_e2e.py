"""End-to-end tests driving the installed `./aoast` launcher out of process."""

import json
from pathlib import Path
import subprocess

from bridge_fake import FakeBridge
from helpers import clone_origin, git, init_clone
import pytest

from aoast import scope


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


def _short_id(stdout: str) -> str:
    first_line = stdout.splitlines()[0]
    assert first_line.startswith("Stored ")
    return first_line.split()[1].rstrip(":")


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    clone = init_clone(tmp_path / "clone", via_subprocess=True)
    return tmp_path / "clone.origin.git", clone


def test_store_then_get(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    stored = run_aoast(clone, "store", "Hello", "--body", "World", "--tag", "t1")
    assert stored.returncode == 0
    prefix = _short_id(stored.stdout)

    got = run_aoast(clone, "get", prefix)
    assert got.returncode == 0
    assert "title: Hello\n" in got.stdout
    assert "tags: t1\n" in got.stdout
    assert "\nWorld\n" in got.stdout

    assert git(origin, "log", "-1", "--format=%s", "main").startswith(f"Store {prefix}:")
    tree_files = git(origin, "ls-tree", "-r", "--name-only", "main", "memory").splitlines()
    assert len(tree_files) == 1
    assert tree_files[0].startswith(f"memory/{prefix}")


def test_two_clones_linear_sync(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    res_a = run_aoast(clone_a, "store", "From A", "--body", "Body A")
    assert res_a.returncode == 0
    prefix_a = _short_id(res_a.stdout)

    res_b = run_aoast(clone_b, "store", "From B", "--body", "Body B")
    assert res_b.returncode == 0
    prefix_b = _short_id(res_b.stdout)

    got_a_from_b = run_aoast(clone_b, "get", prefix_a)
    assert got_a_from_b.returncode == 0
    assert "title: From A\n" in got_a_from_b.stdout

    got_b_from_a = run_aoast(clone_a, "get", prefix_b)
    assert got_b_from_a.returncode == 0
    assert "title: From B\n" in got_b_from_a.stdout

    assert git(origin, "log", "--merges", "--oneline", "main") == ""
    subjects = git(origin, "log", "--format=%s", "main").splitlines()
    assert any(s.startswith(f"Store {prefix_a}:") for s in subjects)
    assert any(s.startswith(f"Store {prefix_b}:") for s in subjects)


def test_offline_store_then_reconnect(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)

    offline = run_aoast(clone, "store", "Offline", "--body", "Local")
    assert offline.returncode == 0
    assert "warning: could not sync with origin" in offline.stderr
    assert "warning: saved locally but not pushed" in offline.stderr
    prefix = _short_id(offline.stdout)
    assert len(list((clone / "memory").glob(f"{prefix}*.md"))) == 1
    assert run_aoast(clone, "get", prefix).returncode == 0

    origin_off.rename(origin)
    online = run_aoast(clone, "store", "Online", "--body", "Synced")
    assert online.returncode == 0
    assert online.stderr == ""
    prefix_online = _short_id(online.stdout)

    subjects = git(origin, "log", "--format=%s", "main").splitlines()
    assert any(s.startswith(f"Store {prefix}:") for s in subjects)
    assert any(s.startswith(f"Store {prefix_online}:") for s in subjects)
    assert len(git(origin, "ls-tree", "--name-only", "main", "memory/").splitlines()) == 2


def test_conflict_aborts_rebase_and_keeps_local_commit(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    offline_cfg = run_aoast(clone_b, "config", "set", "timezone", "Asia/Tokyo")
    assert offline_cfg.returncode == 0
    assert "warning: saved locally but not pushed" in offline_cfg.stderr

    origin_off.rename(origin)
    online_cfg = run_aoast(clone_a, "config", "set", "timezone", "America/New_York")
    assert online_cfg.returncode == 0

    diverged = run_aoast(clone_b, "store", "X", "--body", "y")
    assert diverged.returncode == 0
    assert "warning: could not sync with origin (rebase onto origin/main failed" in diverged.stderr
    assert "warning: saved locally but not pushed" in diverged.stderr
    assert git(clone_b, "status", "--porcelain") == ""
    assert not (clone_b / ".git" / "rebase-merge").exists()
    assert "Asia/Tokyo" in git(clone_b, "log", "--format=%s")

    origin_subjects = git(origin, "log", "--format=%s", "main")
    assert "America/New_York" in origin_subjects
    assert "Asia/Tokyo" not in origin_subjects
    origin_config = git(origin, "show", "main:.aoast/config.toml")
    assert "America/New_York" in origin_config
    assert "Asia/Tokyo" not in origin_config


def test_concurrent_stores_on_one_clone(workspace: tuple[Path, Path]) -> None:
    origin, clone = workspace
    procs = [
        subprocess.Popen(
            [str(clone / "aoast"), "store", f"Note {i}", "--body", f"Body {i}"],
            cwd=clone.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(8)
    ]
    results = [(*proc.communicate(timeout=60), proc.returncode) for proc in procs]

    assert all(code == 0 and err == "" for _, err, code in results)
    prefixes = [_short_id(out) for out, _, _ in results]
    assert len(list((clone / "memory").glob("*.md"))) == 8
    assert all(run_aoast(clone, "get", prefix).returncode == 0 for prefix in prefixes)
    assert git(clone, "status", "--porcelain") == ""
    store_commits = [
        s for s in git(origin, "log", "--format=%s", "main").splitlines() if s.startswith("Store ")
    ]
    assert len(store_commits) == 8


def test_failure_contracts(workspace: tuple[Path, Path]) -> None:
    _, clone = workspace

    bad_get = run_aoast(clone, "get", "bad")
    assert bad_get.returncode == 1
    assert bad_get.stderr.startswith("error:")
    assert bad_get.stdout == ""

    unknown = run_aoast(clone, "unknown-cmd")
    assert unknown.returncode == 2

    empty_title = run_aoast(clone, "store", "", "--body", "x")
    assert empty_title.returncode != 0
    assert list((clone / "memory").glob("*.md")) == []
    assert git(clone, "status", "--porcelain") == ""
    assert git(clone, "rev-list", "--count", "HEAD") == "1"


def test_launcher_cwd_independence(workspace: tuple[Path, Path]) -> None:
    _, clone = workspace
    stored = run_aoast(clone, "store", "Hello", "--body", "World", "--tag", "t1")
    assert stored.returncode == 0
    prefix = _short_id(stored.stdout)

    from_parent = run_aoast(clone, "get", prefix, cwd=clone.parent)
    from_root = run_aoast(clone, "get", prefix, cwd=Path("/"))
    assert from_parent.returncode == 0
    assert from_root.returncode == 0
    assert from_root.stdout == from_parent.stdout
    assert "title: Hello\n" in from_root.stdout


def test_search_recent_backlinks_and_duplicate_warning_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    res_a = run_aoast(
        clone_a, "store", "Cobalt Architecture", "--body", "Cache design", "--tag", "arch"
    )
    assert res_a.returncode == 0
    prefix_a = _short_id(res_a.stdout)

    # Clone B pulls and finds A's note via search and recent
    found = run_aoast(clone_b, "search", "Cobalt")
    assert found.returncode == 0
    assert found.stderr == ""
    assert f"{prefix_a}  Cobalt Architecture  [arch]  " in found.stdout
    assert f"Next: ./aoast get {prefix_a}\n" in found.stdout

    recent = run_aoast(clone_b, "recent")
    assert recent.returncode == 0
    assert f"{prefix_a}  Cobalt Architecture" in recent.stdout

    # Clone B stores a linking note and a duplicate-title note
    linker = run_aoast(clone_b, "store", "Followup", "--body", f"See [[{prefix_a}]]")
    assert linker.returncode == 0
    prefix_linker = _short_id(linker.stdout)

    got_a = run_aoast(clone_b, "get", prefix_a)
    assert got_a.returncode == 0
    assert f"linked from: {prefix_linker} Followup\n" in got_a.stdout

    dup = run_aoast(clone_b, "store", "cobalt architecture", "--body", "Second copy")
    assert dup.returncode == 0
    assert f'warning: a note titled "Cobalt Architecture" already exists: {prefix_a}' in dup.stderr
    assert dup.stdout.startswith("Stored ")


def test_search_offline_rebuild_empty_and_pulled_escape_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    res = run_aoast(clone_a, "store", "Local Signal", "--body", "Offline body")
    assert res.returncode == 0
    assert run_aoast(clone_b, "recent").returncode == 0

    # Delete index.db -> search rebuilds and works
    (clone_b / ".aoast" / "index.db").unlink()
    rebuilt = run_aoast(clone_b, "search", "Signal")
    assert rebuilt.returncode == 0
    assert "Local Signal" in rebuilt.stdout

    # Offline search exits 0 with sync warning and local results
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    offline = run_aoast(clone_b, "search", "Signal")
    assert offline.returncode == 0
    assert "warning: could not sync with origin" in offline.stderr
    assert "Local Signal" in offline.stdout
    origin_off.rename(origin)

    # Empty query exits 1 with error:
    empty = run_aoast(clone_b, "search", "")
    assert empty.returncode == 1
    assert empty.stderr.startswith("error:")

    # Pulled note with ESC in title prints no ESC byte in search, recent, or duplicate warning
    bad_id = "019" + "0" * 5 + "-0000-7000-8000-" + "0" * 11 + "9"
    (clone_a / "memory").mkdir(parents=True, exist_ok=True)
    (clone_a / "memory" / f"{bad_id}.md").write_text(
        f"---\nid: {bad_id}\ntitle: Evil\x1b[31mTitle\ntags: []\n"
        "created: 2026-12-03T10:00:00Z\nupdated: 2026-12-03T10:00:00Z\n---\nescaped body\n",
        encoding="utf-8",
    )
    git(clone_a, "add", f"memory/{bad_id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Push ESC title")
    git(clone_a, "push", "origin", "HEAD")

    pulled = run_aoast(clone_b, "search", "escaped")
    assert pulled.returncode == 0
    assert "\x1b" not in pulled.stdout
    assert "Evil [31mTitle" in pulled.stdout


def test_edit_lifecycle_and_archived_refusal_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    stored = run_aoast(
        clone_a,
        "store",
        "Initial Title",
        "--tags",
        "alpha,beta",
        "--body",
        "first",
        "--expiry",
        "2999-01-01T00:00:00Z",
    )
    assert stored.returncode == 0
    prefix = _short_id(stored.stdout)

    edited = run_aoast(
        clone_a,
        "edit",
        prefix,
        "--title",
        "Renamed Title",
        "--tags",
        "gamma",
        "--body",
        "replaced",
    )
    assert edited.returncode == 0
    assert f"Edited {prefix}: Renamed Title\n" in edited.stdout

    got_b = run_aoast(clone_b, "get", prefix)
    assert got_b.returncode == 0
    assert "title: Renamed Title\n" in got_b.stdout
    assert "tags: gamma\n" in got_b.stdout
    assert "replaced\n" in got_b.stdout

    appended = run_aoast(
        clone_b, "edit", prefix, "--append", "second", "--tags", "", "--expiry", "none"
    )
    assert appended.returncode == 0

    got_a = run_aoast(clone_a, "get", prefix)
    assert "tags:\n" in got_a.stdout
    assert "expiry:" not in got_a.stdout
    assert "replaced\n\nsecond\n" in got_a.stdout

    assert run_aoast(clone_a, "archive", prefix).returncode == 0
    arch_edit = run_aoast(clone_a, "edit", prefix, "--title", "Fail")
    assert arch_edit.returncode == 1
    assert "is archived; run ./aoast unarchive" in arch_edit.stderr


def test_archive_unarchive_and_offline_convergence_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    stored = run_aoast(clone_a, "store", "Archivable", "--body", "unique_arch_body")
    prefix = _short_id(stored.stdout)
    assert run_aoast(clone_b, "get", prefix).returncode == 0

    arch_a = run_aoast(clone_a, "archive", prefix)
    assert arch_a.returncode == 0
    assert f"Archived {prefix}: Archivable\n" in arch_a.stdout

    assert "No notes found." in run_aoast(clone_a, "search", "unique_arch_body").stdout
    assert "No notes found." in run_aoast(clone_b, "search", "unique_arch_body").stdout
    assert "No notes found." in run_aoast(clone_b, "recent").stdout
    assert "archived: yes\n" in run_aoast(clone_b, "get", prefix).stdout

    unarch = run_aoast(clone_b, "unarchive", prefix)
    assert unarch.returncode == 0
    assert f"Unarchived {prefix}: Archivable\n" in unarch.stdout
    assert "Archivable" in run_aoast(clone_a, "search", "unique_arch_body").stdout

    # Offline archive in clone_b while clone_a archives online -> converges silently
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    assert run_aoast(clone_b, "archive", prefix).returncode == 0
    origin_off.rename(origin)

    assert run_aoast(clone_a, "archive", prefix).returncode == 0
    conv_b = run_aoast(clone_b, "store", "After", "--body", "converged")
    assert conv_b.returncode == 0
    assert conv_b.stderr == ""
    assert run_aoast(clone_a, "check").returncode == 0
    assert git(clone_a, "status", "--porcelain") == ""
    assert git(clone_a, "rev-list", "--count", "origin/main..HEAD") == "0"
    assert git(clone_b, "status", "--porcelain") == ""
    assert git(clone_b, "rev-list", "--count", "origin/main..HEAD") == "0"
    assert git(clone_b, "rev-list", "--count", "HEAD..origin/main") == "0"


def test_edit_archive_and_edit_edit_divergence_e2e(
    workspace: tuple[Path, Path], tmp_path: Path
) -> None:
    origin, clone_a = workspace
    clone_b = clone_origin(origin, tmp_path / "b")

    stored = run_aoast(clone_a, "store", "Diverge Note", "--body", "v1")
    prefix = _short_id(stored.stdout)
    assert run_aoast(clone_b, "get", prefix).returncode == 0

    # Edit in offline clone_b + archive in online clone_a -> edit lands in archived file
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    assert run_aoast(clone_b, "edit", prefix, "--body", "edited offline").returncode == 0
    origin_off.rename(origin)

    assert run_aoast(clone_a, "archive", prefix).returncode == 0
    synced = run_aoast(clone_b, "get", prefix)
    assert synced.returncode == 0
    assert "archived: yes\n" in synced.stdout
    assert "edited offline\n" in synced.stdout

    # Edit/edit divergence on an active note -> sync warning + check reports diverged
    assert run_aoast(clone_b, "unarchive", prefix).returncode == 0
    assert run_aoast(clone_a, "get", prefix).returncode == 0

    origin.rename(origin_off)
    assert run_aoast(clone_b, "edit", prefix, "--body", "branch B").returncode == 0
    origin_off.rename(origin)

    assert run_aoast(clone_a, "edit", prefix, "--body", "branch A").returncode == 0
    chk = run_aoast(clone_b, "check")
    assert chk.returncode == 0
    assert "warning: could not sync with origin (rebase onto origin/main failed" in chk.stderr
    assert (
        "diverged: 1 local commits not pushed, 1 upstream commits not merged "
        "(sync conflict; see the guide)" in chk.stdout
    )


def test_check_problems_rebuild_killed_archive_and_stray_tmp_e2e(
    workspace: tuple[Path, Path],
) -> None:
    origin, clone = workspace
    exp_id = "019a0000-0001-7000-8000-000000000001"
    bad_id = "019a0000-0002-7000-8000-000000000002"
    (clone / "memory").mkdir(parents=True, exist_ok=True)
    (clone / "memory" / f"{exp_id}.md").write_text(
        f"---\nid: {exp_id}\ntitle: Past Note\ntags: []\n"
        "created: 2020-01-01T00:00:00Z\nupdated: 2020-01-01T00:00:00Z\n"
        "expiry: 2020-01-02T00:00:00Z\n---\nsee [[deadbeef]]\n",
        encoding="utf-8",
    )
    (clone / "memory" / f"{bad_id}.md").write_text("corrupt", encoding="utf-8")

    # Note to be killed-archived (moved on disk, uncommitted) and stray .tmp
    stored = run_aoast(clone, "store", "Move Me", "--body", "body")
    move_id = next(
        p.stem for p in (clone / "memory").glob("*.md") if p.stem not in {exp_id, bad_id}
    )
    (clone / "memory" / "archive").mkdir(exist_ok=True)
    (clone / "memory" / f"{move_id}.md").rename(clone / "memory" / "archive" / f"{move_id}.md")
    (clone / "memory" / f".{move_id}.md.tmp").write_text("stray", encoding="utf-8")

    # Delete index.db -> check still works
    (clone / ".aoast" / "index.db").unlink(missing_ok=True)
    chk = run_aoast(clone, "check")
    assert chk.returncode == 0
    assert f"broken link {exp_id[:13]} -> [[deadbeef]]: no such note\n" in chk.stdout
    assert f"expired {exp_id[:13]}: Past Note (2020-01-02)\n" in chk.stdout
    assert f"unreadable {bad_id}:" in chk.stdout
    assert f"uncommitted memory/.{move_id}.md.tmp (not saved: not a valid note)\n" in chk.stdout
    assert "\nNext: ./aoast get " in chk.stdout

    # Killed archive was committed and pushed; stray .tmp was not
    tree = git(origin, "ls-tree", "-r", "--name-only", "main")
    assert f"memory/archive/{move_id}.md" in tree
    assert f".{move_id}.md.tmp" not in tree
    _ = stored


def test_check_pushes_offline_store_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone_a = workspace
    origin_off = origin.with_name("origin.off")

    origin.rename(origin_off)
    stored = run_aoast(clone_a, "store", "Offline Note", "--tags", "sync", "--body", "body offline")
    assert stored.returncode == 0
    assert "warning: saved locally but not pushed" in stored.stderr
    prefix = stored.stdout.split()[1].rstrip(":")
    origin_off.rename(origin)

    chk1 = run_aoast(clone_a, "check")
    assert chk1.returncode == 0
    assert chk1.stderr == ""
    assert "Checked 1 notes (0 archived).\nNo problems.\n" in chk1.stdout

    fresh = clone_origin(origin, tmp_path / "fresh")
    got = run_aoast(fresh, "get", prefix)
    assert got.returncode == 0
    assert "title: Offline Note\n" in got.stdout
    assert "body offline\n" in got.stdout

    chk2 = run_aoast(clone_a, "check")
    assert chk2.returncode == 0
    assert "Checked 1 notes (0 archived).\nNo problems.\n" in chk2.stdout


def _write_bootstrap_files(fb: FakeBridge, entries: list[dict[str, object]]) -> None:
    for entry in entries:
        path = str(entry["path"])
        if scope.in_scope(path):
            continue
        dest = fb.workspace / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(fb.read_blob(str(entry["sha"])))
        if entry["mode"] == "100755":
            dest.chmod(0o755)


def _bridge_pull(fb: FakeBridge, work: Path, *, bootstrap: bool = False) -> None:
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


def _bridge_push(fb: FakeBridge) -> str:
    plan_res = run_aoast(fb.workspace, "sync", "plan")
    assert plan_res.returncode == 0, plan_res.stderr
    commit = fb.push(json.loads(plan_res.stdout))
    done_res = run_aoast(fb.workspace, "sync", "done", commit)
    assert done_res.returncode == 0, done_res.stderr
    return commit


def _assert_sync_status(
    workspace: Path, expected: tuple[str, ...], *, absent: tuple[str, ...] = ()
) -> None:
    res = run_aoast(workspace, "sync", "status")
    assert res.returncode == 0, res.stderr
    for line in expected:
        assert line in res.stdout
    for line in absent:
        assert line not in res.stdout


def test_bridge_store_to_fresh_restore_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone = workspace
    # Git-mode clone refuses sync commands
    for sub in ("plan", "status"):
        refused = run_aoast(clone, "sync", sub)
        assert refused.returncode == 1
        assert "sync commands are for hosts without git" in refused.stderr

    plain_a = tmp_path / "plain_a"
    plain_a.mkdir()
    fb_a = FakeBridge(origin, plain_a)
    _bridge_pull(fb_a, tmp_path / "work_a", bootstrap=True)
    _assert_sync_status(plain_a, ("Waiting for the bridge: 0 new, 0 edited, 0 removed.\n",))

    s1 = run_aoast(plain_a, "store", "Bridge Note", "--tags", "dots", "--body", "Alpha body")
    assert s1.returncode == 0
    assert "bridge mode: the bridge must run ./aoast sync plan" in s1.stderr
    p1 = _short_id(s1.stdout)

    s2 = run_aoast(plain_a, "store", "To Archive", "--body", "Beta body")
    assert s2.returncode == 0
    p2 = _short_id(s2.stdout)
    assert run_aoast(plain_a, "archive", p2).returncode == 0
    _assert_sync_status(plain_a, ("Waiting for the bridge: 2 new, 0 edited, 0 removed.\n",))
    assert run_aoast(plain_a, "sync", "plan").returncode == 0
    _assert_sync_status(
        plain_a,
        (
            "Waiting for the bridge: 2 new, 0 edited, 0 removed.\n",
            "Push planned, not confirmed: 2 changes (confirmed by ./aoast sync done <commit>).\n",
        ),
    )
    pushed_commit = _bridge_push(fb_a)
    _assert_sync_status(
        plain_a,
        (
            f"Remote commit last confirmed: {pushed_commit}\n",
            "Waiting for the bridge: 0 new, 0 edited, 0 removed.\n",
        ),
        absent=("Push planned, not confirmed",),
    )
    assert json.loads(run_aoast(plain_a, "sync", "plan").stdout)["changes"] == []

    plain_b = tmp_path / "plain_b"
    plain_b.mkdir()
    _bridge_pull(FakeBridge(origin, plain_b), tmp_path / "work_b", bootstrap=True)
    found = run_aoast(plain_b, "search", "Alpha")
    assert found.returncode == 0
    assert p1 in found.stdout
    got_arch = run_aoast(plain_b, "get", p2)
    assert got_arch.returncode == 0
    assert "archived" in got_arch.stdout

    # Stale-head push rejected, leaving remote unchanged; fresh pull + plan succeeds
    assert run_aoast(clone, "store", "From Git", "--body", "Remote advance").returncode == 0
    remote_head = git(origin, "rev-parse", "main")
    s3 = run_aoast(plain_a, "store", "From Bridge", "--body", "Gamma body")
    assert s3.returncode == 0
    stale_plan = json.loads(run_aoast(plain_a, "sync", "plan").stdout)
    with pytest.raises(RuntimeError):
        fb_a.push(stale_plan)
    assert git(origin, "rev-parse", "main") == remote_head

    _bridge_pull(fb_a, tmp_path / "work_a2")
    _bridge_push(fb_a)
    assert run_aoast(clone, "search", "Gamma").returncode == 0


def test_search_paraphrased_partial_and_empty_e2e(workspace: tuple[Path, Path]) -> None:
    _origin, clone = workspace
    s1 = run_aoast(
        clone,
        "store",
        "Rate limits are enforced by the daemon",
        "--body",
        "The daemon caps how many messages an agent may send per minute.",
    )
    assert s1.returncode == 0
    p1 = _short_id(s1.stdout)
    s2 = run_aoast(
        clone,
        "store",
        "Teams are private unless visibility is granted",
        "--body",
        "Default team visibility.",
    )
    assert s2.returncode == 0

    found = run_aoast(clone, "search", "which process enforces caps on sending rates?")
    assert found.returncode == 0
    assert found.stdout.startswith(
        "No exact match; partial matches (each contains at least 2 of your words):\n"
    )
    lines = [line for line in found.stdout.splitlines() if line and not line.startswith(" ")]
    assert p1 in lines[1]

    empty = run_aoast(clone, "search", "how do I prune an apple tree in winter?")
    assert empty.returncode == 0
    assert empty.stdout.startswith("No notes found.\n")


def test_supersede_git_and_rebuild_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, clone_a = workspace
    s1 = run_aoast(clone_a, "store", "Old policy", "--body", "mercury policy")
    s2 = run_aoast(clone_a, "store", "New policy", "--body", "mercury")
    assert s1.returncode == 0
    assert s2.returncode == 0
    p1, p2 = _short_id(s1.stdout), _short_id(s2.stdout)

    sup = run_aoast(clone_a, "supersede", p1, p2, "--reason", "updated policy")
    assert sup.returncode == 0
    assert f"Superseded {p1} by {p2}: Old policy" in sup.stdout
    assert (
        f"superseded by: {p2} New policy - updated policy" in run_aoast(clone_a, "get", p1).stdout
    )
    assert f"supersedes: {p1} Old policy" in run_aoast(clone_a, "get", p2).stdout

    found = run_aoast(clone_a, "search", "mercury")
    assert found.returncode == 0
    hit_lines = [
        line for line in found.stdout.splitlines() if line and not line.startswith((" ", "Next:"))
    ]
    assert hit_lines[0].startswith(p2)
    assert hit_lines[1].startswith(p1)

    (clone_a / ".aoast" / "index.db").unlink()
    assert run_aoast(clone_a, "search", "mercury").stdout == found.stdout

    clone_b = clone_origin(origin, tmp_path / "b")
    assert (
        f"superseded by: {p2} New policy - updated policy" in run_aoast(clone_b, "get", p1).stdout
    )


def test_supersede_bridge_round_trip_e2e(workspace: tuple[Path, Path], tmp_path: Path) -> None:
    origin, _clone = workspace
    plain_a = tmp_path / "plain_a"
    plain_a.mkdir()
    fb_a = FakeBridge(origin, plain_a)
    _bridge_pull(fb_a, tmp_path / "work_a", bootstrap=True)

    s1 = run_aoast(plain_a, "store", "Bridge Old", "--body", "titanium")
    s2 = run_aoast(plain_a, "store", "Bridge New", "--body", "titanium")
    p1, p2 = _short_id(s1.stdout), _short_id(s2.stdout)
    assert run_aoast(plain_a, "supersede", p1, p2, "--reason", "bridge update").returncode == 0
    _bridge_push(fb_a)

    plain_b = tmp_path / "plain_b"
    plain_b.mkdir()
    _bridge_pull(FakeBridge(origin, plain_b), tmp_path / "work_b", bootstrap=True)
    assert f"superseded by: {p2} Bridge New - bridge update" in run_aoast(plain_b, "get", p1).stdout
    found = run_aoast(plain_b, "search", "titanium")
    hit_lines = [
        line for line in found.stdout.splitlines() if line and not line.startswith((" ", "Next:"))
    ]
    assert hit_lines[0].startswith(p2)
    assert hit_lines[1].startswith(p1)


def test_usage_event_label_and_report_e2e(workspace: tuple[Path, Path]) -> None:
    _origin, clone = workspace
    s1 = run_aoast(clone, "store", "Cobalt signal", "--body", "cobalt signal note")
    assert s1.returncode == 0
    p1 = _short_id(s1.stdout)

    assert run_aoast(clone, "usage", "on").returncode == 0
    found = run_aoast(clone, "search", "--event", "cobalt")
    assert found.returncode == 0
    eid_line = next(line for line in found.stdout.splitlines() if line.startswith("Usage event: "))
    eid = eid_line.split(": ", 1)[1]
    assert len(eid) == 16

    labelled = run_aoast(clone, "usage", "label", eid, "--useful", p1)
    assert labelled.returncode == 0
    assert labelled.stdout == f"Labelled {eid}: useful 1, irrelevant 0, unjudged 0, missed 0.\n"

    rep = run_aoast(clone, "usage", "report")
    assert rep.returncode == 0
    assert "With a handle: 1, labelled 1, not labelled 0" in rep.stdout
    assert "Without a usable handle: no handle 0, ambiguous handle 0" in rep.stdout
    assert "Judged precision: 1/1" in rep.stdout
    assert "Cobalt signal" not in rep.stdout
    assert eid not in rep.stdout
