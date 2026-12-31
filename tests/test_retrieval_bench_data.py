"""Validation tests for retrieval benchmark corpus, query, and gold loaders."""

from pathlib import Path

import pytest
from retrieval_bench import __main__ as bench_main
from retrieval_bench import data, queries
from retrieval_bench_fixtures import assert_no_markers, make_private_clone, write_json


def _base_corpus_note() -> dict[str, object]:
    return {
        "key": "n-1",
        "title": "Title One",
        "tags": ["proj"],
        "body": "Body text.",
        "updated": "2026-01-01T00:00:00Z",
    }


def _base_query() -> dict[str, object]:
    return {
        "id": "q-1",
        "class": "direct",
        "family": "f-1",
        "text": "body text",
        "gold": {"n-1": 2},
    }


@pytest.mark.parametrize(
    "bad_query",
    [
        {**_base_query(), "class": "unknown-class"},
        {**_base_query(), "gold": {"missing-key": 2}},
        {
            **_base_query(),
            "gold": {"n-1": 2, "n-2": 1, "n-3": 1, "n-4": 1, "n-5": 1, "n-6": 1},
        },
        {**_base_query(), "gold": {"n-1": True}},
        {**_base_query(), "gold": {"n-1": 2, "n-2": True}},
        {**_base_query(), "class": "ambiguous", "gold": {"n-1": 2}},
        {**_base_query(), "class": "no-answer", "gold": {"n-1": 2}},
        {**_base_query(), "gold": {"n-1": 1}},
    ],
)
def test_data_rejects_bad_query_entry(tmp_path: Path, bad_query: dict[str, object]) -> None:
    qpath = write_json(tmp_path / "tuning.json", [bad_query])
    valid = frozenset({"n-1", "n-2", "n-3", "n-4", "n-5", "n-6"})
    with pytest.raises(data.DataError, match=r"tuning\.json\[0\]"):
        queries.load_queries(qpath, valid_keys=valid)


def test_data_rejects_duplicate_query_id(tmp_path: Path) -> None:
    q1 = _base_query()
    q2 = {**_base_query(), "text": "other text"}
    qpath = write_json(tmp_path / "tuning.json", [q1, q2])
    valid = frozenset({"n-1"})
    with pytest.raises(data.DataError, match=r"tuning\.json\[1\]"):
        queries.load_queries(qpath, valid_keys=valid)


def test_data_rejects_duplicate_corpus_title(tmp_path: Path) -> None:
    n1 = _base_corpus_note()
    n2 = {**_base_corpus_note(), "key": "n-2"}
    cpath = write_json(tmp_path / "corpus.json", [n1, n2])
    with pytest.raises(data.DataError, match=r"corpus\.json\[1\]"):
        data.load_corpus(cpath)


def test_data_rejects_expiry_inside_window(tmp_path: Path) -> None:
    n1 = {**_base_corpus_note(), "expiry": "2025-06-01T00:00:00Z"}
    cpath = write_json(tmp_path / "corpus.json", [n1])
    with pytest.raises(data.DataError, match=r"corpus\.json\[0\]"):
        data.load_corpus(cpath)


def test_data_rejects_repeated_json_key(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    path.write_text('[{"key": "a", "key": "b"}]\n', encoding="utf-8")
    with pytest.raises(data.DataError, match=r"corpus\.json"):
        data.load_corpus(path)


def test_data_rejects_empty_split(tmp_path: Path) -> None:
    qpath = write_json(tmp_path / "tuning.json", [])
    with pytest.raises(data.DataError, match=r"tuning\.json"):
        queries.load_queries(qpath, valid_keys=frozenset())


def test_data_rejects_deeply_nested_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    deep = tmp_path / "queries.json"
    deep.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")

    def _raise_recursion(*_args: object, **_kwargs: object) -> object:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(data.json, "loads", _raise_recursion)
    with pytest.raises(data.DataError, match=r"queries\.json"):
        queries.load_queries(deep, valid_keys=frozenset())

    clone, ids, markers = make_private_clone(tmp_path)
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(deep)])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.err == "error: invalid queries\n"
    assert_no_markers(captured.out + captured.err, markers, ids)


def test_data_rejects_oversized_file(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    path.write_bytes(b" " * (data.MAX_FILE_BYTES + 1))
    with pytest.raises(data.DataError, match=r"corpus\.json"):
        data.load_corpus(path)
