"""Pure scoring functions for retrieval benchmark results and latency."""

from collections.abc import Sequence
from dataclasses import dataclass
import math

from retrieval_bench.queries import CLASSES, Query


@dataclass(frozen=True)
class QueryResult:
    """One query paired with the returned note keys/ids and partial-fallback flag."""

    query: Query
    returned: tuple[str, ...]
    partial: bool


def _ratio(numerator: float, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 3)


def _answerable_counts(results: Sequence[QueryResult]) -> dict[str, float]:
    top1 = 0
    hit5 = 0
    recall_sum = 0.0
    grade2_hits = 0
    grade_sum = 0
    total_returned = 0
    zero_result = 0
    for item in results:
        returned = item.returned
        gold = item.query.gold
        if not returned:
            zero_result += 1
            continue
        total_returned += len(returned)
        first_grade = gold.get(returned[0], 0)
        if first_grade == 2:
            top1 += 1
        grades = [gold.get(key, 0) for key in returned]
        if 2 in grades:
            hit5 += 1
        grade2_hits += sum(1 for g in grades if g == 2)
        grade_sum += sum(grades)
        recall_sum += sum(1 for g in grades if g > 0) / len(gold)
    return {
        "top1": top1,
        "hit5": hit5,
        "recall_sum": recall_sum,
        "grade2_hits": grade2_hits,
        "grade_sum": grade_sum,
        "total_returned": total_returned,
        "zero_result": zero_result,
    }


def score_block(results: Sequence[QueryResult]) -> dict[str, int | float | None]:
    """Compute all retrieval metrics for a sequence of `QueryResult` entries."""
    answerable = [item for item in results if item.query.query_class != "no-answer"]
    no_answer = [item for item in results if item.query.query_class == "no-answer"]
    counts = _answerable_counts(answerable)
    n_ans = len(answerable)
    n_ret = int(counts["total_returned"])
    false_hits = sum(1 for item in no_answer if item.returned)
    partial_hits = sum(1 for item in results if item.partial and item.returned)
    return {
        "queries": len(results),
        "top1": _ratio(counts["top1"], n_ans),
        "hit5": _ratio(counts["hit5"], n_ans),
        "recall5": _ratio(counts["recall_sum"], n_ans),
        "strict_p5": _ratio(counts["grade2_hits"], n_ret),
        "graded_p5": _ratio(counts["grade_sum"], 2 * n_ret),
        "zero_result": _ratio(counts["zero_result"], n_ans),
        "false_match": _ratio(false_hits, len(no_answer)),
        "partial": _ratio(partial_hits, len(results)),
    }


def score_all(
    results: Sequence[QueryResult],
) -> tuple[dict[str, int | float | None], dict[str, dict[str, int | float | None]]]:
    """Return `(overall, per_class)` metrics for every class present in `results`."""
    overall = score_block(results)
    by_class: dict[str, list[QueryResult]] = {}
    for item in results:
        by_class.setdefault(item.query.query_class, []).append(item)
    classes = {cls: score_block(by_class[cls]) for cls in CLASSES if cls in by_class}
    return overall, classes


def nearest_rank_percentiles(samples_ms: Sequence[float]) -> dict[str, int | float]:
    """Compute nearest-rank `p50` and `p95` in milliseconds rounded to 1 decimal."""
    ordered = sorted(samples_ms)
    n = len(ordered)
    if n == 0:
        raise ValueError("latency samples must not be empty")
    p50_idx = max(0, math.ceil(0.50 * n) - 1)
    p95_idx = max(0, math.ceil(0.95 * n) - 1)
    return {
        "p50": round(ordered[p50_idx], 1),
        "p95": round(ordered[p95_idx], 1),
        "n": n,
    }
