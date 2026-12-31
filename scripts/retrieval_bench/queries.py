"""Load and validate retrieval benchmark query files."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from retrieval_bench import data, gold

from aoast import queryterms
from aoast.errors import AoastError

MAX_QUERIES = 2000

CLASSES: tuple[str, ...] = (
    "direct",
    "paraphrase",
    "typo",
    "synonym",
    "noisy",
    "place-label",
    "current",
    "history",
    "ambiguous",
    "cross-project",
    "no-answer",
)
_CLASS_SET = frozenset(CLASSES)
_QUERY_REQUIRED = frozenset({"id", "class", "family", "text", "gold"})
_QUERY_ALLOWED = _QUERY_REQUIRED | frozenset({"include_expired"})


@dataclass(frozen=True)
class Query:
    """Validated query from a split file or private query file."""

    id: str
    query_class: str
    family: str
    text: str
    gold: dict[str, int]
    include_expired: bool = False


def normalize_query_text(text: str) -> str:
    """Normalize query text for cross-split duplicate checking."""
    return " ".join(text.casefold().split())


def require_nonempty_str(obj: dict[str, object], field: str, ref: data.EntryRef) -> str:
    """Return a required non-empty string field from `obj`."""
    val = data.require_str(obj, field, ref)
    if not val:
        raise ref.fail(f"{field!r} must not be empty")
    return val


def check_query_text(text: str, field: str, ref: data.EntryRef) -> str:
    """Reject NUL characters and strings rejected by `queryterms.parse_query`."""
    if "\x00" in text:
        raise ref.fail(f"{field!r} must not contain NUL character")
    try:
        queryterms.parse_query(text)
    except AoastError as exc:
        raise ref.fail(f"invalid {field}: {exc}") from exc
    return text


def _load_query_text(obj: dict[str, object], ref: data.EntryRef) -> str:
    return check_query_text(data.require_str(obj, "text", ref), "text", ref)


def _load_query_class(obj: dict[str, object], ref: data.EntryRef) -> str:
    query_class = data.require_str(obj, "class", ref)
    if query_class not in _CLASS_SET:
        raise ref.fail(f"unknown query class {query_class!r}")
    return query_class


def _parse_query_entry(raw: object, ref: data.EntryRef, rules: gold.GoldRules) -> Query:
    obj = data.require_entry_keys(raw, _QUERY_ALLOWED, _QUERY_REQUIRED, ref)
    query_class = _load_query_class(obj, ref)
    return Query(
        id=require_nonempty_str(obj, "id", ref),
        query_class=query_class,
        family=require_nonempty_str(obj, "family", ref),
        text=_load_query_text(obj, ref),
        gold=gold.parse_gold(obj["gold"], query_class, ref, rules),
        include_expired=data.parse_optional_bool(obj, "include_expired", ref),
    )


def load_queries(
    path: Path,
    valid_keys: frozenset[str] | None = None,
    *,
    resolve_key: Callable[[str], str] | None = None,
    copied_keys: frozenset[str] | None = None,
) -> list[Query]:
    """Load and validate a query split file or private query file."""
    rules = gold.GoldRules(
        valid_keys=valid_keys,
        resolve_key=resolve_key,
        copied_keys=copied_keys,
    )
    raw = data.load_json_list(path, MAX_QUERIES, "query", allow_empty=False)
    queries: list[Query] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        ref = data.EntryRef(path.name, idx)
        query = _parse_query_entry(entry, ref, rules)
        data.register_unique(seen_ids, query.id, "query id", ref)
        queries.append(query)
    return queries
