"""Diagnostic retrieval split validation, stem-overlap bucketing, and reporting."""

from collections.abc import Sequence
from contextlib import closing
import sqlite3

from retrieval_bench import data, queries, score

from aoast import queryterms, sync

DIAGNOSTIC_CLASSES: tuple[str, ...] = ("paraphrase", "current", "history", "no-answer")
PAIR_ORDER: tuple[str, ...] = ("corpus", "new")
OVERLAP_ORDER: tuple[str, ...] = ("0-1", "2+")

_DIAGNOSTIC_CLASS_SET = frozenset(DIAGNOSTIC_CLASSES)
_CLASS_RANK = {name: idx for idx, name in enumerate(DIAGNOSTIC_CLASSES)}
_PAIR_RANK = {name: idx for idx, name in enumerate(PAIR_ORDER)}
_OVERLAP_RANK = {name: idx for idx, name in enumerate(OVERLAP_ORDER)}
_FTS_SCHEMA = (
    "CREATE VIRTUAL TABLE fts USING fts5("
    "title, tags, body, tokenize='porter unicode61', prefix='1 2 3')"
)


def validate_diagnostic_queries(
    query_list: Sequence[queries.Query], filename: str = "diagnostic.json"
) -> None:
    """Reject any query whose class is not in `DIAGNOSTIC_CLASSES`, attributed by index."""
    for idx, query in enumerate(query_list):
        if query.query_class not in _DIAGNOSTIC_CLASS_SET:
            raise data.DataError(
                filename, f"unsupported diagnostic query class {query.query_class!r}", idx
            )


def _build_fts_index(
    corpus: Sequence[data.CorpusNote],
) -> tuple[sqlite3.Connection, dict[str, int]]:
    conn = sqlite3.connect(":memory:")
    conn.execute(_FTS_SCHEMA)
    key_to_rowid: dict[str, int] = {}
    for rowid, note in enumerate(corpus, start=1):
        conn.execute(
            "INSERT INTO fts (rowid, title, tags, body) VALUES (?, ?, ?, ?)",
            (rowid, sync.clean_reason(note.title), " ".join(note.tags), note.body),
        )
        key_to_rowid[note.key] = rowid
    return conn, key_to_rowid


def _stem_overlap(
    conn: sqlite3.Connection,
    key_to_rowid: dict[str, int],
    text: str,
    grade2_keys: Sequence[str],
) -> str:
    stems = queryterms.distinct_stems(queryterms.content_words(queryterms.parse_query(text)))
    counts = {key: 0 for key in grade2_keys}
    for stem in stems:
        matched = {
            row[0]
            for row in conn.execute("SELECT rowid FROM fts WHERE fts MATCH ?", (f'"{stem}"*',))
        }
        for key in grade2_keys:
            rowid = key_to_rowid.get(key)
            if rowid is not None and rowid in matched:
                counts[key] += 1
    best = max(counts.values(), default=0)
    return "2+" if best >= 2 else "0-1"


def _bucket_key(
    conn: sqlite3.Connection,
    key_to_rowid: dict[str, int],
    query: queries.Query,
    new_keys: frozenset[str],
) -> tuple[str, str, str]:
    if query.query_class == "no-answer":
        return ("no-answer", "-", "-")
    pairs = "new" if query.gold and all(key in new_keys for key in query.gold) else "corpus"
    grade2_keys = [key for key, grade in query.gold.items() if grade == 2]
    overlap = _stem_overlap(conn, key_to_rowid, query.text, grade2_keys)
    return (query.query_class, pairs, overlap)


def _new_row(cls: str, pairs: str, overlap: str) -> dict[str, str | int]:
    return {
        "class": cls,
        "pairs": pairs,
        "overlap": overlap,
        "queries": 0,
        "rank1": 0,
        "rank2_5": 0,
        "absent": 0,
        "grade1_returned": 0,
        "grade1_total": 0,
        "returned_any": 0,
    }


def _rank_bucket(item: score.QueryResult) -> str:
    gold = item.query.gold
    first_pos = next((idx for idx, key in enumerate(item.returned) if gold.get(key) == 2), None)
    if first_pos == 0:
        return "rank1"
    return "rank2_5" if first_pos is not None else "absent"


def _accumulate_answerable(row: dict[str, str | int], item: score.QueryResult) -> None:
    bucket = _rank_bucket(item)
    row[bucket] = int(row[bucket]) + 1
    grade1_keys = {key for key, grade in item.query.gold.items() if grade == 1}
    row["grade1_total"] = int(row["grade1_total"]) + len(grade1_keys)
    row["grade1_returned"] = int(row["grade1_returned"]) + sum(
        1 for key in item.returned if key in grade1_keys
    )


def _accumulate_row(row: dict[str, str | int], item: score.QueryResult) -> None:
    row["queries"] = int(row["queries"]) + 1
    if item.query.query_class == "no-answer":
        row["returned_any"] = int(row["returned_any"]) + int(bool(item.returned))
        return
    _accumulate_answerable(row, item)


def _row_sort_key(bucket: tuple[str, str, str]) -> tuple[int, int, int]:
    cls, pairs, overlap = bucket
    return (
        _CLASS_RANK[cls],
        _PAIR_RANK.get(pairs, len(PAIR_ORDER)),
        _OVERLAP_RANK.get(overlap, len(OVERLAP_ORDER)),
    )


def build_rows(
    results: Sequence[score.QueryResult],
    corpus: Sequence[data.CorpusNote],
    new_keys: frozenset[str],
) -> list[dict[str, str | int]]:
    """Aggregate diagnostic results into ordered non-empty `(class, pairs, overlap)` rows."""
    buckets: dict[tuple[str, str, str], dict[str, str | int]] = {}
    conn, key_to_rowid = _build_fts_index(corpus)
    with closing(conn):
        for item in results:
            bucket = _bucket_key(conn, key_to_rowid, item.query, new_keys)
            row = buckets.get(bucket)
            if row is None:
                row = _new_row(*bucket)
                buckets[bucket] = row
            _accumulate_row(row, item)
    return [buckets[key] for key in sorted(buckets, key=_row_sort_key)]


def format_diagnostic_table(rows: Sequence[dict[str, str | int]]) -> str:
    """Format diagnostic rows as a plain-text table."""
    header = (
        f"{'class':<12} {'pairs':<6} {'ovlp':<4} {'n':>4} {'r1':>4} "
        f"{'r2_5':>4} {'abs':>4} {'g1r':>4} {'g1t':>4} {'any':>4}"
    )
    lines = ["diagnostic", header, "-" * len(header)]
    for row in rows:
        lines.append(
            f"{str(row['class']):<12} {str(row['pairs']):<6} {str(row['overlap']):<4} "
            f"{int(row['queries']):>4} {int(row['rank1']):>4} {int(row['rank2_5']):>4} "
            f"{int(row['absent']):>4} {int(row['grade1_returned']):>4} "
            f"{int(row['grade1_total']):>4} {int(row['returned_any']):>4}"
        )
    return "\n".join(lines)
