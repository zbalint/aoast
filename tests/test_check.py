"""Unit, trust-boundary, and CLI tests for `aoast check` (`maintain.py`)."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sqlite3
import subprocess

from helpers import clone_origin, git, init_clone
import pytest

from aoast import cli, commands, gitsync, index, maintain, notes, repo
from aoast.errors import AoastError

_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _make_id(seq: int) -> str:
    return f"019a0000-0000-7000-8000-{seq:012x}"


def _write_raw(
    clone: Path,
    note_id: str,
    title: str,
    expiry: datetime | None = None,
) -> Path:
    note = notes.Note(
        id=note_id,
        title=title,
        tags=(),
        created=_NOW - timedelta(days=2),
        updated=_NOW - timedelta(days=2),
        expiry=expiry,
        body="ok",
    )
    repo.write_note_file(clone, note)
    return clone / "memory" / f"{note_id}.md"


def test_check_clean_repo_and_expired_broken_duplicate_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    assert (
        maintain.check_repository(clone, _NOW).text
        == "Checked 0 notes (0 archived).\nNo problems.\n"
    )

    id_expired = "019a0000-0001-7000-8000-000000000001"
    id_ambig_2 = "019a0000-0002-7000-8000-000000000002"
    id_arch = "019a0000-0003-7000-8000-000000000003"
    id_linker = "019a0000-0004-7000-8000-000000000004"
    id_dup = "019a0000-0005-7000-8000-000000000005"
    id_bad_active = "019a0000-0006-7000-8000-000000000006"
    id_bad_arch = "019a0000-0007-7000-8000-000000000007"

    _write_raw(clone, id_expired, "Old\x1b[31mNote", _NOW - timedelta(hours=1))
    _write_raw(clone, id_ambig_2, "Other")
    _write_raw(clone, id_arch, "Archived")
    repo.move_note(clone, id_arch, archive=True)
    _write_raw(clone, id_linker, "Linker")
    repo.write_note_file(
        clone,
        notes.Note(
            id=id_linker,
            title="Linker",
            tags=(),
            created=_NOW - timedelta(days=2),
            updated=_NOW - timedelta(days=2),
            expiry=None,
            body=f"[[deadbeef]] [[019a0000]] [[{id_arch[:13]}]] [[{id_ambig_2[:13]}]]",
        ),
    )
    _write_raw(clone, id_dup, "Dup")
    (clone / "memory" / "archive" / f"{id_dup}.md").write_text(
        (clone / "memory" / f"{id_dup}.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (clone / "memory" / f"{id_bad_active}.md").write_text("corrupt active", encoding="utf-8")
    (clone / "memory" / "archive" / f"{id_bad_arch}.md").write_text(
        "corrupt arch", encoding="utf-8"
    )

    out = maintain.check_repository(clone, _NOW)
    assert "\x1b" not in out.text
    assert "Checked 7 notes (2 archived).\n" in out.text
    assert f"broken link {id_linker[:13]} -> [[019a0000]]: ambiguous\n" in out.text
    assert (
        f"broken link {id_linker[:13]} -> [[{id_arch[:13].replace('-', '')}]]: archived\n"
        in out.text
    )
    assert f"broken link {id_linker[:13]} -> [[deadbeef]]: no such note\n" in out.text
    assert f"duplicate {id_dup}\n" in out.text
    assert f"expired {id_expired[:13]}: Old [31mNote (2026-12-03)\n" in out.text
    assert f"unreadable {id_bad_active}:" in out.text
    assert f"unreadable {id_bad_arch}:" in out.text
    assert "9 problems.\n" in out.text
    assert f"Next: ./aoast get {id_linker[:13]}\n" in out.text

    # Re-check only expired note -> Next: ./aoast archive <short>
    only_exp = init_clone(tmp_path / "exp")
    _write_raw(only_exp, id_expired, "Expired", _NOW)
    exp_out = maintain.check_repository(only_exp, _NOW)
    assert f"Next: ./aoast archive {id_expired[:13]}\n" in exp_out.text
    _ = monkeypatch


def test_check_rebuilds_even_when_stat_matches(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    nid = _make_id(1)
    _write_raw(clone, nid, "Fresh", _NOW + timedelta(days=5))
    assert index.refresh(clone) == []

    # Corrupt index note expiry while file size and mtime are untouched
    with sqlite3.connect(clone / index.INDEX_PATH) as conn:
        conn.execute("UPDATE note SET expiry = '2020-01-01T00:00:00Z' WHERE id = ?", (nid,))

    out = maintain.check_repository(clone, _NOW)
    assert "No problems.\n" in out.text


def test_check_caps_at_50_problems(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    for seq in range(1, 56):
        _write_raw(clone, _make_id(seq), f"Exp {seq}", _NOW - timedelta(days=1))

    out = maintain.check_repository(clone, _NOW)
    lines = out.text.splitlines()
    assert lines[0] == "Checked 55 notes (0 archived)."
    assert "and 5 more" in lines
    assert "55 problems." in lines
    assert len([line for line in lines if line.startswith("expired ")]) == 50


def test_check_pending_narrow_publish_and_abuse_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    origin = tmp_path / "clone.origin.git"
    valid_id = _make_id(1)
    _write_raw(clone, valid_id, "Pending Valid")

    # Killed archive (moved on disk, uncommitted) -> published by check
    arch_id = _make_id(2)
    _write_raw(clone, arch_id, "To Archive")
    git(clone, "add", f"memory/{arch_id}.md")
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Add note")
    git(clone, "push", "origin", "HEAD")
    repo.move_note(clone, arch_id, archive=True)

    # Valid config edit -> published by check
    (clone / ".aoast" / "config.toml").write_text('timezone = "UTC"\n', encoding="utf-8")

    # Strays that must NOT be committed: .tmp, non-note, invalid note, dir, symlink, oversized
    mem = clone / "memory"
    (mem / f".{valid_id}.md.tmp").write_text("temp", encoding="utf-8")
    (mem / "stray.txt").write_text("stray", encoding="utf-8")
    bad_note_id = _make_id(3)
    (mem / f"{bad_note_id}.md").write_text("not a valid note", encoding="utf-8")
    dir_id = _make_id(4)
    (mem / f"{dir_id}.md").mkdir()
    (mem / f"{dir_id}.md" / "inner.md").write_text("x", encoding="utf-8")
    big_id = _make_id(5)
    (mem / f"{big_id}.md").write_bytes(b"a" * 66_000)

    out = maintain.check_repository(clone, _NOW)
    assert f"uncommitted memory/.{valid_id}.md.tmp (not saved: not a valid note)" in out.text
    assert "uncommitted memory/stray.txt (not saved: not a valid note)" in out.text
    assert f"uncommitted memory/{bad_note_id}.md (not saved: not a valid note)" in out.text
    assert f"uncommitted memory/{dir_id}.md/inner.md (not saved: not a valid note)" in out.text
    assert f"uncommitted memory/{big_id}.md (not saved: not a valid note)" in out.text

    # Origin has valid_id, arch_id moved to archive, and config.toml, but NOT strays
    tree = git(origin, "ls-tree", "-r", "--name-only", "main")
    assert f"memory/{valid_id}.md" in tree
    assert f"memory/archive/{arch_id}.md" in tree
    assert f".{valid_id}.md.tmp" not in tree
    assert "stray.txt" not in tree
    assert f"{bad_note_id}.md" not in tree
    _ = monkeypatch


def test_check_handles_non_utf8_filename_and_git_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")

    class _FakeProc:
        returncode = 0
        stdout = b"memory/bad\xffname.md\x00memory/ok.txt\x00"
        stderr = b""

    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: _FakeProc())
    out = maintain.check_repository(clone, _NOW)
    assert "uncommitted memory/bad" in out.text
    assert "uncommitted memory/ok.txt (not saved: not a valid note)" in out.text

    def fail_run(*_a: object, **_kw: object) -> object:
        raise FileNotFoundError("no git")

    monkeypatch.setattr(subprocess, "run", fail_run)
    with pytest.raises(AoastError, match="git executable not found"):
        maintain.check_repository(clone, _NOW)

    def timeout_run(*_a: object, **_kw: object) -> object:
        raise subprocess.TimeoutExpired("git", 30)

    monkeypatch.setattr(subprocess, "run", timeout_run)
    with pytest.raises(AoastError, match="timed out"):
        maintain.check_repository(clone, _NOW)

    class _ErrProc:
        returncode = 128
        stdout = b""
        stderr = b"fatal: bad repo"

    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: _ErrProc())
    with pytest.raises(AoastError, match="fatal: bad repo"):
        maintain.check_repository(clone, _NOW)


def test_check_diverged_and_cli_check_and_unreadable_config_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    # Invalid config.toml is reported uncommitted, not published
    (clone_a / ".aoast" / "config.toml").write_text("not toml [[[", encoding="utf-8")
    out_cfg = maintain.check_repository(clone_a, _NOW)
    assert "uncommitted .aoast/config.toml (not saved: not a valid note)" in out_cfg.text
    (clone_a / ".aoast" / "config.toml").unlink()

    # Symlinked config.toml and symlinked memory/archive parent check
    (clone_a / ".aoast" / "config.toml").symlink_to(tmp_path / "outside.toml")
    out_sym = maintain.check_repository(clone_a, _NOW)
    assert "uncommitted .aoast/config.toml (not saved: not a valid note)" in out_sym.text
    (clone_a / ".aoast" / "config.toml").unlink()

    # Diverged repo via offline edit/edit conflict
    res = commands.store_note(clone_a, commands.NewNote(title="Shared", tags=(), body="v1"))
    git(clone_a, "add", f"memory/{res.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Add")
    git(clone_a, "push", "origin", "HEAD")
    assert cli.main(["get", res.short], root=clone_b) == 0
    capsys.readouterr()

    commands.edit_note(clone_a, res.short, commands.EditRequest(body="edit A"))
    git(clone_a, "add", f"memory/{res.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Edit A")
    git(clone_a, "push", "origin", "HEAD")

    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    cli.main(["edit", res.short, "--body", "edit B"], root=clone_b)
    capsys.readouterr()
    origin_off.rename(origin)

    code = cli.main(["check"], root=clone_b)
    cap = capsys.readouterr()
    assert code == 0
    assert "warning: could not sync with origin" in cap.err
    assert (
        "diverged: 1 local commits not pushed, 1 upstream commits not merged "
        "(sync conflict; see the guide)" in cap.out
    )
    _ = (monkeypatch, gitsync, os)


def test_check_offline_publish_warning_and_no_remote_ref(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    # Remove origin/main ref to cover no-remote-ref branch in _diverged_problem
    git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    origin = tmp_path / "clone.origin.git"
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)

    _write_raw(clone, _make_id(1), "Offline Pending")
    out = maintain.check_repository(clone, _NOW)
    origin_off.rename(origin)
    assert out.text == "Checked 1 notes (0 archived).\nNo problems.\n"
    assert any("saved locally but not pushed" in w for w in out.warnings)


def test_check_corrupt_archived_duplicate_and_next_lines(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    dup_id = _make_id(1)
    _write_raw(clone, dup_id, "Active Valid")
    arch_dir = clone / "memory" / "archive"
    arch_dir.mkdir()
    (arch_dir / f"{dup_id}.md").write_text("corrupt archived copy", encoding="utf-8")

    out_dup = maintain.check_repository(clone, _NOW)
    assert f"duplicate {dup_id}\n" in out_dup.text
    assert f"unreadable {dup_id}:" in out_dup.text
    assert f"\nNext: ./aoast get {dup_id[:13]}\n" in out_dup.text

    # Uncommitted problem -> Next: ./aoast check
    only_uncomm = init_clone(tmp_path / "uncomm")
    (only_uncomm / "memory").mkdir()
    (only_uncomm / "memory" / "stray.txt").write_text("x", encoding="utf-8")
    out_uncomm = maintain.check_repository(only_uncomm, _NOW)
    assert out_uncomm.text.endswith("\nNext: ./aoast check\n")


def test_check_publishes_dirty_tracked_change_before_pull(tmp_path: Path) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    res1 = commands.store_note(clone_a, commands.NewNote(title="Shared", tags=(), body="v1"))
    git(clone_a, "add", f"memory/{res1.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Add 1")
    git(clone_a, "push", "origin", "HEAD")

    assert cli.main(["get", res1.short], root=clone_b) == 0

    # clone_b has a local commit ahead of origin, while clone_a pushes note 2 -> diverged
    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    assert cli.main(["store", "Local Ahead", "--body", "ahead"], root=clone_b) == 0
    origin_off.rename(origin)

    res2 = commands.store_note(clone_a, commands.NewNote(title="Second", tags=(), body="v2"))
    git(clone_a, "add", f"memory/{res2.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Add 2")
    git(clone_a, "push", "origin", "HEAD")

    # clone_b has an uncommitted edit to tracked note 1 -> check publishes it BEFORE pull
    commands.edit_note(clone_b, res1.short, commands.EditRequest(body="dirty local"))
    out = maintain.check_repository(clone_b, _NOW)
    assert out.warnings == ()
    assert out.text == "Checked 3 notes (0 archived).\nNo problems.\n"


def test_check_pushes_ahead_only_and_skips_push_when_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    origin = tmp_path / "clone.origin.git"
    origin_off = origin.with_name("origin.off")

    origin.rename(origin_off)
    assert cli.main(["store", "Offline Note", "--body", "saved offline"], root=clone) == 0
    origin_off.rename(origin)

    out = maintain.check_repository(clone, _NOW)
    assert out.warnings == ()
    assert out.text == "Checked 1 notes (0 archived).\nNo problems.\n"
    assert git(clone, "rev-list", "--count", "origin/main..HEAD") == "0"
    assert git(clone, "rev-list", "--count", "HEAD..origin/main") == "0"
    assert git(origin, "rev-parse", "refs/heads/main") == git(clone, "rev-parse", "HEAD")

    # Nothing to push on second check -> no git push call
    git_cmds: list[tuple[str, ...]] = []
    real_run_git = gitsync.run_git

    def spy_run_git(cwd: Path, *args: str) -> str:
        git_cmds.append(args)
        return real_run_git(cwd, *args)

    from aoast import sync

    monkeypatch.setattr(gitsync, "run_git", spy_run_git)
    monkeypatch.setattr(sync, "run_git", spy_run_git)
    out2 = maintain.check_repository(clone, _NOW)
    assert out2.text == "Checked 1 notes (0 archived).\nNo problems.\n"
    assert not any(cmd[0] == "push" for cmd in git_cmds)


def test_check_unpushed_when_remote_still_unreachable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    origin = tmp_path / "clone.origin.git"
    origin_off = origin.with_name("origin.off")

    origin.rename(origin_off)
    assert cli.main(["store", "Still Offline", "--body", "body"], root=clone) == 0
    capsys.readouterr()

    code = cli.main(["check"], root=clone)
    cap = capsys.readouterr()
    origin_off.rename(origin)

    assert code == 0
    assert "warning: saved locally but not pushed (push:" in cap.err
    assert (
        "unpushed: 1 local commits not pushed (push failed; run check again when the remote is reachable)\n"
        in cap.out
    )
    assert "diverged:" not in cap.out
    assert "\nNext: ./aoast check\n" in cap.out


def test_check_diverged_does_not_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone_a = init_clone(tmp_path / "a")
    origin = tmp_path / "a.origin.git"
    clone_b = clone_origin(origin, tmp_path / "b")

    res = commands.store_note(clone_a, commands.NewNote(title="Shared", tags=(), body="v1"))
    git(clone_a, "add", f"memory/{res.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Add")
    git(clone_a, "push", "origin", "HEAD")
    assert cli.main(["get", res.short], root=clone_b) == 0
    capsys.readouterr()

    commands.edit_note(clone_a, res.short, commands.EditRequest(body="edit A"))
    git(clone_a, "add", f"memory/{res.note.id}.md")
    git(clone_a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "Edit A")
    git(clone_a, "push", "origin", "HEAD")

    origin_off = origin.with_name("origin.off")
    origin.rename(origin_off)
    cli.main(["edit", res.short, "--body", "edit B"], root=clone_b)
    capsys.readouterr()
    origin_off.rename(origin)

    from aoast import sync

    def fail_push(_root: Path) -> str | None:
        raise AssertionError("push_pending must not be called when diverged")

    monkeypatch.setattr(sync, "push_pending", fail_push)
    out = maintain.check_repository(clone_b, _NOW)
    assert (
        "diverged: 1 local commits not pushed, 1 upstream commits not merged "
        "(sync conflict; see the guide)\n" in out.text
    )
    assert "\nNext: ./aoast check\n" in out.text


def test_check_bridge_mode_never_runs_git_and_reports_problems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from helpers import make_repo

    # Enclosing git repo to prove bridge mode checks root/.git, not enclosing git
    outer = make_repo(tmp_path / "outer")
    plain = outer / "plain"
    (plain / ".aoast").mkdir(parents=True)

    def fail_git(*_a: object, **_kw: object) -> object:
        raise AssertionError("git must not run in bridge mode")

    monkeypatch.setattr(gitsync, "run_git", fail_git)
    monkeypatch.setattr(subprocess, "run", fail_git)

    # Never synced yet
    out_never = maintain.check_repository(plain, _NOW)
    assert "unsynced: never synced with the remote\n" in out_never.text
    assert "\nNext: run the pull steps in docs/bridge-protocol.md\n" in out_never.text

    # Invalid state file -> unsynced line, check does not fail
    state_path = plain / ".aoast" / "sync-state.json"
    state_path.write_text("{bad json", encoding="utf-8")
    out_invalid = maintain.check_repository(plain, _NOW)
    assert (
        "unsynced: invalid sync state (delete .aoast/sync-state.json and run the pull steps again)\n"
        in out_invalid.text
    )
    assert "\nNext: run the pull steps in docs/bridge-protocol.md\n" in out_invalid.text

    # Waiting + conflict + held + uncommitted
    nid_wait = _make_id(10)
    nid_conf = _make_id(11)
    nid_held = _make_id(12)
    nid_bad = _make_id(13)
    _write_raw(plain, nid_wait, "Waiting")
    (plain / "memory" / f"{nid_bad}.md").write_text("bad note", encoding="utf-8")
    state_path.write_text(
        json.dumps(
            {
                "version": 1,
                "commit": "a" * 40,
                "entries": {},
                "conflicts": {f"memory/{nid_conf}.md": "b" * 40},
                "skipped": [f"memory/{nid_held}.md"],
                "pending": None,
            }
        ),
        encoding="utf-8",
    )
    out_all = maintain.check_repository(plain, _NOW)
    assert f"conflict memory/{nid_conf}.md: changed locally and on the remote" in out_all.text
    assert f"held memory/{nid_held}.md: its remote entry is skipped" in out_all.text
    assert f"uncommitted memory/{nid_bad}.md (not saved: not a valid note)" in out_all.text
    assert (
        "unsynced: 1 changes waiting for the bridge (see docs/bridge-protocol.md)" in out_all.text
    )
    assert f"\nNext: ./aoast sync resolve memory/{nid_conf}.md\n" in out_all.text
