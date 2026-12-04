from datetime import UTC, datetime, timedelta
import io
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

from helpers import init_clone

from aoast import cli, commands, repo, timeutil
from aoast.errors import AoastError

_BUDAPEST = ZoneInfo("Europe/Budapest")
_CLOCK = datetime(2026, 12, 3, 10, 0, 0, 1000, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "tz", "expected"),
    [
        ("2026-01-15", _BUDAPEST, datetime(2026, 1, 15, 22, 59, 59, tzinfo=UTC)),
        ("2026-07-15", _BUDAPEST, datetime(2026, 7, 15, 21, 59, 59, tzinfo=UTC)),
        ("2026-03-29T02:30:00", _BUDAPEST, datetime(2026, 3, 29, 1, 30, 0, tzinfo=UTC)),
        ("2026-06-01T12:00:00+02:00", None, datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)),
        ("2026-06-01T10:00:00Z", None, datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)),
    ],
)
def test_parse_expiry_valid_forms(text: str, tz: ZoneInfo | None, expected: datetime) -> None:
    assert timeutil.parse_expiry(text, tz) == expected


@pytest.mark.parametrize("text", ["2026-01-15", "2026-01-15T12:00:00"])
def test_parse_expiry_without_timezone_raises_constant(text: str) -> None:
    with pytest.raises(AoastError, match=timeutil.TIMEZONE_NOT_SET):
        timeutil.parse_expiry(text, None)


@pytest.mark.parametrize(
    ("text", "tz"),
    [
        ("2026-02-30", _BUDAPEST),
        ("9999-12-31", ZoneInfo("America/New_York")),
        ("2026-06-01T10:00:00.123Z", None),
        ("2026-06-01 10:00:00Z", None),
        ("20261231", _BUDAPEST),
        ("2026-1-1T1:1:1Z", None),
        ("\u0662\u0660\u0662\u0666-01-01", _BUDAPEST),
        ("gibberish", _BUDAPEST),
    ],
)
def test_parse_expiry_rejects_invalid_inputs(text: str, tz: ZoneInfo | None) -> None:
    with pytest.raises(AoastError, match="invalid expiry"):
        timeutil.parse_expiry(text, tz)


def test_store_and_get_round_trip_tags_expiry_and_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    res_a = commands.store_note(clone, commands.NewNote("Target A", (), "target body"))
    assert res_a.warnings == ()

    now = _CLOCK + timedelta(milliseconds=1)
    res_b = commands.store_note(
        clone,
        commands.NewNote(
            title="Note B",
            tags=("alpha", "beta"),
            body=f"see [[{res_a.short}]] and [[deadbeef]]",
            expiry_text="2026-12-10T00:00:00Z",
        ),
    )
    assert res_b.warnings == ("warning: [[deadbeef]] does not match exactly one note",)
    assert res_a.short != res_b.short

    target_path = clone / "memory" / f"{res_a.note.id}.md"
    now = _CLOCK + timedelta(milliseconds=2)
    res_c = commands.store_note(clone, commands.NewNote(title="Target C", tags=(), body="c"))
    target_c_path = clone / "memory" / f"{res_c.note.id}.md"
    target_c_path.unlink()
    target_c_path.symlink_to(tmp_path / "missing.md")

    # Also test ambiguous link and unreadable link in a note D
    now = _CLOCK + timedelta(milliseconds=3)
    res_d = commands.store_note(
        clone,
        commands.NewNote(
            title="Note D",
            tags=(),
            body=(f"[[{res_a.short}]] [[deadbeef]] [[{res_a.note.id[:8]}]] [[{res_c.short}]]"),
        ),
    )

    assert commands.get_note(clone, res_a.short).text == (
        f"id: {res_a.note.id}\n"
        "title: Target A\n"
        "tags:\n"
        "created: 2026-12-03T10:00:00Z\n"
        "updated: 2026-12-03T10:00:00Z\n"
        f"linked from: {res_d.short} Note D\n"
        f"linked from: {res_b.short} Note B\n"
        "---\n"
        "target body\n"
    )

    assert commands.get_note(clone, res_b.short).text == (
        f"id: {res_b.note.id}\n"
        "title: Note B\n"
        "tags: alpha, beta\n"
        "created: 2026-12-03T10:00:00Z\n"
        "updated: 2026-12-03T10:00:00Z\n"
        "expiry: 2026-12-10T00:00:00Z\n"
        f"links: {res_a.short} Target A\n"
        "links: deadbeef (not found)\n"
        "---\n"
        f"see [[{res_a.short}]] and [[deadbeef]]\n"
    )

    now = datetime(2026, 12, 10, 0, 0, 0, tzinfo=UTC)
    assert "expiry: 2026-12-10T00:00:00Z (expired)\n" in commands.get_note(clone, res_b.short).text

    # Note D: found, not found, ambiguous (not found), unreadable (symlink ignored by list_note_ids -> not found; test unreadable via bad file content)
    target_path.write_text("corrupt", encoding="utf-8")
    out_d = commands.get_note(clone, res_d.short)
    assert f"links: {res_a.short} (unreadable)\n" in out_d.text
    assert "links: deadbeef (not found)\n" in out_d.text
    assert f"links: {res_a.note.id[:8]} (not found)\n" in out_d.text
    assert out_d.warnings == (
        f"warning: skipped unreadable note {res_a.note.id} ({clone / 'memory' / f'{res_a.note.id}.md'}: missing opening '---' front-matter delimiter)",
    )


def test_store_rejects_past_expiry_and_ignores_bad_zone_without_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(timeutil, "utcnow", lambda: _CLOCK)

    with pytest.raises(AoastError, match="expiry is in the past"):
        commands.store_note(
            clone,
            commands.NewNote(
                title="Past",
                tags=(),
                body="x",
                expiry_text="2026-12-03T10:00:00Z",
            ),
        )

    (clone / ".aoast" / "config.toml").write_text('timezone = "Bad/Zone"\n', encoding="utf-8")
    res = commands.store_note(clone, commands.NewNote(title="Plain", tags=(), body="ok"))
    assert res.note.title == "Plain"


def test_store_and_get_list_note_ids_once_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    calls = 0
    real_list = repo.list_note_ids

    def counting_list(root: Path, *, include_archived: bool = False) -> list[str]:
        nonlocal calls
        calls += 1
        return real_list(root, include_archived=include_archived)

    monkeypatch.setattr(repo, "list_note_ids", counting_list)
    res1 = commands.store_note(clone, commands.NewNote(title="Target 1", tags=(), body="body 1"))
    assert calls == 3

    res2 = commands.store_note(clone, commands.NewNote(title="Target 2", tags=(), body="body 2"))
    res3 = commands.store_note(
        clone,
        commands.NewNote(
            title="With Two Links",
            tags=(),
            body=f"see [[{res1.note.id}]] and [[{res2.note.id}]]",
        ),
    )

    calls = 0
    out = commands.get_note(clone, res3.note.id)
    assert calls == 3
    assert "Target 1\n" in out.text
    assert "Target 2\n" in out.text

    calls = 0
    commands.search_notes(clone, "Target")
    assert calls == 2

    calls = 0
    commands.recent_notes(clone)
    assert calls == 2


class _RecordingBuffer(io.BytesIO):
    def __init__(self, initial: bytes) -> None:
        super().__init__(initial)
        self.read_sizes: list[int] = []

    def read(self, size: int | None = -1) -> bytes:
        if size is not None:
            self.read_sizes.append(size)
        return super().read(size)


def test_cli_store_stdin_config_and_get_exact_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _CLOCK
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    assert cli.main(["config"], root=clone) == 0
    assert capsys.readouterr().out == "no settings\n"

    assert cli.main(["config", "set", "timezone", "Europe/Budapest"], root=clone) == 0
    assert capsys.readouterr().out == "Set timezone to Europe/Budapest\n"

    assert cli.main(["config"], root=clone) == 0
    assert capsys.readouterr().out == "timezone: Europe/Budapest\n"

    buf = _RecordingBuffer(b"from stdin")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(buf, encoding="utf-8"))
    code = cli.main(
        ["store", "First", "--tag", "a", "--tags", "b,c", "--body", "-", "--expiry", "2999-01-01"],
        root=clone,
    )
    cap = capsys.readouterr()
    assert code == 0
    assert buf.read_sizes == [65_537]
    short1 = cap.out.splitlines()[0].split(": ", 1)[0].removeprefix("Stored ")
    assert cap.out == f"Stored {short1}: First\nNext: ./aoast get {short1}\n"
    assert cap.err == ""

    assert cli.main(["get", short1], root=clone) == 0
    get_out = capsys.readouterr().out
    assert "tags: a, b, c\n" in get_out
    assert "expiry: 2999-01-01T22:59:59Z\n" in get_out
    assert "---\nfrom stdin\n" in get_out

    # Warning on stderr during store (two identical dangling links -> one warning)
    # and tag order: every --tag in order, then --tags items in order
    code2 = cli.main(
        [
            "store",
            "Second",
            "--tags",
            "a,b",
            "--tag",
            "c",
            "--body",
            "[[deadbeef]] and [[deadbeef]]",
        ],
        root=clone,
    )
    cap2 = capsys.readouterr()
    assert code2 == 0
    assert cap2.err == "warning: [[deadbeef]] does not match exactly one note\n"
    short2 = cap2.out.splitlines()[0].split(": ", 1)[0].removeprefix("Stored ")
    assert cli.main(["get", short2], root=clone) == 0
    assert "tags: c, a, b\n" in capsys.readouterr().out


def test_cli_store_stdin_errors_and_missing_body(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "clone")

    assert cli.main(["store", "NoBody"], root=clone) == 1
    assert "missing --body" in capsys.readouterr().err

    big_buf = _RecordingBuffer(b"x" * 70_000)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(big_buf, encoding="utf-8"))
    assert cli.main(["store", "Big", "--body", "-"], root=clone) == 1
    assert big_buf.read_sizes == [65_537]
    assert "exceeds 65536 bytes" in capsys.readouterr().err

    bad_utf8 = _RecordingBuffer(b"\xff")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(bad_utf8, encoding="utf-8"))
    assert cli.main(["store", "BadUtf8", "--body", "-"], root=clone) == 1
    assert "not valid UTF-8" in capsys.readouterr().err

    nul_buf = _RecordingBuffer(b"bad\x00body")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(nul_buf, encoding="utf-8"))
    assert cli.main(["store", "NulStdin", "--body", "-"], root=clone) == 1
    assert "control characters" in capsys.readouterr().err

    assert cli.main(["store", "NulArg", "--body", "bad\x00body"], root=clone) == 1
    assert "control characters" in capsys.readouterr().err

    assert cli.main(["store", "OverArg", "--body", "a" * 20_001], root=clone) == 1
    assert "at most 20000 UTF-8 bytes" in capsys.readouterr().err

    over_stdin = _RecordingBuffer(b"a" * 20_001)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(over_stdin, encoding="utf-8"))
    assert cli.main(["store", "OverStdin", "--body", "-"], root=clone) == 1
    assert "at most 20000 UTF-8 bytes" in capsys.readouterr().err


def test_cli_discovers_root_when_root_omitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = init_clone(tmp_path / "clone")
    monkeypatch.setattr(repo, "PACKAGE_DIR", clone / ".aoast" / "tool" / "aoast")
    assert cli.main(["config"]) == 0
    assert capsys.readouterr().out == "no settings\n"


@pytest.mark.parametrize(
    "bad_prefix",
    ["../x", "/etc/passwd", "ab/" + "1" * 8, "a" * 8 + "\n", "-" * 8, "a" * 7 + "-"],
)
def test_cli_get_rejects_bad_prefix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_prefix: str
) -> None:
    clone = init_clone(tmp_path / "clone")
    assert cli.main(["get", "--", bad_prefix], root=clone) == 1
    assert "an id prefix is 8 to 32 hex digits" in capsys.readouterr().err


def test_cli_get_ignores_symlink_in_memory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    mem = clone / "memory"
    mem.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    link_id = "019ae4f1-2345-7000-8000-000000000001"
    (mem / f"{link_id}.md").symlink_to(outside)

    assert cli.main(["get", "019ae4f1"], root=clone) == 1
    assert "no note starts with 019ae4f1" in capsys.readouterr().err


def test_search_notes_partial_marker_only_for_partial_hits(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    commands.store_note(clone, commands.NewNote(title="Exact", tags=(), body="alpha beta"))

    exact_out = commands.search_notes(clone, "alpha beta")
    assert "No exact match" not in exact_out.text
    assert "Exact" in exact_out.text

    empty_out = commands.search_notes(clone, "alpha missing")
    assert "No exact match" not in empty_out.text
    assert empty_out.text.startswith("No notes found.\n")

    partial_out = commands.search_notes(clone, "alpha beta missing")
    assert partial_out.text.startswith(
        "No exact match; partial matches (each contains at least 2 of your words):\n"
    )
    assert "Exact" in partial_out.text
