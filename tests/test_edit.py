"""Unit and CLI tests for `aoast edit`."""

from datetime import UTC, datetime, timedelta
import io
from pathlib import Path
import sys

from helpers import init_clone
import pytest

from aoast import cli, commands, index, notes, repo, timeutil
from aoast.errors import AoastError

_CLOCK = datetime(2026, 12, 3, 10, 0, 0, 1000, tzinfo=UTC)
_EXPIRY_NEXT = "2026-12-20T00:00:00Z"


def test_edit_note_updates_fields_preserves_id_created_and_bumps_updated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    stored = commands.store_note(
        clone,
        commands.NewNote(
            title="Original",
            tags=("a", "b"),
            body="first line",
            expiry_text="2026-12-10T00:00:00Z",
        ),
    )

    now = _CLOCK + timedelta(hours=2)
    edited = commands.edit_note(
        clone,
        stored.short,
        commands.EditRequest(
            title="  Updated Title  ",
            body="replaced body  \n",
            tags=("c",),
            expiry_text=_EXPIRY_NEXT,
        ),
    )
    assert edited.note.id == stored.note.id
    assert edited.note.created == stored.note.created
    assert edited.note.updated == timeutil.truncate_seconds(now)
    assert edited.note.title == "Updated Title"
    assert edited.note.tags == ("c",)
    assert edited.note.body == "replaced body"
    assert edited.note.expiry == datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC)
    assert edited.warnings == ()


def test_edit_note_append_and_clear_expiry_and_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    stored = commands.store_note(
        clone,
        commands.NewNote(
            title="Keep Title",
            tags=("old",),
            body="initial",
            expiry_text=_EXPIRY_NEXT,
        ),
    )

    now = _CLOCK + timedelta(minutes=5)
    appended = commands.edit_note(
        clone,
        stored.short,
        commands.EditRequest(append="more text  ", tags=(), expiry_text="none"),
    )
    assert appended.note.title == "Keep Title"
    assert appended.note.body == "initial\n\nmore text"
    assert appended.note.tags == ()
    assert appended.note.expiry is None


def test_edit_note_warnings_duplicate_title_and_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    a = commands.store_note(clone, commands.NewNote(title="Alpha", tags=(), body="body a"))
    now = _CLOCK + timedelta(milliseconds=1)
    b = commands.store_note(clone, commands.NewNote(title="Beta", tags=(), body="body b"))
    now = _CLOCK + timedelta(milliseconds=2)
    c = commands.store_note(clone, commands.NewNote(title="Gamma", tags=(), body="body c"))
    repo.move_note(clone, c.note.id, archive=True)

    # Editing body without changing title key: no duplicate-title warning, link to archived is valid
    res1 = commands.edit_note(
        clone,
        a.short,
        commands.EditRequest(body=f"see [[{c.short}]] and [[deadbeef]]"),
    )
    assert res1.warnings == ("warning: [[deadbeef]] does not match exactly one note",)

    # Editing title to match another note warns, but editing title to same key does not self-warn
    res2 = commands.edit_note(clone, a.short, commands.EditRequest(title="  alpha  "))
    assert res2.warnings == ("warning: [[deadbeef]] does not match exactly one note",)

    res3 = commands.edit_note(clone, a.short, commands.EditRequest(title="beta"))
    assert res3.warnings == (
        f'warning: a note titled "Beta" already exists: {b.short}',
        "warning: [[deadbeef]] does not match exactly one note",
    )


def test_edit_note_validation_errors_and_archived_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    stored = commands.store_note(clone, commands.NewNote(title="Base", tags=(), body="x" * 19_990))

    empty_req = commands.EditRequest()
    with pytest.raises(AoastError, match="nothing to edit"):
        commands.edit_note(clone, stored.short, empty_req)

    both_req = commands.EditRequest(body="a", append="b")
    with pytest.raises(AoastError, match="cannot pass both"):
        commands.edit_note(clone, stored.short, both_req)

    # Append crossing 20,000 bytes is refused and file is unchanged
    over_req = commands.EditRequest(append="y" * 20)
    with pytest.raises(AoastError, match="20000 UTF-8 bytes"):
        commands.edit_note(clone, stored.short, over_req)
    assert repo.load_note(clone, stored.note.id).body == "x" * 19_990

    # Archived note cannot be edited
    repo.move_note(clone, stored.note.id, archive=True)
    title_req = commands.EditRequest(title="New")
    with pytest.raises(AoastError, match=f"{stored.short} is archived; run ./aoast unarchive"):
        commands.edit_note(clone, stored.short, title_req)


def test_cli_edit_and_store_empty_tags_and_stdin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    # store accepts --tags ""
    code_store = cli.main(["store", "First", "--tags", "", "--body", "hello"], root=clone)
    out_store = capsys.readouterr()
    assert code_store == 0
    short = out_store.out.splitlines()[0].split(": ", 1)[0].removeprefix("Stored ")
    assert "tags:\n" in commands.get_note(clone, short).text

    # edit with --append - from stdin and --tags a,b
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"from stdin"), encoding="utf-8"))
    code_edit = cli.main(["edit", short, "--append", "-", "--tags", "a,b"], root=clone)
    out_edit = capsys.readouterr()
    assert code_edit == 0
    assert out_edit.out == f"Edited {short}: First\nNext: ./aoast get {short}\n"
    assert out_edit.err == ""

    # edit with --tags "" clears tags
    code_clear = cli.main(["edit", short, "--tags", ""], root=clone)
    capsys.readouterr()
    assert code_clear == 0
    got = commands.get_note(clone, short).text
    assert "tags:\n" in got
    assert "hello\n\nfrom stdin\n" in got

    # Mutually exclusive --body and --append rejected by argparse (exit 2)
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["edit", short, "--body", "a", "--append", "b"], root=clone)
    assert exc_info.value.code == 2

    # edit with no options returns 1
    assert cli.main(["edit", short], root=clone) == 1
    assert "nothing to edit" in capsys.readouterr().err

    # index.refresh after edit picks up updated title/body
    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=now)
    assert [h.short for h in index.search(clone, "stdin", filt)] == [short]


def test_edit_stale_index_self_duplicate_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    stored = commands.store_note(clone, commands.NewNote(title="Original", tags=(), body="body"))
    assert index.refresh(clone) == []

    # Overwrite title on disk keeping exact size and mtime so index stays stale ("Original")
    note_path = clone / "memory" / f"{stored.note.id}.md"
    old_stat = note_path.lstat()
    altered = notes.Note(
        id=stored.note.id,
        title="Changed!",
        tags=(),
        created=stored.note.created,
        updated=stored.note.updated,
        expiry=None,
        body="body",
    )
    repo.write_note_file(clone, altered)
    import os

    os.utime(note_path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))

    res = commands.edit_note(clone, stored.short, commands.EditRequest(title="Original"))
    assert res.warnings == ()


def test_store_link_to_archived_note_and_short_id_uniqueness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    id_a = "019a0000-0000-7000-8000-000000000001"
    note_a = notes.Note(
        id=id_a, title="Archived Target", tags=(), created=now, updated=now, expiry=None, body="x"
    )
    repo.write_note_file(clone, note_a)
    repo.move_note(clone, id_a, archive=True)

    stored = commands.store_note(
        clone, commands.NewNote(title="Linker", tags=(), body=f"see [[{id_a[:13]}]]")
    )
    assert stored.warnings == ()


def test_esc_title_cleaned_in_edit_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = init_clone(tmp_path / "clone")
    nid = "019a0000-0000-7000-8000-000000000010"
    repo.write_note_file(
        clone,
        notes.Note(
            id=nid,
            title="Evil\x1b[31mTitle",
            tags=(),
            created=_CLOCK,
            updated=_CLOCK,
            expiry=None,
            body="body",
        ),
    )
    code = cli.main(["edit", nid[:13], "--body", "updated"], root=clone)
    cap = capsys.readouterr()
    assert code == 1
    assert "\x1b" not in cap.out
    assert "\x1b" not in cap.err
