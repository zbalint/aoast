"""Unit and CLI tests for `aoast archive` and `aoast unarchive`."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import signal

from helpers import init_clone
import pytest

from aoast import cli, commands, index, lock, maintain, notes, repo, timeutil
from aoast.errors import AoastError

_CLOCK = datetime(2026, 12, 3, 10, 0, 0, 1000, tzinfo=UTC)


def test_archive_unarchive_get_and_search_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    target = commands.store_note(clone, commands.NewNote(title="Target", tags=(), body="target"))
    now = _CLOCK + timedelta(milliseconds=1)
    linker = commands.store_note(
        clone, commands.NewNote(title="Linker", tags=(), body=f"see [[{target.short}]]")
    )

    # Archive target
    res_arch = commands.archive_note(clone, target.short, archive=True)
    assert res_arch.note.id == target.note.id
    assert not (clone / "memory" / f"{target.note.id}.md").exists()
    assert (clone / "memory" / "archive" / f"{target.note.id}.md").is_file()

    # get on archived target shows archived: yes and active backlink
    got_target = commands.get_note(clone, target.short).text
    assert "archived: yes\n" in got_target
    assert f"linked from: {linker.short} Linker\n" in got_target

    # get on linker shows (archived) on link line
    got_linker = commands.get_note(clone, linker.short).text
    assert f"links: {target.short} Target (archived)\n" in got_linker

    # search and recent exclude archived target
    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=now)
    assert index.search(clone, "target", filt) == []
    assert [h.id for h in index.recent(clone, filt)] == [linker.note.id]

    # Archive linker too: backlinks on target no longer include archived linker
    commands.archive_note(clone, linker.short, archive=True)
    assert "linked from:" not in commands.get_note(clone, target.short).text

    # Unarchive target
    res_unarch = commands.archive_note(clone, target.short, archive=False)
    assert res_unarch.note.id == target.note.id
    assert (clone / "memory" / f"{target.note.id}.md").is_file()
    assert "archived: yes" not in commands.get_note(clone, target.short).text
    assert index.refresh(clone) == []
    assert [h.id for h in index.search(clone, "target", filt)] == [target.note.id]


def test_archive_unarchive_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(timeutil, "utcnow", lambda: _CLOCK)

    stored = commands.store_note(clone, commands.NewNote(title="Note", tags=(), body="body"))

    with pytest.raises(AoastError, match=f"{stored.short} is not archived"):
        commands.archive_note(clone, stored.short, archive=False)

    commands.archive_note(clone, stored.short, archive=True)
    with pytest.raises(AoastError, match=f"{stored.short} is already archived"):
        commands.archive_note(clone, stored.short, archive=True)


def test_cli_archive_and_unarchive_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(timeutil, "utcnow", lambda: _CLOCK)

    assert cli.main(["store", "CLI Note", "--body", "body"], root=clone) == 0
    store_out = capsys.readouterr().out
    short = store_out.splitlines()[0].split(": ", 1)[0].removeprefix("Stored ")

    code_arch = cli.main(["archive", short], root=clone)
    cap_arch = capsys.readouterr()
    assert code_arch == 0
    assert cap_arch.out == f"Archived {short}: CLI Note\nNext: ./aoast recent\n"
    assert cap_arch.err == ""

    code_unarch = cli.main(["unarchive", short], root=clone)
    cap_unarch = capsys.readouterr()
    assert code_unarch == 0
    assert cap_unarch.out == f"Unarchived {short}: CLI Note\nNext: ./aoast get {short}\n"
    assert cap_unarch.err == ""


def _run_with_alarm(fn: object) -> None:
    def _timeout(_signum: int, _frame: object) -> None:
        raise TimeoutError("operation hung on FIFO")

    prev = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(2)
    try:
        fn()  # type: ignore[operator]
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)


def test_fifo_at_active_path_beside_archived_note_does_not_hang(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    stored = commands.store_note(clone, commands.NewNote(title="Safe", tags=(), body="body"))
    commands.archive_note(clone, stored.short, archive=True)
    os.mkfifo(clone / "memory" / f"{stored.note.id}.md")

    _run_with_alarm(lambda: commands.get_note(clone, stored.short))
    _run_with_alarm(lambda: maintain.check_repository(clone, _CLOCK))

    def _archive_again() -> None:
        with pytest.raises(AoastError, match="already archived"):
            commands.archive_note(clone, stored.short, archive=True)

    _run_with_alarm(_archive_again)
    assert cli.main(["get", stored.short], root=clone) == 0
    with lock.hold(clone):
        assert (clone / ".aoast").is_dir()


def test_esc_title_cleaned_in_get_archive_unarchive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    evil_id = "019a0000-0000-7000-8000-000000000020"
    repo.write_note_file(
        clone,
        notes.Note(
            id=evil_id,
            title="Bad\x1b[31mNote",
            tags=(),
            created=_CLOCK,
            updated=_CLOCK,
            expiry=None,
            body="body",
        ),
    )
    linker = commands.store_note(
        clone, commands.NewNote(title="Linker", tags=(), body=f"see [[{evil_id[:13]}]]")
    )

    got_evil = commands.get_note(clone, evil_id[:13]).text
    assert "\x1b" not in got_evil
    assert "title: Bad [31mNote\n" in got_evil

    got_linker = commands.get_note(clone, linker.short).text
    assert "\x1b" not in got_linker
    assert f"links: {evil_id[:13]} Bad [31mNote\n" in got_linker

    assert cli.main(["archive", evil_id[:13]], root=clone) == 0
    arch_out = capsys.readouterr().out
    assert "\x1b" not in arch_out
    assert "Bad [31mNote" in arch_out

    assert cli.main(["unarchive", evil_id[:13]], root=clone) == 0
    unarch_out = capsys.readouterr().out
    assert "\x1b" not in unarch_out
    assert "Bad [31mNote" in unarch_out
