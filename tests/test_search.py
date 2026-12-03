"""Unit and CLI tests for search, recent, backlinks, and duplicate-title warnings."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from helpers import init_clone
import pytest

from aoast import cli, commands, index, repo, timeutil
from aoast.errors import AoastError

_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _store(
    clone: Path,
    title: str,
    body: str,
    *,
    tags: tuple[str, ...] = (),
    expiry: str | None = None,
) -> commands.StoreResult:
    return commands.store_note(
        clone,
        commands.NewNote(title=title, tags=tags, body=body, expiry_text=expiry),
    )


def test_bm25_ranking_title_beats_tag_beats_body_with_fillers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _NOW
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    for i in range(12):
        now = _NOW + timedelta(seconds=i)
        _store(clone, f"Filler {i}", f"unrelated background paragraph {i}")

    now = _NOW + timedelta(seconds=20)
    body_hit = _store(clone, "Plain title", "cobalt")
    now = _NOW + timedelta(seconds=21)
    tag_hit = _store(clone, "Another title", "nothing special", tags=("cobalt", "extra"))
    now = _NOW + timedelta(seconds=22)
    title_hit = _store(clone, "Cobalt guide for long title ranking", "general notes")

    assert index.refresh(clone) == []
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=now)
    hits = index.search(clone, "cobalt", filt)
    assert [h.id for h in hits] == [title_hit.note.id, tag_hit.note.id, body_hit.note.id]


def test_search_prefix_multiword_and_tag_expired_and_snippet_clip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _NOW
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    long_body = "alphabet " + ("word " * 40)
    n1 = _store(clone, "One", long_body, tags=("ops",))
    now = _NOW + timedelta(seconds=1)
    n2 = _store(clone, "Two", "alphabet only", tags=("dev",))
    now = _NOW + timedelta(seconds=2)
    n3 = _store(
        clone,
        "Three",
        "alphabet word",
        tags=("ops",),
        expiry="2026-12-03T12:00:05Z",
    )

    assert index.refresh(clone) == []
    # Multi-word AND + prefix
    filt = index.Filter(limit=10, tag=None, include_expired=False, now=_NOW + timedelta(seconds=3))
    assert {h.id for h in index.search(clone, "alp wo", filt)} == {n1.note.id, n3.note.id}

    # Tag filter (exact match, not prefix)
    tag_filt = index.Filter(limit=10, tag="ops", include_expired=False, now=_NOW)
    assert {h.id for h in index.search(clone, "alphabet", tag_filt)} == {n1.note.id, n3.note.id}
    prefix_tag_filt = index.Filter(limit=10, tag="op", include_expired=False, now=_NOW)
    assert index.search(clone, "alphabet", prefix_tag_filt) == []

    # Result limit off-by-one: 3 matching notes, limit=2 returns exactly 2
    lim_filt = index.Filter(limit=2, tag=None, include_expired=False, now=_NOW)
    assert len(index.search(clone, "alphabet", lim_filt)) == 2
    assert len(index.recent(clone, lim_filt)) == 2

    # Snippet clipped to 160 chars
    hits = index.search(clone, "alphabet", filt)
    n1_hit = next(h for h in hits if h.id == n1.note.id)
    assert len(n1_hit.snippet) == 160
    assert n1_hit.snippet.endswith("...")

    # Expired hidden by default, shown with include_expired=True
    later = _NOW + timedelta(seconds=10)
    hidden = index.search(clone, "alphabet", index.Filter(10, None, False, later))
    assert {h.id for h in hidden} == {n1.note.id, n2.note.id}
    shown = index.search(clone, "alphabet", index.Filter(10, None, True, later))
    assert n3.note.id in [h.id for h in shown]


@pytest.mark.parametrize(
    ("query", "expected_msg"),
    [
        ("", "search needs at least one word"),
        ("   \t\n  ", "search needs at least one word"),
        ("_", "search needs at least one word"),
        ('"', "search needs at least one word"),
        ("*", "search needs at least one word"),
        ("a\x00b", "search takes at most"),  # handled cleanly as two words or valid
    ],
)
def test_search_special_and_empty_queries(tmp_path: Path, query: str, expected_msg: str) -> None:
    clone = init_clone(tmp_path / "clone")
    _store(clone, "Foo Bar", "a b c")
    assert index.refresh(clone) == []
    filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    if "\x00" in query:
        hits = index.search(clone, query, filt)
        assert len(hits) == 1
        return
    with pytest.raises(AoastError, match=expected_msg):
        index.search(clone, query, filt)


@pytest.mark.parametrize(
    ("query", "expected_titles"),
    [
        ("a OR b", {"Both A and B", "Plain words"}),
        ("title:x", {"Plain words"}),
        ("NEAR(a b)", {"Plain words"}),
        ("foo_bar", {"Plain words"}),
    ],
)
def test_search_fts5_operators_are_plain_words(
    tmp_path: Path, query: str, expected_titles: set[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    _store(clone, "Plain words", "foo bar near title x a b or")
    _store(clone, "Both A and B", "a b or")
    _store(clone, "Only A", "a only")
    assert index.refresh(clone) == []
    filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    # Must never raise sqlite3.OperationalError; operators behave as required plain words
    assert {h.title for h in index.search(clone, query, filt)} == expected_titles


def test_search_and_recent_validation_bounds(tmp_path: Path) -> None:
    clone = init_clone(tmp_path / "clone")
    assert index.refresh(clone) == []
    for bad_limit in (0, -1, 51):
        bad_filt = index.Filter(limit=bad_limit, tag=None, include_expired=False, now=_NOW)
        with pytest.raises(AoastError, match="limit must be between 1 and 50"):
            index.search(clone, "hello", bad_filt)
        with pytest.raises(AoastError, match="limit must be between 1 and 50"):
            index.recent(clone, bad_filt)

    bad_tag = index.Filter(limit=5, tag="BAD_TAG!", include_expired=False, now=_NOW)
    with pytest.raises(AoastError, match="invalid tag"):
        index.search(clone, "hello", bad_tag)

    long_query = "a" * 1001
    ok_filt = index.Filter(limit=5, tag=None, include_expired=False, now=_NOW)
    with pytest.raises(AoastError, match="at most 1000 characters"):
        index.search(clone, long_query, ok_filt)

    many_words = " ".join(["w"] * 21)
    with pytest.raises(AoastError, match="at most 20 words"):
        index.search(clone, many_words, ok_filt)


def test_commands_formatting_backlink_cap_and_index_failure_degradation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    now = _NOW
    monkeypatch.setattr(timeutil, "utcnow", lambda: now)

    # Empty search and empty recent
    empty_search = commands.search_notes(clone, "anything")
    assert empty_search.text == "No notes found.\nNext: ./aoast recent\n"
    empty_recent = commands.recent_notes(clone)
    assert empty_recent.text == 'No notes found.\nNext: ./aoast store "<title>" --body <text>\n'

    target = _store(clone, "Hub", "hub body", tags=("core",))
    for i in range(12):
        now = _NOW + timedelta(seconds=i + 1)
        _store(clone, f"Linker {i}", f"points to [[{target.short}]]")

    got = commands.get_note(clone, target.short)
    assert got.text.count("linked from: ") == 11
    assert "linked from: and 2 more\n" in got.text

    # Duplicate-title warning on store + same_title cap at 3
    now = _NOW + timedelta(seconds=20)
    dup = _store(clone, "hub", "another body")
    assert dup.warnings == (f'warning: a note titled "Hub" already exists: {target.short}',)
    last_hub = dup
    for idx in range(3):
        now = _NOW + timedelta(seconds=21 + idx)
        last_hub = _store(clone, "Hub", f"copy {idx}")
    assert len(index.same_title(clone, "hub")) == 3

    # Search and recent formatting via CLI
    assert cli.main(["search", "Hub", "--tag", "core"], root=clone) == 0
    out = capsys.readouterr().out
    assert f"{target.short}  Hub  [core]  2026-12-03\n" in out
    assert "    hub body\n" in out
    assert f"Next: ./aoast get {target.short}\n" in out

    assert cli.main(["recent", "--limit", "2"], root=clone) == 0
    recent_out = capsys.readouterr().out
    assert f"Next: ./aoast get {last_hub.short}\n" in recent_out

    # Query starting with dash via `--`
    assert cli.main(["search", "--", "-dash"], root=clone) == 0
    assert "No notes found." in capsys.readouterr().out

    # Empty query exits 1
    assert cli.main(["search", ""], root=clone) == 1
    assert "error: search needs at least one word" in capsys.readouterr().err

    # Index failure degrades get and store gracefully
    def boom(_root: Path) -> list[str]:
        raise AoastError("search index failed: simulated")

    monkeypatch.setattr(index, "refresh", boom)
    degraded_get = commands.get_note(clone, target.short)
    assert degraded_get.warnings == (
        "warning: backlinks unavailable (search index failed: simulated)",
    )
    assert "title: Hub\n" in degraded_get.text

    degraded_store = _store(clone, "Hub", "stored anyway")
    assert degraded_store.warnings == (
        "warning: duplicate-title check skipped (search index failed: simulated)",
    )
    assert repo.load_note(clone, degraded_store.note.id).title == "Hub"


def test_pulled_escape_and_cr_stripped_in_recent_get_and_duplicate_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = init_clone(tmp_path / "clone")
    target = _store(clone, "Target", "body")
    bad_id = "019a0000-0000-7000-8000-000000000099"
    (clone / "memory" / f"{bad_id}.md").write_text(
        f"---\nid: {bad_id}\ntitle: Bad\x1b[31mTitle\r\ntags: []\n"
        f"created: 2026-12-03T12:00:30Z\nupdated: 2026-12-03T12:00:30Z\n---\n[[{target.short}]] \x1b[32m\r\n",
        encoding="utf-8",
    )
    assert cli.main(["recent", "--limit", "1"], root=clone) == 0
    recent_esc = capsys.readouterr().out
    assert "\x1b" not in recent_esc and "\r" not in recent_esc

    got_esc = commands.get_note(clone, target.short).text
    assert "linked from:" in got_esc
    assert "\x1b" not in got_esc and "\r" not in got_esc

    dup_esc = _store(clone, "Bad [31mTitle", "dup")
    assert len(dup_esc.warnings) == 1
    assert all("\x1b" not in w and "\r" not in w for w in dup_esc.warnings)
