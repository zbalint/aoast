from datetime import UTC, datetime, timedelta
import re

import pytest

from aoast import notes
from aoast.errors import AoastError

_BASE_TIME = datetime(2026, 12, 3, 12, 0, 0, 123000, tzinfo=UTC)
_VALID_ID = "019ae4f1-2345-7abc-8def-0123456789ab"
_STAMP = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def test_new_id_format_timestamp_and_uniqueness() -> None:
    nid = notes.new_id(_BASE_TIME)
    assert len(nid) == 36
    assert nid == nid.lower()
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", nid)
    expected_ms = int(_BASE_TIME.timestamp() * 1000)
    assert nid.replace("-", "")[:12] == f"{expected_ms:012x}"

    next_ms = notes.new_id(_BASE_TIME + timedelta(milliseconds=1))
    assert nid[:13] != next_ms[:13]
    assert nid < next_ms

    many = {notes.new_id(_BASE_TIME) for _ in range(1000)}
    assert len(many) == 1000


def test_short_id_disambiguates_from_13_to_16() -> None:
    a = "019ae4f1-2345-7000-8000-000000000001"
    b = "019ae4f1-2345-7100-8000-000000000002"
    c = "019ae4f1-9999-7000-8000-000000000003"
    all_ids = [a, b, c]

    assert notes.short_id(c, all_ids) == "019ae4f1-9999"
    assert len(notes.short_id(c, all_ids)) == 13
    assert notes.short_id(a, all_ids) == "019ae4f1-2345-70"
    assert len(notes.short_id(a, all_ids)) == 16


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0193abcd", "0193abcd"),
        ("0193abcd-1234", "0193abcd1234"),
    ],
)
def test_normalize_prefix_valid(raw: str, expected: str) -> None:
    assert notes.normalize_prefix(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "--------",
        "0193abc-",
        "0193abc",
        "0" * 33,
        "0193ABCD",
        "abc/def12345",
        "abcdef12\n",
        "../etc/passwd",
        "/etc/passwd",
    ],
)
def test_normalize_prefix_rejects_invalid(bad: str) -> None:
    with pytest.raises(AoastError, match="an id prefix is 8 to 32 hex digits"):
        notes.normalize_prefix(bad)


@pytest.mark.parametrize(
    ("title", "tags", "expiry", "body"),
    [
        ("Plain title", (), None, "hello"),
        ("Title: [with] brackets", ("alpha", "beta-2"), _STAMP + timedelta(days=1), "body\n---"),
        ("With id line", ("t",), None, "id: other\n---\n\tline\u2028kept"),
    ],
)
def test_render_and_parse_round_trip(
    title: str, tags: tuple[str, ...], expiry: datetime | None, body: str
) -> None:
    note = notes.Note(
        id=_VALID_ID,
        title=title,
        tags=tags,
        created=_STAMP,
        updated=_STAMP,
        expiry=expiry,
        body=body,
    )
    rendered = notes.render_note(note)
    assert notes.parse_note(rendered, "test.md") == note


def test_parse_note_accepts_reordered_keys_and_no_trailing_newline() -> None:
    text = (
        "---\n"
        "updated: 2026-12-03T12:00:00Z\n"
        "tags: [a, b]\n"
        f"id: {_VALID_ID}\n"
        "title: Reordered\n"
        "created: 2026-12-03T12:00:00Z\n"
        "---\n"
        "body without trailing newline"
    )
    parsed = notes.parse_note(text, "reordered.md")
    assert parsed.title == "Reordered"
    assert parsed.tags == ("a", "b")
    assert parsed.body == "body without trailing newline"


@pytest.mark.parametrize(
    ("text", "expected_msg"),
    [
        ("id: x\n---\nhi\n", "missing opening '---'"),
        ("---\nid: x\nhi\n", "missing closing '---'"),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\nextra: 1\n---\nhi\n",
            "unknown front-matter key 'extra'",
        ),
        (
            f"---\nid: {_VALID_ID}\nid: {_VALID_ID}\ntitle: T\ntags: []\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "duplicate front-matter key 'id'",
        ),
        (
            "---\ntitle: T\ntags: []\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "missing front-matter key\\(s\\): id",
        ),
        (
            f"---\nid: {_VALID_ID}\ntags: []\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "missing front-matter key\\(s\\): title",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "missing front-matter key\\(s\\): tags",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "missing front-matter key\\(s\\): created",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\ncreated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "missing front-matter key\\(s\\): updated",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\ncreated: bad\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "invalid created:",
        ),
        (
            "---\nid: not-a-uuid\ntitle: T\ntags: []\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "invalid note id",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: [a,,b]\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "invalid tag ''",
        ),
        (
            f"---\nid: {_VALID_ID}\ntitle: T\ntags: [BadTag]\ncreated: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n---\nhi\n",
            "invalid tag 'BadTag'",
        ),
    ],
)
def test_parse_note_failures_name_source(text: str, expected_msg: str) -> None:
    with pytest.raises(AoastError, match=f"bad-note\\.md:.*{expected_msg}"):
        notes.parse_note(text, "bad-note.md")


def test_validate_new_accepts_exact_limits() -> None:
    max_title = "a" * 120
    max_tags = tuple(f"tag-{i}" for i in range(8))
    max_tag_len = ("a" * 40,)
    max_body = "b" * 20_000
    notes.validate_new(max_title, max_tags, max_body)
    notes.validate_new("ok", max_tag_len, "line\twith\n\u2028ok")


@pytest.mark.parametrize(
    ("title", "tags", "body", "expected_msg"),
    [
        ("", (), "ok", "title must not be empty"),
        ("a" * 121, (), "ok", "title must be at most 120 characters"),
        ("a", tuple(f"t{i}" for i in range(9)), "ok", "at most 8 tags are allowed"),
        ("a", ("a" * 41,), "ok", "invalid tag"),
        ("a", ("Bad",), "ok", "invalid tag"),
        ("a", ("dup", "dup"), "ok", "duplicate tag 'dup'"),
        ("a", (), "", "body must not be empty"),
        ("a", (), "é" * 10_001, "body must be at most 20000 UTF-8 bytes"),
        ("a", (), "bad\x00body", "body must not contain control characters"),
        ("a", (), "bad\x85body", "body must not contain control characters"),
    ],
)
def test_validate_new_rejects_violations(
    title: str, tags: tuple[str, ...], body: str, expected_msg: str
) -> None:
    with pytest.raises(AoastError, match=expected_msg):
        notes.validate_new(title, tags, body)


@pytest.mark.parametrize(
    "bad_title",
    [
        "x\nexpiry: 2000-01-01T00:00:00Z",
        "x\ry",
        "x\x0by",
        "x\x85y",
        "x\x9b[0m",
        "x\u2028y",
        "x\x1b[0m",
        "x\x7fy",
    ],
)
def test_validate_new_rejects_title_control_and_line_breaks(bad_title: str) -> None:
    with pytest.raises(AoastError, match="title must not contain control or line-break characters"):
        notes.validate_new(bad_title, (), "body")


_OTHER_ID = "019ae4f1-2345-7abc-8def-0123456789ac"


def test_render_without_supersession_is_byte_identical_round_trip() -> None:
    plain = notes.Note(
        id=_VALID_ID,
        title="Plain",
        tags=(),
        created=_STAMP,
        updated=_STAMP,
        expiry=None,
        body="hello",
    )
    expected_plain = (
        "---\n"
        f"id: {_VALID_ID}\n"
        "title: Plain\n"
        "tags: []\n"
        "created: 2026-12-03T12:00:00Z\n"
        "updated: 2026-12-03T12:00:00Z\n"
        "---\n"
        "hello\n"
    )
    assert notes.render_note(plain) == expected_plain
    assert notes.parse_note(expected_plain, "plain.md") == plain


def test_render_and_parse_round_trip_with_supersession() -> None:
    sup = notes.Note(
        id=_VALID_ID,
        title="Old",
        tags=("a",),
        created=_STAMP,
        updated=_STAMP,
        expiry=_STAMP + timedelta(days=1),
        body="body",
        superseded_by=_OTHER_ID,
        supersede_reason="replaced by newer decision",
    )
    rendered = notes.render_note(sup)
    assert "expiry: 2026-12-04T12:00:00Z\nsuperseded_by: " in rendered
    assert (
        f"superseded_by: {_OTHER_ID}\nsupersede_reason: replaced by newer decision\n---" in rendered
    )
    assert notes.parse_note(rendered, "sup.md") == sup


@pytest.mark.parametrize(
    ("extra_fm", "expected_msg"),
    [
        (f"superseded_by: {_OTHER_ID}\n", "must appear together"),
        ("supersede_reason: only reason\n", "must appear together"),
        ("superseded_by: not-a-uuid\nsupersede_reason: ok\n", "invalid superseded_by"),
        (f"superseded_by: {_VALID_ID}\nsupersede_reason: self\n", "cannot supersede itself"),
        (f"superseded_by: {_OTHER_ID}\nsupersede_reason: \n", "supersede_reason"),
        (f"superseded_by: {_OTHER_ID}\nsupersede_reason:  padded \n", "supersede_reason"),
        (f"superseded_by: {_OTHER_ID}\nsupersede_reason: {'x' * 201}\n", "supersede_reason"),
        (f"superseded_by: {_OTHER_ID}\nsupersede_reason: bad\x1b[0m\n", "supersede_reason"),
    ],
)
def test_parse_note_rejects_invalid_supersession_fields(extra_fm: str, expected_msg: str) -> None:
    text = (
        f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"{extra_fm}---\nhi\n"
    )
    with pytest.raises(AoastError, match=f"bad\\.md:.*{expected_msg}"):
        notes.parse_note(text, "bad.md")


@pytest.mark.parametrize(
    ("bad_reason", "expected_msg"),
    [
        ("", "empty"),
        ("x" * 201, "200"),
        (" leading", "whitespace"),
        ("trailing ", "whitespace"),
        ("bad\nline", "control"),
        ("bad\u2028line", "control"),
        ("bad\x1b[0m", "control"),
    ],
)
def test_validate_reason_rejects_invalid(bad_reason: str, expected_msg: str) -> None:
    with pytest.raises(AoastError, match=expected_msg):
        notes.validate_reason(bad_reason)


def test_validate_reason_accepts_exact_limit() -> None:
    notes.validate_reason("a" * 200)


def test_follow_successors_chain_cycles_cap_and_none() -> None:
    plain_map = {"a": "b", "b": "c", "c": None}
    assert notes.follow_successors("a", plain_map.get) == notes.SuccessorChain(
        ids=("b", "c"), cycle=False
    )

    cycle_start = {"a": "b", "b": "a"}
    assert notes.follow_successors("a", cycle_start.get) == notes.SuccessorChain(
        ids=("b",), cycle=True
    )

    leads_into = {"a": "b", "b": "c", "c": "b"}
    assert notes.follow_successors("a", leads_into.get) == notes.SuccessorChain(
        ids=("b", "c"), cycle=True
    )

    long_map = {f"n{i}": f"n{i + 1}" for i in range(101)}
    capped = notes.follow_successors("n0", long_map.get)
    assert len(capped.ids) == 100
    assert capped.ids[0] == "n1"
    assert capped.ids[-1] == "n100"
    assert capped.cycle is False


def _rel_id(n: int) -> str:
    return f"019a0000-{n:04x}-7000-8000-000000000001"


def test_relation_constants_and_round_trip() -> None:
    assert notes.RELATION_KINDS == ("rationale", "evidence", "related")
    assert notes.MAX_RELATIONS == 20
    note = notes.Note(
        id=_VALID_ID,
        title="Decision",
        tags=("arch",),
        created=_STAMP,
        updated=_STAMP,
        expiry=None,
        body="body",
        superseded_by=_OTHER_ID,
        supersede_reason="newer",
        relations=(
            notes.Relation(kind="rationale", target=_rel_id(1), why="key: value in explanation"),
            notes.Relation(kind="related", target=_rel_id(2), why=None),
        ),
    )
    rendered = notes.render_note(note)
    expected_block = (
        f"supersede_reason: newer\n"
        f"relations:\n"
        f"  - rationale {_rel_id(1)} - key: value in explanation\n"
        f"  - related {_rel_id(2)}\n"
        f"---"
    )
    assert expected_block in rendered
    assert notes.parse_note(rendered, "rel.md") == note


def test_parse_note_relations_trailing_space_and_20_limit() -> None:
    items = "\n".join(f"  - related {_rel_id(i + 1)}" for i in range(20))
    text = (
        f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"relations: \n{items}\n---\nhi\n"
    )
    parsed = notes.parse_note(text, "twenty.md")
    assert len(parsed.relations) == 20


@pytest.mark.parametrize(
    ("extra_fm", "expected_msg"),
    [
        ("relations:\n", "bad.md: empty relations block"),
        ("relations: []\n", "bad.md: malformed relations '[]'"),
        (
            f"relations:\n  - related {_OTHER_ID} \n",
            f"bad.md: malformed relation line '  - related {_OTHER_ID} '",
        ),
        (
            f"relations:\n\n  - related {_OTHER_ID}\n",
            "bad.md: malformed relation line ''",
        ),
        (
            f"  - related {_OTHER_ID}\n",
            f"bad.md: malformed relation line '  - related {_OTHER_ID}'",
        ),
        ("  indented: val\n", "bad.md: malformed relation line '  indented: val'"),
        (
            f"relations:\n  - causes {_OTHER_ID}\n",
            "bad.md: invalid relation kind 'causes'",
        ),
        (
            "relations:\n  - related not-a-uuid\n",
            "bad.md: invalid relation target 'not-a-uuid'",
        ),
        (
            f"relations:\n  - related {_VALID_ID}\n",
            "bad.md: note cannot relate to itself",
        ),
        (
            f"relations:\n  - related {_OTHER_ID}\n  - evidence {_OTHER_ID}\n",
            f"bad.md: duplicate relation target {_OTHER_ID}",
        ),
        (
            "relations:\n" + "\n".join(f"  - related {_rel_id(i + 1)}" for i in range(21)) + "\n",
            "bad.md: more than 20 relations",
        ),
        (
            f"relations:\n  - related {_OTHER_ID} -  padded \n",
            "bad.md: invalid relation explanation: explanation must not have leading or trailing whitespace",
        ),
        (
            f"relations:\n  - related {_OTHER_ID} - {'x' * 201}\n",
            "bad.md: invalid relation explanation: explanation must be at most 200 characters",
        ),
        (
            f"relations:\n  - related {_OTHER_ID} - bad\x1b[0m\n",
            "bad.md: invalid relation explanation: explanation must not contain control or line-break characters",
        ),
    ],
)
def test_parse_note_rejects_invalid_relations(extra_fm: str, expected_msg: str) -> None:
    text = (
        f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"{extra_fm}---\nhi\n"
    )
    with pytest.raises(AoastError) as exc_info:
        notes.parse_note(text, "bad.md")
    assert str(exc_info.value) == expected_msg


@pytest.mark.parametrize(
    ("bad_expl", "expected_msg"),
    [
        ("", "explanation must not be empty"),
        ("x" * 201, "explanation must be at most 200 characters"),
        (" leading", "explanation must not have leading or trailing whitespace"),
        ("trailing ", "explanation must not have leading or trailing whitespace"),
        ("bad\nline", "explanation must not contain control or line-break characters"),
        ("bad\u2028line", "explanation must not contain control or line-break characters"),
        ("bad\x1b[0m", "explanation must not contain control or line-break characters"),
    ],
)
def test_validate_explanation_rejects_invalid(bad_expl: str, expected_msg: str) -> None:
    with pytest.raises(AoastError) as exc_info:
        notes.validate_explanation(bad_expl)
    assert str(exc_info.value) == expected_msg


def test_validate_explanation_accepts_exact_limit() -> None:
    notes.validate_explanation("a" * 200)


def test_note_without_status_renders_unchanged_contract() -> None:
    text = (
        f"---\n"
        f"id: {_VALID_ID}\n"
        f"title: Plain\n"
        f"tags: [alpha]\n"
        f"created: 2026-12-03T12:00:00Z\n"
        f"updated: 2026-12-03T12:00:00Z\n"
        f"expiry: 2026-12-04T12:00:00Z\n"
        f"superseded_by: {_OTHER_ID}\n"
        f"supersede_reason: newer\n"
        f"---\n"
        f"plain body\n"
    )
    parsed = notes.parse_note(text, "plain.md")
    assert notes.render_note(parsed) == text


@pytest.mark.parametrize("status", ["planned", "in-progress", "done"])
def test_status_round_trip_and_render_order(status: str) -> None:
    assert notes.TASK_STATUSES == ("planned", "in-progress", "done")
    note = notes.Note(
        id=_VALID_ID,
        title="Task",
        tags=("work",),
        created=_STAMP,
        updated=_STAMP,
        expiry=_STAMP + timedelta(days=1),
        body="task body",
        superseded_by=_OTHER_ID,
        supersede_reason="newer",
        status=status,
    )
    rendered = notes.render_note(note)
    expected = f"expiry: 2026-12-04T12:00:00Z\nstatus: {status}\nsuperseded_by: {_OTHER_ID}\n"
    assert expected in rendered
    assert notes.parse_note(rendered, "task.md") == note


@pytest.mark.parametrize(
    ("extra_fm", "expected_msg"),
    [
        ("status: bogus\n", "bad.md: invalid status 'bogus'"),
        ("status:\n", "bad.md: invalid status ''"),
        ("status: planned\nstatus: done\n", "bad.md: duplicate front-matter key 'status'"),
    ],
)
def test_parse_note_rejects_invalid_status(extra_fm: str, expected_msg: str) -> None:
    text = (
        f"---\nid: {_VALID_ID}\ntitle: T\ntags: []\n"
        f"created: 2026-12-03T12:00:00Z\nupdated: 2026-12-03T12:00:00Z\n"
        f"{extra_fm}---\nhi\n"
    )
    with pytest.raises(AoastError) as exc_info:
        notes.parse_note(text, "bad.md")
    assert str(exc_info.value) == expected_msg
