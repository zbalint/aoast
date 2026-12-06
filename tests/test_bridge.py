"""Unit and trust-boundary tests for aoast.bridge."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess

import pytest

from aoast import bridge, notes, repo, scope
from aoast.errors import AoastError

_ID_A = "019ae4f1-2345-7000-8000-000000000001"
_ID_B = "019ae4f1-2345-7100-8000-000000000002"
_ID_C = "019ae4f1-2345-7200-8000-000000000003"
_ID_D = "019ae4f1-2345-7300-8000-000000000004"
_STAMP = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
_COMMIT_1 = "1" * 40
_COMMIT_2 = "2" * 40
_COMMIT_3 = "3" * 40


def _note_bytes(note_id: str, title: str, body: str = "body") -> bytes:
    note = notes.Note(
        id=note_id,
        title=title,
        tags=("t",),
        created=_STAMP,
        updated=_STAMP,
        expiry=None,
        body=body,
    )
    return notes.render_note(note).encode("utf-8")


def _plain_root(tmp_path: Path, name: str = "plain") -> Path:
    root = tmp_path / name
    (root / ".aoast").mkdir(parents=True)
    return root


def _stage_blobs(staging: Path, blobs: list[bytes]) -> None:
    staging.mkdir(parents=True, exist_ok=True)
    for data in blobs:
        (staging / bridge.blob_sha(data)).write_bytes(data)


def _write_tree(path: Path, commit: str, items: list[tuple[str, bytes, str, int | None]]) -> Path:
    entries = []
    for rel, data, mode, override_size in items:
        size = len(data) if override_size is None else override_size
        entries.append({"path": rel, "mode": mode, "sha": bridge.blob_sha(data), "size": size})
    path.write_text(json.dumps({"commit": commit, "entries": entries}), encoding="utf-8")
    return path


def _pull_apply(root: Path, tree_path: Path, staging: Path) -> str:
    need_obj = json.loads(bridge.need(root, tree_path))
    assert isinstance(need_obj["fetch"], list)
    return bridge.apply(root, tree_path, staging)


def test_is_bridge_and_blob_sha_matches_git(tmp_path: Path) -> None:
    plain = _plain_root(tmp_path, "plain")
    assert bridge.is_bridge(plain)
    (plain / ".git").mkdir()
    assert not bridge.is_bridge(plain)

    payload = b"hello\nworld\x00binary"
    git_sha = (
        subprocess.run(
            ["git", "hash-object", "--stdin"],
            input=payload,
            capture_output=True,
            check=True,
        )
        .stdout.decode("utf-8")
        .strip()
    )
    assert bridge.blob_sha(payload) == git_sha


def test_apply_rules_1_to_4_delete_and_archive(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_a = _note_bytes(_ID_A, "A v1")
    b_b1 = _note_bytes(_ID_B, "B v1")
    b_c1 = _note_bytes(_ID_C, "C v1")
    b_d1 = _note_bytes(_ID_D, "D v1")
    _stage_blobs(staging, [b_a, b_b1, b_c1, b_d1])

    t1 = _write_tree(
        tmp_path / "t1.json",
        _COMMIT_1,
        [
            (f"memory/{_ID_A}.md", b_a, "100644", None),
            (f"memory/{_ID_B}.md", b_b1, "100644", None),
            (f"memory/{_ID_C}.md", b_c1, "100644", None),
            (f"memory/{_ID_D}.md", b_d1, "100644", None),
        ],
    )
    assert "Applied 4 remote changes, 0 conflicts." in _pull_apply(root, t1, staging)

    # Rule 1 (A: both changed identically), Rule 2 (B: remote archive),
    # Rule 3 (C: local edit only), Rule 4 (D: both changed differently)
    b_a2 = _note_bytes(_ID_A, "A v2")
    repo.write_note_bytes(root, _ID_A, b_a2)
    b_c2 = _note_bytes(_ID_C, "C local")
    repo.write_note_bytes(root, _ID_C, b_c2)
    b_d_local = _note_bytes(_ID_D, "D local")
    repo.write_note_bytes(root, _ID_D, b_d_local)
    b_d_remote = _note_bytes(_ID_D, "D remote")
    _stage_blobs(staging, [b_a2, b_b1, b_d_remote])

    t2 = _write_tree(
        tmp_path / "t2.json",
        _COMMIT_2,
        [
            (f"memory/{_ID_A}.md", b_a2, "100644", None),
            (f"memory/archive/{_ID_B}.md", b_b1, "100644", None),
            (f"memory/{_ID_C}.md", b_c1, "100644", None),
            (f"memory/{_ID_D}.md", b_d_remote, "100644", None),
        ],
    )
    out = _pull_apply(root, t2, staging)
    assert "Applied 2 remote changes, 1 conflicts." in out
    assert f"conflict memory/{_ID_D}.md" in out
    assert not (root / "memory" / f"{_ID_B}.md").exists()
    assert (root / "memory" / "archive" / f"{_ID_B}.md").read_bytes() == b_b1
    assert (root / "memory" / f"{_ID_C}.md").read_bytes() == b_c2
    assert (root / "memory" / f"{_ID_D}.md").read_bytes() == b_d_local

    plan_obj = json.loads(bridge.plan(root))
    assert plan_obj["message"] == "Sync 1 changes"
    assert [c["path"] for c in plan_obj["changes"]] == [f"memory/{_ID_C}.md"]


def test_unit_conflict_local_archive_vs_remote_edit_and_resolve(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_v1 = _note_bytes(_ID_A, "V1")
    _stage_blobs(staging, [b_v1])
    t1 = _write_tree(
        tmp_path / "t1.json", _COMMIT_1, [(f"memory/{_ID_A}.md", b_v1, "100644", None)]
    )
    _pull_apply(root, t1, staging)

    # Local archive of A, remote edit of A
    repo.move_note(root, _ID_A, archive=True)
    b_v2 = _note_bytes(_ID_A, "V2 remote")
    _stage_blobs(staging, [b_v2])
    t2 = _write_tree(
        tmp_path / "t2.json", _COMMIT_2, [(f"memory/{_ID_A}.md", b_v2, "100644", None)]
    )
    out = _pull_apply(root, t2, staging)
    assert "conflict memory/" in out
    assert bridge.waiting(root) == []
    assert json.loads(bridge.plan(root))["changes"] == []

    res = bridge.resolve(root, f"memory/{_ID_A}.md")
    assert "Resolved " in res
    plan_obj = json.loads(bridge.plan(root))
    assert plan_obj["message"] == "Sync 2 changes"
    assert [(c["op"], c["path"]) for c in plan_obj["changes"]] == [
        ("delete", f"memory/{_ID_A}.md"),
        ("put", f"memory/archive/{_ID_A}.md"),
    ]


def test_unit_conflict_local_edit_vs_remote_archive_and_resolve(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_v1 = _note_bytes(_ID_A, "V1")
    _stage_blobs(staging, [b_v1])
    t1 = _write_tree(
        tmp_path / "t1.json", _COMMIT_1, [(f"memory/{_ID_A}.md", b_v1, "100644", None)]
    )
    _pull_apply(root, t1, staging)

    # Local edit of A, remote archive of A -> need returns no blob for archive/A.md
    b_local = _note_bytes(_ID_A, "V2 local")
    repo.write_note_bytes(root, _ID_A, b_local)
    t2 = _write_tree(
        tmp_path / "t2.json", _COMMIT_2, [(f"memory/archive/{_ID_A}.md", b_v1, "100644", None)]
    )
    assert json.loads(bridge.need(root, t2))["fetch"] == []
    out = bridge.apply(root, t2, staging)
    assert "Applied 0 remote changes, 2 conflicts." in out
    assert not (root / "memory" / "archive" / f"{_ID_A}.md").exists()
    assert bridge.waiting(root) == []

    bridge.resolve(root, f"memory/{_ID_A}.md")
    plan_obj = json.loads(bridge.plan(root))
    assert plan_obj["message"] == "Sync 2 changes"
    assert [(c["op"], c["path"]) for c in plan_obj["changes"]] == [
        ("put", f"memory/{_ID_A}.md"),
        ("delete", f"memory/archive/{_ID_A}.md"),
    ]


def test_bootstrap_differing_local_note_and_idempotent_rerun(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_local = _note_bytes(_ID_A, "Local")
    b_remote = _note_bytes(_ID_A, "Remote")
    b_clean = _note_bytes(_ID_B, "Clean")
    repo.write_note_bytes(root, _ID_A, b_local)
    _stage_blobs(staging, [b_remote, b_clean])
    t1 = _write_tree(
        tmp_path / "t1.json",
        _COMMIT_1,
        [
            (f"memory/{_ID_A}.md", b_remote, "100644", None),
            (f"memory/{_ID_B}.md", b_clean, "100644", None),
        ],
    )
    out1 = _pull_apply(root, t1, staging)
    assert "Applied 1 remote changes, 1 conflicts." in out1
    assert (root / "memory" / f"{_ID_A}.md").read_bytes() == b_local
    assert (root / "memory" / f"{_ID_B}.md").read_bytes() == b_clean

    # Rerun with same inputs is idempotent.
    assert json.loads(bridge.need(root, t1))["fetch"] == []
    out2 = bridge.apply(root, t1, staging)
    assert "Applied 0 remote changes, 1 conflicts." in out2


def test_done_errors_and_success(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    with pytest.raises(AoastError, match="no remote snapshot yet"):
        bridge.plan(root)
    with pytest.raises(AoastError, match="no pending plan"):
        bridge.done(root, _COMMIT_1)

    b_a = _note_bytes(_ID_A, "A")
    _stage_blobs(staging, [b_a])
    t1 = _write_tree(tmp_path / "t1.json", _COMMIT_1, [(f"memory/{_ID_A}.md", b_a, "100644", None)])
    _pull_apply(root, t1, staging)

    b_b = _note_bytes(_ID_B, "B")
    repo.write_note_bytes(root, _ID_B, b_b)
    bridge.plan(root)

    # A later apply moves commit -> done sees stale plan
    t2 = _write_tree(tmp_path / "t2.json", _COMMIT_2, [(f"memory/{_ID_A}.md", b_a, "100644", None)])
    _pull_apply(root, t2, staging)
    with pytest.raises(AoastError, match="stale plan"):
        bridge.done(root, _COMMIT_3)

    # Fresh plan then done succeeds
    bridge.plan(root)
    assert bridge.done(root, _COMMIT_3).strip() == "Synced 1 changes."
    assert bridge.local_changes(root) == []


def test_skipped_remote_and_local_entries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_a = _note_bytes(_ID_A, "A")
    b_ok = _note_bytes(_ID_C, "OK")
    _stage_blobs(staging, [b_ok])

    t1 = _write_tree(
        tmp_path / "t1.json",
        _COMMIT_1,
        [
            (f"memory/{_ID_A}.md", b_a, "120000", None),
            (f"memory/{_ID_B}.md", b"x" * 65_537, "100644", 65_537),
            (f"memory/{_ID_C}.md", b_ok, "100644", None),
        ],
    )
    _pull_apply(root, t1, staging)
    err = capsys.readouterr().err
    assert f"skipped memory/{_ID_A}.md:" in err
    assert f"skipped memory/{_ID_B}.md:" in err
    assert not (root / "memory" / f"{_ID_A}.md").exists()

    # Local symlink at _ID_C.md + new archive/_ID_C.md: unit is skipped and never pushed
    (root / "memory" / f"{_ID_C}.md").unlink()
    (root / "memory" / f"{_ID_C}.md").symlink_to(tmp_path / "outside.md")
    repo.write_note_bytes(root, _ID_C, b_ok, archived=True)
    assert f"memory/{_ID_C}.md" in bridge.local_changes(root)
    assert bridge.waiting(root) == []
    assert json.loads(bridge.plan(root))["changes"] == []


def test_abuse_tree_and_staging_bounds_and_corruption(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_a = _note_bytes(_ID_A, "A")
    # Tree with out-of-scope / traversal paths writes nothing outside scope
    t_escape = tmp_path / "escape.json"
    t_escape.write_text(
        json.dumps(
            {
                "commit": _COMMIT_1,
                "entries": [
                    {
                        "path": "../escape.txt",
                        "mode": "100644",
                        "sha": bridge.blob_sha(b"x"),
                        "size": 1,
                    },
                    {
                        "path": f"{_ID_A}.md",
                        "mode": "100644",
                        "sha": bridge.blob_sha(b"x"),
                        "size": 1,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    _pull_apply(root, t_escape, staging)
    assert not (tmp_path / "escape.txt").exists()
    assert not (root / f"{_ID_A}.md").exists()

    # Corrupt / too-small-size / missing staging blob fails closed with nothing written
    t_bad = _write_tree(
        tmp_path / "bad.json", _COMMIT_2, [(f"memory/{_ID_A}.md", b_a, "100644", 10)]
    )
    with pytest.raises(AoastError, match="missing"):
        bridge.apply(root, t_bad, staging)

    staging.mkdir(parents=True, exist_ok=True)
    sha_a = bridge.blob_sha(b_a)
    (staging / sha_a).write_bytes(b"corrupt")
    with pytest.raises(AoastError, match="corrupt"):
        bridge.apply(root, t_bad, staging)
    assert not (root / "memory" / f"{_ID_A}.md").exists()

    # Staging symlink and FIFO rejected
    (staging / sha_a).unlink()
    (staging / sha_a).symlink_to(tmp_path / "x")
    with pytest.raises(AoastError, match="corrupt"):
        bridge.apply(root, t_bad, staging)
    (staging / sha_a).unlink()
    os.mkfifo(staging / sha_a)
    with pytest.raises(AoastError, match="corrupt"):
        bridge.apply(root, t_bad, staging)


def test_abuse_invalid_tree_state_and_commit(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    # Symlinked tree file rejected
    sym_tree = tmp_path / "sym.json"
    sym_tree.symlink_to(tmp_path / "target.json")
    with pytest.raises(AoastError, match="invalid tree file"):
        bridge.need(root, sym_tree)

    # Duplicate path in tree rejected
    dup_tree = tmp_path / "dup.json"
    dup_tree.write_text(
        json.dumps(
            {
                "commit": _COMMIT_1,
                "entries": [
                    {"path": f"memory/{_ID_A}.md", "mode": "100644", "sha": _COMMIT_1, "size": 1},
                    {"path": f"memory/{_ID_A}.md", "mode": "100644", "sha": _COMMIT_1, "size": 1},
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(AoastError, match="invalid tree file"):
        bridge.need(root, dup_tree)

    # Corrupt state file rejected on load (no put/delete outside scope planned)
    state_path = root / ".aoast" / "sync-state.json"
    state_path.write_text(
        json.dumps(
            {
                "version": 1,
                "commit": _COMMIT_1,
                "entries": {"../evil": _COMMIT_1},
                "conflicts": {},
                "skipped": [],
                "pending": None,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(AoastError, match="invalid sync state"):
        bridge.plan(root)

    # Invalid commit id on done rejected
    state_path.unlink()
    with pytest.raises(AoastError, match="invalid commit"):
        bridge.done(root, "not-a-sha")
    _ = staging


def test_abuse_caps_and_traversal_staging(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    staging.mkdir()

    # Oversized tree (> 8 MiB) rejected
    big_tree = tmp_path / "big_tree.json"
    big_tree.write_bytes(b" " * (8 * 1024 * 1024 + 1))
    with pytest.raises(AoastError, match="invalid tree file: exceeds"):
        bridge.need(root, big_tree)

    # Oversized state (> 1 MiB) rejected
    state_path = root / ".aoast" / "sync-state.json"
    state_path.write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(AoastError, match="invalid sync state"):
        bridge.plan(root)
    state_path.unlink()

    # Too many entries (> 100,000) rejected
    many_tree = tmp_path / "many.json"
    many_entries = [
        {"path": f"x/{i}", "mode": "100644", "sha": _COMMIT_1, "size": 0} for i in range(100_001)
    ]
    many_tree.write_text(
        json.dumps({"commit": _COMMIT_1, "entries": many_entries}), encoding="utf-8"
    )
    with pytest.raises(AoastError, match="invalid tree file"):
        bridge.need(root, many_tree)

    # Traversal-named staging file is never opened; tree rejects non-hex sha
    evil_tree = tmp_path / "evil.json"
    evil_tree.write_text(
        json.dumps(
            {
                "commit": _COMMIT_1,
                "entries": [
                    {"path": f"memory/{_ID_A}.md", "mode": "100644", "sha": "../secret", "size": 1}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(AoastError, match="invalid tree file"):
        bridge.apply(root, evil_tree, staging)
    assert scope.in_scope(f"memory/{_ID_A}.md")


def test_symlink_state_refused_and_single_prefix(tmp_path: Path) -> None:
    from aoast import maintain

    root = _plain_root(tmp_path)
    target = tmp_path / "target_state.json"
    target.write_text(
        json.dumps(
            {
                "version": 1,
                "commit": _COMMIT_1,
                "entries": {},
                "conflicts": {},
                "skipped": [],
                "pending": None,
            }
        ),
        encoding="utf-8",
    )
    (root / ".aoast" / "sync-state.json").symlink_to(target)
    with pytest.raises(AoastError) as exc_info:
        bridge.plan(root)
    msg = str(exc_info.value)
    assert msg.count("invalid sync state .aoast/sync-state.json:") == 1

    out = maintain.check_repository(root, _STAMP)
    assert "unsynced: invalid sync state" in out.text

    dangling = tmp_path / "dangling_state.json"
    (root / ".aoast" / "sync-state.json").unlink()
    (root / ".aoast" / "sync-state.json").symlink_to(dangling)
    with pytest.raises(AoastError, match="invalid sync state"):
        bridge.plan(root)
    assert not dangling.exists()


def test_staging_atomic_failure_oversized_blob_and_oversized_local_note(tmp_path: Path) -> None:
    from aoast import maintain

    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_a = _note_bytes(_ID_A, "A")
    b_b = _note_bytes(_ID_B, "B")
    _stage_blobs(staging, [b_a])
    (staging / bridge.blob_sha(b_b)).write_bytes(b"corrupt")
    t_two = _write_tree(
        tmp_path / "t_two.json",
        _COMMIT_1,
        [
            (f"memory/{_ID_A}.md", b_a, "100644", None),
            (f"memory/{_ID_B}.md", b_b, "100644", None),
        ],
    )
    with pytest.raises(AoastError, match="corrupt"):
        bridge.apply(root, t_two, staging)
    assert not (root / "memory" / f"{_ID_A}.md").exists()
    assert not (root / ".aoast" / "sync-state.json").exists()

    # Staged blob of 65,537 bytes under its matching sha fails as corrupt with nothing written
    oversized_blob = b"x" * 65_537
    _stage_blobs(staging, [oversized_blob])
    t_big = _write_tree(
        tmp_path / "t_big.json",
        _COMMIT_1,
        [(f"memory/{_ID_A}.md", oversized_blob, "100644", 10)],
    )
    with pytest.raises(AoastError, match="corrupt"):
        bridge.apply(root, t_big, staging)
    assert not (root / "memory" / f"{_ID_A}.md").exists()

    # 70,000-byte local note is neither planned nor deleted by apply, and appears in check
    t_empty = _write_tree(tmp_path / "t_empty.json", _COMMIT_1, [])
    bridge.apply(root, t_empty, staging)
    (root / "memory").mkdir(exist_ok=True)
    big_local = root / "memory" / f"{_ID_C}.md"
    big_local.write_bytes(b"z" * 70_000)
    assert json.loads(bridge.plan(root))["changes"] == []
    bridge.apply(root, t_empty, staging)
    assert big_local.exists()
    assert (
        f"uncommitted memory/{_ID_C}.md (not saved: not a valid note)"
        in maintain.check_repository(root, _STAMP).text
    )


def test_remote_skipped_unit_blocks_archive_pair_in_waiting_and_plan(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    staging = tmp_path / "staging"
    b_a = _note_bytes(_ID_A, "A")
    t_skip = _write_tree(
        tmp_path / "t_skip.json", _COMMIT_1, [(f"memory/{_ID_A}.md", b_a, "120000", None)]
    )
    _pull_apply(root, t_skip, staging)
    repo.write_note_bytes(root, _ID_A, b_a, archived=True)
    assert bridge.waiting(root) == []
    assert json.loads(bridge.plan(root))["changes"] == []


def _tree_listing(root: Path) -> dict[str, bytes | str]:
    listing: dict[str, bytes | str] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            listing[rel] = f"symlink:{os.readlink(p)}"
        elif p.is_dir():
            listing[rel] = "dir"
        else:
            listing[rel] = p.read_bytes()
    return listing


def _status_ro(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    def _fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("bridge.status must not write state")

    with monkeypatch.context() as mp:
        mp.setattr(bridge, "_write_state", _fail)
        return bridge.status(root)


def _sync_pull(
    root: Path, tmp_path: Path, commit: str, items: list[tuple[str, bytes, str, int | None]]
) -> None:
    staging = tmp_path / "staging"
    _stage_blobs(staging, [data for _, data, mode, _ in items if mode == "100644"])
    tree_path = _write_tree(tmp_path / f"tree_{commit[:8]}.json", commit, items)
    _pull_apply(root, tree_path, staging)


def test_status_never_synced_and_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _plain_root(tmp_path)
    before = _tree_listing(root)
    assert _status_ro(root, monkeypatch) == (
        "Never synced with the remote: run the pull steps in docs/bridge-protocol.md.\n"
    )
    assert _tree_listing(root) == before

    _sync_pull(root, tmp_path, _COMMIT_1, [])
    assert _status_ro(root, monkeypatch) == (
        f"Remote commit last confirmed: {_COMMIT_1}\n"
        "Waiting for the bridge: 0 new, 0 edited, 0 removed.\n"
    )


def test_status_new_edited_removed_and_archived(tmp_path: Path) -> None:
    b_a, b_b, b_c = _note_bytes(_ID_A, "A"), _note_bytes(_ID_B, "B"), _note_bytes(_ID_C, "C")
    items = [
        (f"memory/{_ID_A}.md", b_a, "100644", None),
        (f"memory/{_ID_B}.md", b_b, "100644", None),
    ]
    root = _plain_root(tmp_path)
    _sync_pull(root, tmp_path, _COMMIT_1, items)
    repo.write_note_bytes(root, _ID_C, b_c)
    repo.write_note_bytes(root, _ID_A, _note_bytes(_ID_A, "A2"))
    repo.remove_note_file(root, _ID_B)
    assert "Waiting for the bridge: 1 new, 1 edited, 1 removed.\n" in bridge.status(root)
    assert len(bridge.waiting(root)) == 3

    root2 = _plain_root(tmp_path, "plain_arch_pinned")
    _sync_pull(root2, tmp_path, _COMMIT_1, items)
    repo.remove_note_file(root2, _ID_A)
    repo.write_note_bytes(root2, _ID_A, b_a, archived=True)
    assert "Waiting for the bridge: 1 new, 0 edited, 1 removed.\n" in bridge.status(root2)
    assert len(bridge.waiting(root2)) == 2

    root3 = _plain_root(tmp_path, "plain_arch_unpinned")
    _sync_pull(root3, tmp_path, _COMMIT_1, items)
    repo.write_note_bytes(root3, _ID_D, _note_bytes(_ID_D, "D"), archived=True)
    assert "Waiting for the bridge: 1 new, 0 edited, 0 removed.\n" in bridge.status(root3)
    assert len(bridge.waiting(root3)) == 1


def test_status_planned_stale_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    b_a, b_c = _note_bytes(_ID_A, "A"), _note_bytes(_ID_C, "C")
    root = _plain_root(tmp_path)
    _sync_pull(root, tmp_path, _COMMIT_1, [(f"memory/{_ID_A}.md", b_a, "100644", None)])
    repo.write_note_bytes(root, _ID_B, _note_bytes(_ID_B, "B"))
    before_unplanned = _tree_listing(root)
    assert "Push planned, not confirmed" not in _status_ro(root, monkeypatch)
    assert _tree_listing(root) == before_unplanned

    bridge.plan(root)
    state_before = (root / ".aoast/sync-state.json").read_bytes()
    before_planned = _tree_listing(root)
    planned_out = _status_ro(root, monkeypatch)
    assert (root / ".aoast/sync-state.json").read_bytes() == state_before
    assert _tree_listing(root) == before_planned
    assert "Waiting for the bridge: 1 new, 0 edited, 0 removed.\n" in planned_out
    assert (
        "Push planned, not confirmed: 1 changes (confirmed by ./aoast sync done <commit>).\n"
        in planned_out
    )

    _sync_pull(
        root,
        tmp_path,
        _COMMIT_2,
        [(f"memory/{_ID_A}.md", b_a, "100644", None), (f"memory/{_ID_C}.md", b_c, "100644", None)],
    )
    stale_out = _status_ro(root, monkeypatch)
    assert f"Remote commit last confirmed: {_COMMIT_2}\n" in stale_out
    assert (
        "Push planned, not confirmed: 1 changes (stale: run ./aoast sync plan again).\n"
        in stale_out
    )


def test_status_conflicts_held_and_line_order(tmp_path: Path) -> None:
    b_a, b_b = _note_bytes(_ID_A, "A"), _note_bytes(_ID_B, "B")
    skipped_items = [
        (f"memory/{_ID_B}.md", b_b, "120000", None),
        (".aoast/config.toml", b"x", "120000", None),
    ]
    root = _plain_root(tmp_path)
    _sync_pull(
        root, tmp_path, _COMMIT_1, [(f"memory/{_ID_A}.md", b_a, "100644", None), *skipped_items]
    )
    repo.write_note_bytes(root, _ID_A, _note_bytes(_ID_A, "A local"))
    _sync_pull(
        root,
        tmp_path,
        _COMMIT_2,
        [(f"memory/{_ID_A}.md", _note_bytes(_ID_A, "A remote"), "100644", None), *skipped_items],
    )
    assert bridge.status(root) == (
        f"Remote commit last confirmed: {_COMMIT_2}\n"
        "Waiting for the bridge: 0 new, 0 edited, 0 removed.\n"
        "Conflicts: 1 (./aoast check lists them).\n"
        "Held: 2 (./aoast check lists them).\n"
    )
    assert len(bridge.waiting(root)) == 0

    repo.write_note_bytes(root, _ID_C, _note_bytes(_ID_C, "C"))
    bridge.plan(root)
    (root / f"memory/{_ID_D}.md").symlink_to("/etc/hosts")
    assert bridge.status(root) == (
        f"Remote commit last confirmed: {_COMMIT_2}\n"
        "Waiting for the bridge: 1 new, 0 edited, 0 removed.\n"
        "Push planned, not confirmed: 1 changes (confirmed by ./aoast sync done <commit>).\n"
        "Held back locally: 1 (not sendable or in a held unit; ./aoast check lists the invalid ones).\n"
        "Conflicts: 1 (./aoast check lists them).\n"
        "Held: 2 (./aoast check lists them).\n"
    )


def test_status_held_back_locally_symlink_invalid_and_mixed(tmp_path: Path) -> None:
    held_line = "Held back locally: 1 (not sendable or in a held unit; ./aoast check lists the invalid ones).\n"
    root_sym = _plain_root(tmp_path, "plain_sym")
    _sync_pull(root_sym, tmp_path, _COMMIT_1, [])
    (root_sym / "memory").mkdir(exist_ok=True)
    (root_sym / f"memory/{_ID_C}.md").symlink_to("/etc/hosts")
    sym_out = bridge.status(root_sym)
    assert "Waiting for the bridge: 0 new, 0 edited, 0 removed.\n" in sym_out
    assert held_line in sym_out
    assert len(bridge.waiting(root_sym)) == 0

    repo.write_note_bytes(root_sym, _ID_D, _note_bytes(_ID_D, "D"))
    mixed_out = bridge.status(root_sym)
    assert "Waiting for the bridge: 1 new, 0 edited, 0 removed.\n" in mixed_out
    assert held_line in mixed_out
    assert bridge.waiting(root_sym) == [f"memory/{_ID_D}.md"]

    root_inv = _plain_root(tmp_path, "plain_inv")
    _sync_pull(root_inv, tmp_path, _COMMIT_1, [])
    repo.write_note_bytes(root_inv, _ID_D, b"not valid frontmatter")
    inv_out = bridge.status(root_inv)
    assert "Waiting for the bridge: 0 new, 0 edited, 0 removed.\n" in inv_out
    assert held_line in inv_out
    assert len(bridge.waiting(root_inv)) == 0


def test_status_invalid_state_raises_and_leaves_folder_unchanged(tmp_path: Path) -> None:
    root = _plain_root(tmp_path)
    (root / ".aoast/sync-state.json").write_text("{bad json", encoding="utf-8")
    before = _tree_listing(root)
    with pytest.raises(AoastError, match="invalid sync state"):
        bridge.status(root)
    assert _tree_listing(root) == before
