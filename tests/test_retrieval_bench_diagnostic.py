"""Tests for spec 15 diagnostic retrieval split."""

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
import json
from pathlib import Path

import pytest
from retrieval_bench import __main__ as bench_main
from retrieval_bench import data, diagnostic, queries, score, scratch
from retrieval_bench_fixtures import BENCH_DIR, write_json

_TS = datetime(2026, 8, 1, 10, 0, tzinfo=UTC)


def _note(key: str, title: str | None = None, **extra: object) -> dict[str, object]:
    base: dict[str, object] = {
        "key": key,
        "title": f"Title for {key}" if title is None else title,
        "tags": ["diag", "topic"],
        "body": f"Operational body text for {key}.",
        "updated": "2026-08-01T10:00:00Z",
    }
    base.update(extra)
    return base


def _c_note(key: str, title: str, tags: tuple[str, ...], body: str) -> data.CorpusNote:
    return data.CorpusNote(key=key, title=title, tags=tags, body=body, updated=_TS)


def _qres(
    qid: str,
    cls: str,
    text: str,
    gold: dict[str, int],
    returned: tuple[str, ...],
) -> score.QueryResult:
    return score.QueryResult(queries.Query(qid, cls, f"f-{qid}", text, gold), returned, False)


def _expected_row(
    cls: str,
    pairs: str,
    overlap: str,
    n: int,
    **counts: int,
) -> dict[str, str | int]:
    return {
        "class": cls,
        "pairs": pairs,
        "overlap": overlap,
        "queries": n,
        "rank1": counts.get("r1", 0),
        "rank2_5": counts.get("r2_5", 0),
        "absent": counts.get("absent", 0),
        "grade1_returned": counts.get("g1r", 0),
        "grade1_total": counts.get("g1t", 0),
        "returned_any": counts.get("returned_any", 0),
    }


def _sample_diag_corpus() -> list[data.CorpusNote]:
    return [
        _c_note(
            "c-now",
            "Cooling pump active schedule",
            ("plant", "pump"),
            "Valves cycle with brass seal checks.",
        ),
        _c_note(
            "c-earlier",
            "Cooling pump 2023 draft plan",
            ("plant", "history"),
            "Earlier blueprint for pump layout.",
        ),
        _c_note(
            "n-now",
            "Harbor winch running torque",
            ("harbor", "winch"),
            "Winch running torque stays calibrated.",
        ),
        _c_note(
            "n-earlier",
            "Harbor winch 2022 planning note",
            ("harbor", "history"),
            "Early proposal for winch gearbox.",
        ),
    ]


def _sample_diag_results() -> list[score.QueryResult]:
    return [
        _qres("na-1", "no-answer", "submarine ballast", {}, ("c-now",)),
        _qres("na-2", "no-answer", "glacier drift", {}, ()),
        _qres("p-0", "paraphrase", "glacier drift", {"c-now": 2}, ("c-earlier",)),
        _qres("p-2", "paraphrase", "valves checking", {"c-now": 2}, ("c-now",)),
        # "runs" and "running" are distinct stems in distinct_stems and both match Porter "running".
        _qres(
            "c-new",
            "current",
            "runs running",
            {"n-now": 2, "n-earlier": 1},
            ("c-now", "n-now", "n-earlier"),
        ),
        # Mixed gold (grade-2 in new, grade-1 in corpus) classifies as corpus.
        _qres("c-mix", "current", "torque zebra", {"n-now": 2, "c-earlier": 1}, ("n-now",)),
        _qres("h-new", "history", "early zebra", {"n-earlier": 2, "n-now": 1}, ("n-now",)),
    ]


def _write_diagnostic_notes(data_dir: Path) -> None:
    write_json(
        data_dir / "corpus.json",
        [
            _note(
                "pump-now",
                title="Cooling pump active",
                tags=["plant", "pump"],
                body="Valves cycle every morning.",
            ),
            _note(
                "pump-earlier",
                title="Cooling pump 2023 plan",
                tags=["plant", "history"],
                body="Earlier pump blueprint.",
            ),
        ],
    )
    write_json(
        data_dir / "diagnostic-notes.json",
        [
            _note(
                "winch-now",
                title="Harbor winch active",
                tags=["harbor", "winch"],
                body="Winch torque stays calibrated.",
            ),
            _note(
                "winch-earlier",
                title="Harbor winch 2022 note",
                tags=["harbor", "history"],
                body="Early winch proposal.",
            ),
        ],
    )


def _make_diagnostic_fixture(tmp_path: Path) -> Path:
    data_dir = tmp_path / "diag_data"
    data_dir.mkdir()
    _write_diagnostic_notes(data_dir)
    write_json(
        data_dir / "diagnostic.json",
        [
            {
                "id": "d-1",
                "class": "current",
                "family": "fam-pump",
                "text": "cooling pump valves",
                "gold": {"pump-now": 2, "pump-earlier": 1},
            },
            {
                "id": "d-2",
                "class": "history",
                "family": "fam-winch",
                "text": "harbor winch proposal",
                "gold": {"winch-earlier": 2, "winch-now": 1},
            },
            {
                "id": "d-3",
                "class": "no-answer",
                "family": "fam-none",
                "text": "submarine ballast depth",
                "gold": {},
            },
        ],
    )
    write_json(
        data_dir / "tuning.json",
        [
            {
                "id": "t-1",
                "class": "direct",
                "family": "fam-t",
                "text": "cooling pump valves",
                "gold": {"pump-now": 2},
            }
        ],
    )
    return data_dir


def test_load_corpus_multiple_files_and_cross_file_supersession(tmp_path: Path) -> None:
    first = write_json(
        tmp_path / "corpus.json", [_note("a-old", superseded_by="b-new"), _note("a-keep")]
    )
    second = write_json(
        tmp_path / "diagnostic-notes.json", [_note("b-new"), _note("b-old", superseded_by="a-keep")]
    )
    loaded = data.load_corpus(first, second)
    assert [n.key for n in loaded] == ["a-old", "a-keep", "b-new", "b-old"]


@pytest.mark.parametrize(
    ("first_entry", "second_entries", "expected_pattern"),
    [
        (
            _note("dup-key"),
            [_note("ok-key"), _note("dup-key", title="Other")],
            r"diagnostic-notes\.json\[1\]",
        ),
        (
            _note("k-1", title="Shared Title"),
            [_note("k-2", title="Shared Title")],
            r"diagnostic-notes\.json\[0\]",
        ),
    ],
)
def test_load_corpus_rejects_cross_file_duplicates(
    tmp_path: Path,
    first_entry: dict[str, object],
    second_entries: list[dict[str, object]],
    expected_pattern: str,
) -> None:
    first = write_json(tmp_path / "corpus.json", [first_entry])
    second = write_json(tmp_path / "diagnostic-notes.json", second_entries)
    with pytest.raises(data.DataError, match=expected_pattern):
        data.load_corpus(first, second)


def test_load_corpus_bad_entry_and_file_error_attribution(tmp_path: Path) -> None:
    first = write_json(tmp_path / "corpus.json", [_note("k-1")])
    bad_entry = write_json(
        tmp_path / "diagnostic-notes.json", [_note("k-2"), {"key": "missing-fields"}]
    )
    with pytest.raises(data.DataError, match=r"diagnostic-notes\.json\[1\]"):
        data.load_corpus(first, bad_entry)

    oversized = tmp_path / "extra-big.json"
    oversized.write_bytes(b"[" + b" " * data.MAX_FILE_BYTES + b"]")
    with pytest.raises(data.DataError, match=r"extra-big\.json") as exc_info:
        data.load_corpus(first, oversized)
    assert exc_info.value.index is None

    malformed = tmp_path / "extra-bad.json"
    malformed.write_text("{not-json", encoding="utf-8")
    with pytest.raises(data.DataError, match=r"extra-bad\.json") as exc_info:
        data.load_corpus(first, malformed)
    assert exc_info.value.index is None


@pytest.mark.parametrize(
    ("first_notes", "second_notes", "expected_pattern"),
    [
        (
            [_note("k-1"), _note("k-2", superseded_by="nope")],
            [_note("k-3")],
            r"corpus\.json\[1\]",
        ),
        (
            [_note("k-1")],
            [_note("k-2"), _note("k-3", superseded_by="nope")],
            r"diagnostic-notes\.json\[1\]",
        ),
    ],
)
def test_load_corpus_unknown_supersession_attributes_origin_file_and_index(
    tmp_path: Path,
    first_notes: list[dict[str, object]],
    second_notes: list[dict[str, object]],
    expected_pattern: str,
) -> None:
    first = write_json(tmp_path / "corpus.json", first_notes)
    second = write_json(tmp_path / "diagnostic-notes.json", second_notes)
    with pytest.raises(data.DataError, match=expected_pattern):
        data.load_corpus(first, second)


def test_load_corpus_enforces_total_note_limit_across_files(tmp_path: Path) -> None:
    half = data.MAX_NOTES // 2
    first = write_json(tmp_path / "corpus.json", [_note(f"a-{i}") for i in range(half)])
    second = write_json(
        tmp_path / "diagnostic-notes.json",
        [_note(f"b-{i}") for i in range(data.MAX_NOTES - half + 1)],
    )
    with pytest.raises(data.DataError, match=r"diagnostic-notes\.json"):
        data.load_corpus(first, second)


@pytest.mark.parametrize("bad_class", ["direct", "ambiguous", "bogus"])
def test_diagnostic_rejects_unsupported_class_by_index(bad_class: str) -> None:
    ok = queries.Query("q1", "paraphrase", "f1", "valve pressure", {"c-now": 2})
    bad = queries.Query("q2", bad_class, "f2", "valve pressure", {"c-now": 2})
    with pytest.raises(data.DataError, match=r"diagnostic\.json\[1\]") as exc_info:
        diagnostic.validate_diagnostic_queries([ok, bad], "diagnostic.json")
    assert exc_info.value.index == 1


@pytest.mark.parametrize(
    ("text", "gold", "expected_overlap"),
    [
        # Only grade-2 counts toward overlap (grade-1 note matches 3 stems, grade-2 matches 0).
        ("2023 blueprint layout", {"c-now": 2, "c-earlier": 1}, "0-1"),
        # distinct_stems drops proper prefix "run" when "running" is present.
        ("run running", {"n-now": 2}, "0-1"),
        # max over grade-2 notes (each matches 1 stem), not sum.
        ("valves winch", {"c-now": 2, "n-now": 2}, "0-1"),
        # FTS prefix match: "torq"* matches "torque" while exact "torq" does not.
        ("torq winch", {"n-now": 2}, "2+"),
        # Tags-only stem ("plant" appears only in c-now.tags).
        ("plant pump", {"c-now": 2}, "2+"),
    ],
)
def test_diagnostic_build_rows_overlap_edges(
    text: str, gold: dict[str, int], expected_overlap: str
) -> None:
    rows = diagnostic.build_rows(
        [_qres("q-edge", "paraphrase", text, gold, ())],
        _sample_diag_corpus(),
        frozenset({"n-now", "n-earlier"}),
    )
    assert len(rows) == 1
    assert rows[0]["overlap"] == expected_overlap


def test_diagnostic_build_rows_exact_counts_overlap_and_order() -> None:
    rows = diagnostic.build_rows(
        _sample_diag_results(), _sample_diag_corpus(), frozenset({"n-now", "n-earlier"})
    )
    assert rows == [
        _expected_row("paraphrase", "corpus", "0-1", 1, absent=1),
        _expected_row("paraphrase", "corpus", "2+", 1, r1=1),
        _expected_row("current", "corpus", "0-1", 1, r1=1, g1t=1),
        _expected_row("current", "new", "2+", 1, r2_5=1, g1r=1, g1t=1),
        _expected_row("history", "new", "0-1", 1, absent=1, g1r=1, g1t=1),
        _expected_row("no-answer", "-", "-", 2, returned_any=1),
    ]


def test_cli_diagnostic_json_determinism_and_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _make_diagnostic_fixture(tmp_path)
    assert bench_main.main(["--split", "diagnostic", "--data", str(data_dir), "--json"]) == 0
    out1 = capsys.readouterr().out
    assert bench_main.main(["--split", "diagnostic", "--data", str(data_dir), "--json"]) == 0
    assert capsys.readouterr().out == out1

    payload = json.loads(out1)
    assert payload["split"] == "diagnostic"
    assert payload["notes"] == 4
    assert set(payload["sha256"]) == {"corpus.json", "diagnostic-notes.json", "diagnostic.json"}
    assert [(r["class"], r["pairs"]) for r in payload["diagnostic"]] == [
        ("current", "corpus"),
        ("history", "new"),
        ("no-answer", "-"),
    ]

    assert bench_main.main(["--split", "diagnostic", "--data", str(data_dir)]) == 0
    text_out = capsys.readouterr().out
    assert "diagnostic\n" in text_out
    assert "pairs" in text_out
    for row in payload["diagnostic"]:
        expected_line = (
            f"{str(row['class']):<12} {str(row['pairs']):<6} {str(row['overlap']):<4} "
            f"{int(row['queries']):>4} {int(row['rank1']):>4} {int(row['rank2_5']):>4} "
            f"{int(row['absent']):>4} {int(row['grade1_returned']):>4} "
            f"{int(row['grade1_total']):>4} {int(row['returned_any']):>4}"
        )
        assert expected_line in text_out


def test_cli_diagnostic_rejects_bad_class_before_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _make_diagnostic_fixture(tmp_path)
    write_json(
        data_dir / "diagnostic.json",
        [
            {
                "id": "d-bad",
                "class": "direct",
                "family": "fam-bad",
                "text": "cooling pump",
                "gold": {"pump-now": 2},
            }
        ],
    )

    def _boom(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("scratch directory should not be created")

    monkeypatch.setattr(scratch, "create_scratch_dir", _boom)
    assert bench_main.main(["--split", "diagnostic", "--data", str(data_dir), "--json"]) == 2
    assert "diagnostic.json[0]" in capsys.readouterr().err


def test_cli_tuning_has_no_diagnostic_key_and_usage_names_diagnostic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _make_diagnostic_fixture(tmp_path)
    assert bench_main.main(["--split", "tuning", "--data", str(data_dir), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "diagnostic" not in payload
    assert payload["notes"] == 2
    assert set(payload["sha256"]) == {"corpus.json", "tuning.json"}

    assert bench_main.main(["--split", "unknown"]) == 2
    assert "tuning|holdout|diagnostic" in capsys.readouterr().err


def _pair_subjects(notes_list: list[data.CorpusNote]) -> set[str]:
    keys = {note.key for note in notes_list}
    now_subjects = {key.removesuffix("-now") for key in keys if key.endswith("-now")}
    earlier_subjects = {key.removesuffix("-earlier") for key in keys if key.endswith("-earlier")}
    assert now_subjects == earlier_subjects
    assert len(now_subjects) == 8
    assert keys == {f"{s}-now" for s in now_subjects} | {f"{s}-earlier" for s in now_subjects}
    return now_subjects


def _find_collisions(values: Sequence[str], prior: set[str]) -> list[int]:
    seen: set[str] = set()
    collisions: list[int] = []
    for idx, val in enumerate(values):
        if val in prior or val in seen:
            collisions.append(idx)
        seen.add(val)
    return collisions


def _match_new_pair_subject(
    gold: dict[str, int], subjects: set[str], grade2_suffix: str, grade1_suffix: str
) -> str | None:
    return next(
        (s for s in subjects if gold == {f"{s}{grade2_suffix}": 2, f"{s}{grade1_suffix}": 1}),
        None,
    )


def _check_class_pairs(
    diag_queries: Sequence[queries.Query],
    cls: str,
    suffixes: tuple[str, str],
    new_keys_and_subjects: tuple[frozenset[str], set[str]],
) -> None:
    grade2_suffix, grade1_suffix = suffixes
    new_keys, subjects = new_keys_and_subjects
    seen_grade2: set[str] = set()
    dup_grade2: list[int] = []
    new_pair_seen: set[str] = set()
    corpus_count = 0
    for idx, q in enumerate(diag_queries):
        if q.query_class != cls:
            continue
        grade2 = [key for key, grade in q.gold.items() if grade == 2]
        if any(key in seen_grade2 for key in grade2):
            dup_grade2.append(idx)
        seen_grade2.update(grade2)
        if not all(key in new_keys for key in q.gold):
            corpus_count += 1
            continue
        matched = _match_new_pair_subject(q.gold, subjects, grade2_suffix, grade1_suffix)
        assert matched is not None, f"diagnostic.json[{idx}] invalid new-pair grades"
        assert matched not in new_pair_seen, f"diagnostic.json[{idx}] duplicate new pair"
        new_pair_seen.add(matched)
    assert not dup_grade2, f"diagnostic.json duplicate grade-2 in {cls} at indexes {dup_grade2}"
    assert new_pair_seen == subjects, f"diagnostic.json {cls} missing new pairs"
    assert corpus_count == 12, f"diagnostic.json {cls} corpus pair count {corpus_count} != 12"


def test_committed_diagnostic_notes_pairs_and_rules() -> None:
    corpus_path = BENCH_DIR / "corpus.json"
    extra_path = BENCH_DIR / "diagnostic-notes.json"
    combined = data.load_corpus(corpus_path, extra_path)
    extra = data.load_corpus(extra_path)
    assert len(combined) == len(data.load_corpus(corpus_path)) + len(extra)
    assert len(extra) == 16
    _pair_subjects(extra)
    for idx, note in enumerate(extra):
        assert note.superseded_by is None, f"diagnostic-notes.json[{idx}] has superseded_by"
        assert note.expiry is None, f"diagnostic-notes.json[{idx}] has expiry"
        assert note.archived is False, f"diagnostic-notes.json[{idx}] has archived"


def test_committed_diagnostic_queries_contract() -> None:
    diag_path = BENCH_DIR / "diagnostic.json"
    assert diag_path.is_file(), "diagnostic.json not yet written"

    combined = data.load_corpus(BENCH_DIR / "corpus.json", BENCH_DIR / "diagnostic-notes.json")
    extra = data.load_corpus(BENCH_DIR / "diagnostic-notes.json")
    new_keys = frozenset(note.key for note in extra)
    subjects = _pair_subjects(extra)
    valid_keys = frozenset(note.key for note in combined)

    raw_diag = data.load_json_checked(diag_path)
    assert isinstance(raw_diag, list)
    bad_expired = [
        i for i, e in enumerate(raw_diag) if isinstance(e, dict) and "include_expired" in e
    ]
    assert not bad_expired, f"diagnostic.json has include_expired at indexes {bad_expired}"

    diag_queries = queries.load_queries(diag_path, valid_keys=valid_keys)
    diagnostic.validate_diagnostic_queries(diag_queries, "diagnostic.json")
    counts = Counter(q.query_class for q in diag_queries)
    for cls in diagnostic.DIAGNOSTIC_CLASSES:
        assert counts[cls] == 20, f"diagnostic.json class {cls} has {counts[cls]} != 20"

    _check_class_pairs(diag_queries, "current", ("-now", "-earlier"), (new_keys, subjects))
    _check_class_pairs(diag_queries, "history", ("-earlier", "-now"), (new_keys, subjects))


def _load_prior_queries() -> list[queries.Query]:
    corpus_keys = frozenset(note.key for note in data.load_corpus(BENCH_DIR / "corpus.json"))
    tuning = queries.load_queries(BENCH_DIR / "tuning.json", valid_keys=corpus_keys)
    holdout = queries.load_queries(BENCH_DIR / "holdout.json", valid_keys=corpus_keys)
    return [*tuning, *holdout]


def test_committed_diagnostic_disjoint_families_and_texts() -> None:
    diag_path = BENCH_DIR / "diagnostic.json"
    assert diag_path.is_file(), "diagnostic.json not yet written"

    groups = data.load_corpus_groups(BENCH_DIR / "corpus.json", BENCH_DIR / "diagnostic-notes.json")
    all_keys = frozenset(note.key for group in groups for note in group)
    prior = _load_prior_queries()
    diag = queries.load_queries(diag_path, valid_keys=all_keys)

    fam_hits = _find_collisions([q.family for q in diag], {q.family for q in prior})
    assert not fam_hits, f"diagnostic.json family collisions at indexes {fam_hits}"

    norm = queries.normalize_query_text
    text_hits = _find_collisions([norm(q.text) for q in diag], {norm(q.text) for q in prior})
    assert not text_hits, f"diagnostic.json text collisions at indexes {text_hits}"
