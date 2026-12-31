"""Optional local outcome labels and aggregate report for logged searches."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from aoast import repo, usage
from aoast.errors import AoastError


@dataclass(frozen=True)
class LabelRequest:
    """User-supplied outcome-label prefixes and flags for one search handle."""

    eid: str
    useful: tuple[str, ...] = ()
    irrelevant: tuple[str, ...] = ()
    missed: tuple[str, ...] = ()
    no_answer: bool = False


@dataclass(frozen=True)
class _LabelSnapshot:
    useful: frozenset[str]
    irrelevant: frozenset[str]
    missed: frozenset[str]
    no_answer: bool


@dataclass(frozen=True)
class _ResolvedLabel:
    useful: tuple[str, ...]
    irrelevant: tuple[str, ...]
    missed: tuple[str, ...]
    no_answer: bool

    def snapshot(self) -> _LabelSnapshot:
        return _LabelSnapshot(
            useful=frozenset(self.useful),
            irrelevant=frozenset(self.irrelevant),
            missed=frozenset(self.missed),
            no_answer=self.no_answer,
        )


@dataclass(frozen=True)
class _SearchEntry:
    ids: tuple[str, ...]
    id_set: frozenset[str]


@dataclass
class _ScanSummary:
    total_searches: int = 0
    exact: int = 0
    partial: int = 0
    no_results: int = 0
    no_handle: int = 0
    by_eid: dict[str, _SearchEntry] = field(default_factory=dict)
    eid_counts: dict[str, int] = field(default_factory=dict)
    labels: dict[str, _LabelSnapshot] = field(default_factory=dict)


@dataclass
class _ReportTotals:
    returned: int = 0
    useful: int = 0
    irrelevant: int = 0
    unjudged: int = 0
    with_results: int = 0
    fully_judged: int = 0
    pos_1: int = 0
    pos_2_5: int = 0
    pos_6_plus: int = 0
    missed_searches: int = 0
    missed_notes: int = 0
    no_ans_results: int = 0
    no_ans_empty: int = 0


def _returned_subset_ok(snap: _LabelSnapshot, returned: frozenset[str]) -> bool:
    return snap.useful.issubset(returned) and snap.irrelevant.issubset(returned)


def _has_no_answer_conflict(snap: _LabelSnapshot) -> bool:
    return snap.no_answer and bool(snap.useful or snap.missed)


def _check_snapshot_rules(snap: _LabelSnapshot, returned: frozenset[str]) -> str | None:
    if not _returned_subset_ok(snap, returned):
        return "useful and irrelevant ids must be among the search's returned ids"
    if snap.useful & snap.irrelevant:
        return "a note cannot be both useful and irrelevant"
    if snap.missed & returned:
        return "missed ids must not be among the search's returned ids"
    if _has_no_answer_conflict(snap):
        return "--no-answer cannot be combined with --useful or --missed"
    return None


def _applicable_snapshot(event: dict[str, Any], returned: frozenset[str]) -> _LabelSnapshot | None:
    snap = _LabelSnapshot(
        useful=frozenset(event["useful"]),
        irrelevant=frozenset(event["irrelevant"]),
        missed=frozenset(event["missed"]),
        no_answer=bool(event["no_answer"]),
    )
    if _check_snapshot_rules(snap, returned) is not None:
        return None
    return snap


def _record_search(summary: _ScanSummary, event: dict[str, Any]) -> None:
    summary.total_searches += 1
    ids = tuple(event["ids"])
    if not ids:
        summary.no_results += 1
    elif event.get("partial") is True:
        summary.partial += 1
    else:
        summary.exact += 1
    eid = event.get("eid")
    if not usage.is_valid_eid(eid):
        summary.no_handle += 1
        return
    count = summary.eid_counts.get(eid, 0) + 1
    summary.eid_counts[eid] = count
    if count == 1:
        summary.by_eid[eid] = _SearchEntry(ids=ids, id_set=frozenset(ids))
    else:
        summary.by_eid.pop(eid, None)
        summary.labels.pop(eid, None)


def _apply_label(summary: _ScanSummary, event: dict[str, Any]) -> None:
    eid = event["eid"]
    entry = summary.by_eid.get(eid)
    if entry is None:
        return
    snapshot = _applicable_snapshot(event, entry.id_set)
    if snapshot is not None:
        summary.labels[eid] = snapshot


def _scan_log(root: Path) -> _ScanSummary:
    summary = _ScanSummary()
    try:
        for event in usage.iter_events(root):
            cmd = event["cmd"]
            if cmd == "search":
                _record_search(summary, event)
            elif cmd == "label":
                _apply_label(summary, event)
    except (OSError, UnicodeError) as exc:
        raise AoastError(f"cannot read usage log: {exc}") from exc
    return summary


def _resolve_unique(pool: Sequence[str], prefixes: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(repo.resolve_id(pool, prefix) for prefix in prefixes))


def _resolve_returned(entry: _SearchEntry, prefixes: Sequence[str]) -> tuple[str, ...]:
    try:
        return _resolve_unique(entry.ids, prefixes)
    except AoastError as exc:
        raise AoastError(f"among that search's returned results: {exc}") from exc


def _has_any_flag(request: LabelRequest) -> bool:
    return bool(request.useful or request.irrelevant or request.missed or request.no_answer)


def _ensure_logging_active(root: Path, now: datetime) -> None:
    try:
        active = usage.is_logging_active(root, now)
    except (OSError, UnicodeError) as exc:
        raise AoastError(f"cannot read usage state: {exc}") from exc
    if not active:
        raise AoastError("usage logging is off; run ./aoast usage on first")


def _validate_label_request(root: Path, request: LabelRequest, now: datetime) -> None:
    _ensure_logging_active(root, now)
    if not usage.is_valid_eid(request.eid):
        raise AoastError("event handle must be 16 lowercase hex digits")
    if not _has_any_flag(request):
        raise AoastError("provide at least one of --useful, --irrelevant, --missed, or --no-answer")


def _lookup_unique_search(summary: _ScanSummary, eid: str) -> _SearchEntry:
    eid_count = summary.eid_counts.get(eid, 0)
    if eid_count == 0:
        raise AoastError(f"unknown usage event: {eid}")
    if eid_count > 1:
        raise AoastError(f"ambiguous usage event: {eid}")
    return summary.by_eid[eid]


def _resolve_label(root: Path, request: LabelRequest, entry: _SearchEntry) -> _ResolvedLabel:
    useful = _resolve_returned(entry, request.useful)
    irrelevant = _resolve_returned(entry, request.irrelevant)
    missed = (
        _resolve_unique(repo.list_note_ids(root, include_archived=True), request.missed)
        if request.missed
        else ()
    )
    resolved = _ResolvedLabel(
        useful=useful, irrelevant=irrelevant, missed=missed, no_answer=request.no_answer
    )
    rule_error = _check_snapshot_rules(resolved.snapshot(), entry.id_set)
    if rule_error is not None:
        raise AoastError(rule_error)
    return resolved


def _append_label_line(root: Path, eid: str, resolved: _ResolvedLabel, now: datetime) -> None:
    line_bytes = usage.build_label_line(
        usage.LabelEvent(
            eid=eid,
            useful=resolved.useful,
            irrelevant=resolved.irrelevant,
            missed=resolved.missed,
            no_answer=resolved.no_answer,
        ),
        now,
    )
    try:
        usage.append_line(root, line_bytes)
    except OSError as exc:
        raise AoastError(f"cannot write usage label: {exc}") from exc


def _format_labelled(eid: str, snap: _LabelSnapshot, returned: frozenset[str]) -> str:
    unjudged = len(returned - snap.useful - snap.irrelevant)
    suffix = ", no answer" if snap.no_answer else ""
    return (
        f"Labelled {eid}: useful {len(snap.useful)}, irrelevant {len(snap.irrelevant)}, "
        f"unjudged {unjudged}, missed {len(snap.missed)}{suffix}.\n"
    )


def label(root: Path, request: LabelRequest, now: datetime) -> str:
    """Append one complete outcome-label snapshot for `request.eid` and return CLI output."""
    _validate_label_request(root, request, now)
    summary = _scan_log(root)
    entry = _lookup_unique_search(summary, request.eid)
    resolved = _resolve_label(root, request, entry)
    snap = resolved.snapshot()
    if summary.labels.get(request.eid) == snap:
        return "Label unchanged.\n"
    _append_label_line(root, request.eid, resolved, now)
    return _format_labelled(request.eid, snap, entry.id_set)


def _first_useful_rank(ids: tuple[str, ...], useful: frozenset[str]) -> int | None:
    for idx, nid in enumerate(ids, start=1):
        if nid in useful:
            return idx
    return None


def _record_first_useful(totals: _ReportTotals, rank: int | None) -> None:
    if rank is None:
        return
    if rank == 1:
        totals.pos_1 += 1
    elif rank <= 5:
        totals.pos_2_5 += 1
    else:
        totals.pos_6_plus += 1


def _record_no_answer(totals: _ReportTotals, *, has_results: bool) -> None:
    if has_results:
        totals.no_ans_results += 1
    else:
        totals.no_ans_empty += 1


def _record_coverage(totals: _ReportTotals, returned_count: int, unjudged: int) -> None:
    if returned_count > 0:
        totals.with_results += 1
        if unjudged == 0:
            totals.fully_judged += 1


def _accumulate_label(totals: _ReportTotals, entry: _SearchEntry, snap: _LabelSnapshot) -> None:
    returned_count = len(entry.id_set)
    unjudged = len(entry.id_set - snap.useful - snap.irrelevant)
    totals.returned += returned_count
    totals.useful += len(snap.useful)
    totals.irrelevant += len(snap.irrelevant)
    totals.unjudged += unjudged
    _record_coverage(totals, returned_count, unjudged)
    _record_first_useful(totals, _first_useful_rank(entry.ids, snap.useful))
    if snap.missed:
        totals.missed_searches += 1
        totals.missed_notes += len(snap.missed)
    if snap.no_answer:
        _record_no_answer(totals, has_results=returned_count > 0)


def _format_report(summary: _ScanSummary, totals: _ReportTotals) -> str:
    with_handle = len(summary.by_eid)
    labelled = len(summary.labels)
    ambiguous = sum(count for count in summary.eid_counts.values() if count > 1)
    return (
        f"Searches: {summary.total_searches} "
        f"(exact {summary.exact}, partial {summary.partial}, no results {summary.no_results})\n"
        f"With a handle: {with_handle}, labelled {labelled}, not labelled {with_handle - labelled}\n"
        f"Without a usable handle: no handle {summary.no_handle}, ambiguous handle {ambiguous}\n"
        f"Returned results in labelled searches: {totals.returned} "
        f"(useful {totals.useful}, irrelevant {totals.irrelevant}, unjudged {totals.unjudged})\n"
        f"Fully judged labelled searches: {totals.fully_judged} of {totals.with_results}\n"
        f"Judged precision: {totals.useful}/{totals.useful + totals.irrelevant}\n"
        f"First useful result at position: 1: {totals.pos_1}, 2-5: {totals.pos_2_5}, "
        f"6 or later: {totals.pos_6_plus}\n"
        f"Labelled searches reporting a missed note: {totals.missed_searches} "
        f"(notes reported {totals.missed_notes})\n"
        f'Labelled "no answer": {totals.no_ans_results} returned results, '
        f"{totals.no_ans_empty} returned nothing\n"
    )


def report(root: Path) -> str:
    """Return the privacy-preserving aggregate report of logged searches and outcome labels."""
    try:
        has_data = usage.log_has_data(root)
    except (OSError, UnicodeError) as exc:
        raise AoastError(f"cannot read usage log: {exc}") from exc
    if not has_data:
        return "No usage events.\n"

    summary = _scan_log(root)
    totals = _ReportTotals()
    for eid, snap in summary.labels.items():
        _accumulate_label(totals, summary.by_eid[eid], snap)
    return _format_report(summary, totals)
