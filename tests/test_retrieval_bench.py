"""Tests for committed benchmark files, scoring metrics, and `notes.new_id`."""

from collections import Counter
from datetime import UTC, datetime
import hashlib
import sys

import pytest
from retrieval_bench import data, queries, score
from retrieval_bench_fixtures import BENCH_DIR, EXPECTED_FILES

from aoast import notes


def test_committed_corpus_size_and_projects() -> None:
    corpus = data.load_corpus(BENCH_DIR / "corpus.json")
    assert len(corpus) >= 150
    project_tags = {note.tags[0] for note in corpus}
    assert len(project_tags) >= 4


def test_committed_tuning_loads_and_meets_minimums() -> None:
    corpus = data.load_corpus(BENCH_DIR / "corpus.json")
    valid_keys = frozenset(note.key for note in corpus)
    tuning = queries.load_queries(BENCH_DIR / "tuning.json", valid_keys=valid_keys)
    counts = Counter(q.query_class for q in tuning)
    for cls in queries.CLASSES:
        assert counts[cls] >= 10, f"tuning.json class {cls} has {counts[cls]} < 10"


def test_committed_holdout_loads_and_meets_minimums() -> None:
    corpus = data.load_corpus(BENCH_DIR / "corpus.json")
    valid_keys = frozenset(note.key for note in corpus)
    holdout_path = BENCH_DIR / "holdout.json"
    assert holdout_path.is_file(), "holdout.json not yet written"
    holdout = queries.load_queries(holdout_path, valid_keys=valid_keys)
    counts = Counter(q.query_class for q in holdout)
    for cls in queries.CLASSES:
        assert counts[cls] >= 6, f"holdout.json class {cls} has {counts[cls]} < 6"


def test_manifest_lists_all_three_files_with_matching_hashes() -> None:
    manifest = data.load_json_checked(BENCH_DIR / "manifest.json")
    assert isinstance(manifest, dict)
    assert set(manifest.keys()) == set(EXPECTED_FILES)
    for name in EXPECTED_FILES:
        path = BENCH_DIR / name
        assert path.is_file(), f"missing {name}"
        assert data.sha256_file(path) == manifest[name], f"hash mismatch for {name}"


def test_cross_split_family_and_text_uniqueness() -> None:
    corpus = data.load_corpus(BENCH_DIR / "corpus.json")
    valid_keys = frozenset(note.key for note in corpus)
    tuning = queries.load_queries(BENCH_DIR / "tuning.json", valid_keys=valid_keys)
    holdout = queries.load_queries(BENCH_DIR / "holdout.json", valid_keys=valid_keys)

    tuning_families = {q.family for q in tuning}
    family_collisions = [idx for idx, q in enumerate(holdout) if q.family in tuning_families]
    assert not family_collisions, f"holdout family collisions at indexes {family_collisions}"

    tuning_texts = {queries.normalize_query_text(q.text) for q in tuning}
    seen_holdout_texts: set[str] = set()
    text_collisions: list[int] = []
    for idx, q in enumerate(holdout):
        norm = queries.normalize_query_text(q.text)
        if norm in tuning_texts or norm in seen_holdout_texts:
            text_collisions.append(idx)
        seen_holdout_texts.add(norm)
    assert not text_collisions, f"holdout text collisions at indexes {text_collisions}"


def test_score_metrics_known_values_and_grade1_first() -> None:
    q1 = queries.Query("q1", "direct", "f1", "a", {"k1": 2, "k2": 1})
    q2 = queries.Query("q2", "direct", "f2", "b", {"k3": 2})
    q3 = queries.Query("q3", "no-answer", "f3", "c", {})
    results = [
        score.QueryResult(q1, ("k2", "k1", "x"), partial=True),
        score.QueryResult(q2, (), partial=False),
        score.QueryResult(q3, ("z",), partial=False),
    ]
    block = score.score_block(results)
    assert block["queries"] == 3
    assert block["top1"] == 0.0
    assert block["hit5"] == 0.5
    assert block["recall5"] == 0.5
    assert block["strict_p5"] == 0.333
    assert block["graded_p5"] == 0.5
    assert block["zero_result"] == 0.5
    assert block["false_match"] == 1.0
    assert block["partial"] == 0.333


def test_score_null_denominators() -> None:
    empty = score.score_block([])
    assert empty["queries"] == 0
    for key in (
        "top1",
        "hit5",
        "recall5",
        "strict_p5",
        "graded_p5",
        "zero_result",
        "false_match",
        "partial",
    ):
        assert empty[key] is None

    only_no_answer = score.score_block(
        [score.QueryResult(queries.Query("q1", "no-answer", "f1", "x", {}), (), False)]
    )
    assert only_no_answer["top1"] is None
    assert only_no_answer["false_match"] == 0.0
    assert only_no_answer["partial"] == 0.0


def test_score_unequal_lengths_empty_partial_and_absent_class() -> None:
    q1 = queries.Query("q1", "direct", "f1", "a", {"k1": 2})
    q2 = queries.Query("q2", "direct", "f2", "b", {"k2": 2})
    q3 = queries.Query("q3", "direct", "f3", "c", {"k3": 2})
    results = [
        score.QueryResult(q1, ("k1",), partial=False),
        score.QueryResult(q2, ("x", "y", "k2"), partial=False),
        score.QueryResult(q3, (), partial=True),
    ]
    overall, classes = score.score_all(results)
    assert list(classes.keys()) == ["direct"]
    assert overall["partial"] == 0.0
    assert overall["strict_p5"] == 0.5
    assert overall["false_match"] is None


def test_nearest_rank_percentiles() -> None:
    samples = [float(x) for x in range(1, 21)]
    out = score.nearest_rank_percentiles(samples)
    assert out == {"p50": 10.0, "p95": 19.0, "n": 20}


def test_new_id_deterministic_rand_and_default_randomness() -> None:
    ts = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    entropy = hashlib.sha256(b"alpha").digest()[:10]
    first = notes.new_id(ts, rand=entropy)
    second = notes.new_id(ts, rand=entropy)
    assert first == second
    assert notes.is_canonical_id(first)
    random_a = notes.new_id(ts)
    random_b = notes.new_id(ts)
    assert random_a != random_b
    with pytest.raises(ValueError, match="exactly 10 bytes"):
        notes.new_id(ts, rand=b"\x00" * 9)
    with pytest.raises(ValueError, match="exactly 10 bytes"):
        notes.new_id(ts, rand=b"\x00" * 11)
    assert sys.version_info >= (3, 12)
