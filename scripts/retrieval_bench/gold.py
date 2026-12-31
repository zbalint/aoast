"""Gold-label validation and id resolution for retrieval benchmark queries."""

from collections.abc import Callable
from dataclasses import dataclass

from retrieval_bench import data

from aoast.errors import AoastError

MAX_GOLD = 5


@dataclass(frozen=True)
class GoldRules:
    """Context shared when validating gold keys across a query file."""

    valid_keys: frozenset[str] | None = None
    resolve_key: Callable[[str], str] | None = None
    copied_keys: frozenset[str] | None = None


def _resolve_with_callback(
    key: str,
    resolve_key: Callable[[str], str],
    copied_keys: frozenset[str] | None,
    ref: data.EntryRef,
) -> str:
    try:
        resolved = resolve_key(key)
    except AoastError as exc:
        raise ref.fail(f"invalid gold key: {exc}") from exc
    if copied_keys is not None and resolved not in copied_keys:
        raise ref.fail("gold key resolves to a note that was not copied")
    return resolved


def _resolve_gold_key(key: str, ref: data.EntryRef, rules: GoldRules) -> str:
    if rules.resolve_key is not None:
        return _resolve_with_callback(key, rules.resolve_key, rules.copied_keys, ref)
    if rules.valid_keys is not None and key not in rules.valid_keys:
        raise ref.fail(f"unknown gold key {key!r}")
    return key


def _check_gold_for_class(gold: dict[str, int], query_class: str, ref: data.EntryRef) -> None:
    if query_class == "no-answer":
        if gold:
            raise ref.fail("'no-answer' query must have empty gold")
        return
    min_grade2 = 2 if query_class == "ambiguous" else 1
    grade2_count = sum(1 for grade in gold.values() if grade == 2)
    if grade2_count < min_grade2:
        raise ref.fail(f"{query_class!r} query must have at least {min_grade2} grade-2 note(s)")


def _parse_gold_entry(
    key: object, grade: object, ref: data.EntryRef, rules: GoldRules
) -> tuple[str, int]:
    if not isinstance(key, str):
        raise ref.fail("gold key must be a string")
    if type(grade) is not int or grade not in (1, 2):
        raise ref.fail(f"invalid grade {grade!r} (expected integer 1 or 2)")
    return _resolve_gold_key(key, ref, rules), grade


def parse_gold(
    raw_gold: object, query_class: str, ref: data.EntryRef, rules: GoldRules
) -> dict[str, int]:
    """Validate and resolve a query's `gold` mapping."""
    if not isinstance(raw_gold, dict):
        raise ref.fail("'gold' must be an object")
    if len(raw_gold) > MAX_GOLD:
        raise ref.fail(f"'gold' has more than {MAX_GOLD} entries")

    gold: dict[str, int] = {}
    for key, grade in raw_gold.items():
        resolved, grade_val = _parse_gold_entry(key, grade, ref, rules)
        if resolved in gold:
            raise ref.fail("two gold keys resolve to the same note")
        gold[resolved] = grade_val

    _check_gold_for_class(gold, query_class, ref)
    return gold
