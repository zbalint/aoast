"""Measures, paired comparisons, verdicts, and text formatting for spec 16."""

from collections.abc import Sequence
from dataclasses import dataclass
import math

from retrieval_bench import cues_data, score

ARMS: tuple[str, ...] = ("A0", "A1", "B", "C", "D", "Bb", "C2")
VERDICT_ARMS: tuple[str, ...] = ("B", "C", "D", "Bb")
HOLM_ARMS: tuple[str, ...] = ("B", "C", "D")
COMPARISON_ARMS: tuple[str, ...] = ("B", "C", "D", "Bb", "C2")


@dataclass(frozen=True)
class CallOutcome:
    """Result of one `search_notes` invocation."""

    ids: tuple[str, ...]
    partial: bool
    text_bytes: int
    elapsed_ms: float


@dataclass(frozen=True)
class QuestionOutcome:
    """Aggregated outcome for one question under one arm."""

    question: cues_data.Question
    top5_keys: tuple[str, ...]
    seen_keys: frozenset[str]
    calls: tuple[CallOutcome, ...]
    triggered: bool = False


def _grade_sum(outcome: QuestionOutcome) -> int:
    req = set(outcome.question.required)
    sec = set(outcome.question.secondary)
    total = 0
    for key in outcome.top5_keys:
        if key in req:
            total += 2
        elif key in sec:
            total += 1
    return total


def _add_class_recall(per_class: dict[str, dict[str, int]], outcome: QuestionOutcome) -> None:
    req = set(outcome.question.required)
    bucket = per_class.setdefault(outcome.question.query_class, {"found": 0, "total": 0})
    bucket["found"] += sum(1 for key in req if key in outcome.top5_keys)
    bucket["total"] += len(req)


def _measure_arm(outcomes: Sequence[QuestionOutcome]) -> dict[str, object]:
    per_class: dict[str, dict[str, int]] = {}
    answerable = 0
    success = 0
    rank1 = 0
    seen = 0
    grade_sum = 0
    returned_total = 0
    no_answer_any = 0
    calls = 0
    output_bytes = 0
    for outcome in outcomes:
        calls += len(outcome.calls)
        output_bytes += sum(c.text_bytes for c in outcome.calls)
        if outcome.question.query_class == "no-answer":
            no_answer_any += int(bool(outcome.top5_keys))
            continue
        answerable += 1
        req = set(outcome.question.required)
        success += int(req <= set(outcome.top5_keys))
        rank1 += int(bool(outcome.top5_keys) and outcome.top5_keys[0] in req)
        seen += int(req <= outcome.seen_keys)
        returned_total += len(outcome.top5_keys)
        grade_sum += _grade_sum(outcome)
        _add_class_recall(per_class, outcome)
    graded_p5 = None if returned_total == 0 else grade_sum / (2 * returned_total)
    return {
        "answerable": answerable,
        "success": success,
        "rank1": rank1,
        "seen": seen,
        "graded_p5": graded_p5,
        "per_class_recall": per_class,
        "no_answer_any": no_answer_any,
        "calls": calls,
        "output_bytes": output_bytes,
    }


def sign_test_p(wins: int, losses: int) -> float:
    """Exact two-sided sign test p-value."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1))
    return min(1.0, 2.0 * tail / (2**n))


def holm_passes(p_values: dict[str, float]) -> dict[str, bool]:
    """Holm step-down at 0.05 over the given family, stopping at the first failure."""
    m = len(p_values)
    ordered = sorted(p_values.items(), key=lambda item: (item[1], item[0]))
    passed: dict[str, bool] = dict.fromkeys(p_values, False)
    for idx, (key, p_val) in enumerate(ordered):
        if p_val <= 0.05 / (m - idx):
            passed[key] = True
        else:
            break
    return passed


def _pair_counts(
    arm: Sequence[QuestionOutcome], ref: Sequence[QuestionOutcome]
) -> tuple[int, int, int, int]:
    wins = 0
    losses = 0
    newly_false = 0
    newly_silent = 0
    for a_out, r_out in zip(arm, ref, strict=True):
        if a_out.question.query_class == "no-answer":
            a_any = bool(a_out.top5_keys)
            r_any = bool(r_out.top5_keys)
            newly_false += int(a_any and not r_any)
            newly_silent += int(not a_any and r_any)
            continue
        req = set(a_out.question.required)
        a_ok = req <= set(a_out.top5_keys)
        r_ok = req <= set(r_out.top5_keys)
        wins += int(a_ok and not r_ok)
        losses += int(not a_ok and r_ok)
    return wins, losses, newly_false, newly_silent


def _pair_outcomes(
    arm: Sequence[QuestionOutcome], ref: Sequence[QuestionOutcome]
) -> dict[str, int | float]:
    wins, losses, newly_false, newly_silent = _pair_counts(arm, ref)
    return {
        "wins": wins,
        "losses": losses,
        "p": sign_test_p(wins, losses),
        "newly_false": newly_false,
        "newly_silent": newly_silent,
    }


def _wins_losses(
    arm: Sequence[QuestionOutcome], ref: Sequence[QuestionOutcome]
) -> dict[str, int | float]:
    wins, losses, _, _ = _pair_counts(arm, ref)
    return {"wins": wins, "losses": losses}


def _graded_p5_passes(arm_val: float | None, a1_val: float | None) -> bool:
    if a1_val is None:
        return True
    if arm_val is None:
        return False
    return arm_val >= a1_val - 0.03


def _recall_guard_passes(arm_metrics: dict[str, object], a1_metrics: dict[str, object]) -> bool:
    arm_rec = arm_metrics["per_class_recall"]
    a1_rec = a1_metrics["per_class_recall"]
    assert isinstance(arm_rec, dict) and isinstance(a1_rec, dict)
    for cls in ("current", "history"):
        a_found = int(arm_rec.get(cls, {}).get("found", 0))
        r_found = int(a1_rec.get(cls, {}).get("found", 0))
        if a_found < r_found:
            return False
    return True


def _as_int(val: object) -> int:
    assert isinstance(val, int) and not isinstance(val, bool)
    return val


def _as_opt_float(val: object) -> float | None:
    if val is None:
        return None
    assert isinstance(val, (int, float)) and not isinstance(val, bool)
    return float(val)


def _passes_guardrails(arm_metrics: dict[str, object], a1_metrics: dict[str, object]) -> bool:
    checks = (
        _as_int(arm_metrics["no_answer_any"]) <= _as_int(a1_metrics["no_answer_any"]),
        _recall_guard_passes(arm_metrics, a1_metrics),
        _as_int(arm_metrics["rank1"]) >= _as_int(a1_metrics["rank1"]) - 2,
        _graded_p5_passes(
            _as_opt_float(arm_metrics["graded_p5"]), _as_opt_float(a1_metrics["graded_p5"])
        ),
    )
    return all(checks)


def evaluate_verdicts(
    arms: dict[str, dict[str, object]],
    comparisons: dict[str, dict[str, int | float]],
) -> tuple[int, int, dict[str, str]]:
    """Compute `(misses, threshold, verdicts)` for `B`, `C`, `D`, and `Bb`."""
    a1 = arms["A1"]
    misses = _as_int(a1["answerable"]) - _as_int(a1["success"])
    threshold = max(6, math.ceil(misses / 3))
    if misses < 12:
        return misses, threshold, dict.fromkeys(VERDICT_ARMS, "inconclusive")
    holm = holm_passes({arm: float(comparisons[arm]["p"]) for arm in HOLM_ARMS})
    verdicts: dict[str, str] = {}
    for arm in VERDICT_ARMS:
        comp = comparisons[arm]
        p_ok = holm[arm] if arm in holm else float(comp["p"]) <= 0.05
        margin_ok = int(comp["wins"]) - int(comp["losses"]) >= threshold
        verdicts[arm] = (
            "helps"
            if (margin_ok and p_ok and _passes_guardrails(arms[arm], a1))
            else "does-not-help"
        )
    return misses, threshold, verdicts


def _a0_diagnostics(a0_outcomes: Sequence[QuestionOutcome]) -> tuple[int, int]:
    exact_irrelevant = 0
    partial_useful = 0
    for outcome in a0_outcomes:
        if outcome.question.query_class == "no-answer":
            continue
        first = outcome.calls[0]
        has_req = bool(set(outcome.question.required) & set(outcome.top5_keys))
        exact_irrelevant += int(not first.partial and bool(first.ids) and not has_req)
        partial_useful += int(first.partial and has_req)
    return exact_irrelevant, partial_useful


def _latency_percentiles(
    outcomes: dict[str, list[QuestionOutcome]],
) -> dict[str, dict[str, int | float]]:
    return {
        arm: score.nearest_rank_percentiles(
            [sum(c.elapsed_ms for c in o.calls) for o in outcomes[arm]]
        )
        for arm in ARMS
    }


def _trigger_counts(outcomes: dict[str, list[QuestionOutcome]]) -> dict[str, int]:
    return {arm: sum(1 for o in outcomes[arm] if o.triggered) for arm in ("A1", "B")}


def build_report(
    exp: cues_data.ExperimentData,
    outcomes: dict[str, list[QuestionOutcome]],
    index_bytes: dict[str, int],
    *,
    latency: bool = False,
) -> dict[str, object]:
    """Assemble the complete JSON-serializable report payload from arm outcomes."""
    arms = {arm: _measure_arm(outcomes[arm]) for arm in ARMS}
    comparisons: dict[str, dict[str, int | float]] = {
        arm: _pair_outcomes(outcomes[arm], outcomes["A1"]) for arm in COMPARISON_ARMS
    }
    comparisons["D_vs_C"] = _wins_losses(outcomes["D"], outcomes["C"])
    comparisons["D_vs_B"] = _wins_losses(outcomes["D"], outcomes["B"])
    misses, threshold, verdicts = evaluate_verdicts(arms, comparisons)
    exact_irr, partial_use = _a0_diagnostics(outcomes["A0"])
    cue_chars = sum(len(c) for vals in exp.cues.values() for c in vals) / len(exp.corpus)
    return {
        "notes": len(exp.corpus),
        "sha256": exp.sha256,
        "arms": arms,
        "comparisons": comparisons,
        "misses": misses,
        "threshold": threshold,
        "verdicts": verdicts,
        "triggers": _trigger_counts(outcomes),
        "a0_exact_irrelevant": exact_irr,
        "a0_partial_useful": partial_use,
        "index_bytes": index_bytes,
        "cue_chars_per_note": cue_chars,
        "latency_ms": _latency_percentiles(outcomes) if latency else None,
    }


def _format_comparisons(comparisons: dict[str, dict[str, int | float]]) -> list[str]:
    lines = [
        "",
        f"{'cmp':<7} {'wins':>5} {'loss':>5} {'p':>9} {'new_fm':>6} {'new_ok':>6}",
        "-" * 43,
    ]
    for arm in COMPARISON_ARMS:
        c = comparisons[arm]
        lines.append(
            f"{arm:<7} {int(c['wins']):>5} {int(c['losses']):>5} {float(c['p']):>9.6f} "
            f"{int(c['newly_false']):>6} {int(c['newly_silent']):>6}"
        )
    for pair in ("D_vs_C", "D_vs_B"):
        c = comparisons[pair]
        lines.append(f"{pair:<7} {int(c['wins']):>5} {int(c['losses']):>5}")
    return lines


def _format_per_class_recall(arms: dict[str, dict[str, object]]) -> list[str]:
    seen_classes: set[str] = set()
    for arm in ARMS:
        rec = arms[arm]["per_class_recall"]
        assert isinstance(rec, dict)
        seen_classes.update(rec.keys())
    classes = [c for c in cues_data.EXPERIMENT_CLASSES if c in seen_classes]
    if not classes:
        return []
    header = f"{'arm':<4} " + " ".join(f"{cls:>13}" for cls in classes)
    lines = ["", "per_class_recall (found/total):", header, "-" * len(header)]
    for arm in ARMS:
        rec = arms[arm]["per_class_recall"]
        assert isinstance(rec, dict)
        cells = []
        for cls in classes:
            bucket = rec.get(cls, {"found": 0, "total": 0})
            cells.append(f"{bucket['found']}/{bucket['total']}")
        lines.append(f"{arm:<4} " + " ".join(f"{cell:>13}" for cell in cells))
    return lines


def _format_sha256(sha256: dict[str, str]) -> list[str]:
    ordered = [name for name in cues_data.MANIFEST_FILES if name in sha256]
    ordered.extend(sorted(set(sha256) - set(ordered)))
    return ["sha256:", *(f"  {name}={sha256[name]}" for name in ordered)]


def format_report(payload: dict[str, object]) -> str:
    """Format aggregate experiment results without any note, cue, rewrite, or question text."""
    arms = payload["arms"]
    assert isinstance(arms, dict)
    comparisons = payload["comparisons"]
    assert isinstance(comparisons, dict)
    verdicts = payload["verdicts"]
    assert isinstance(verdicts, dict)
    triggers = payload["triggers"]
    assert isinstance(triggers, dict)
    idx_bytes = payload["index_bytes"]
    assert isinstance(idx_bytes, dict)
    sha256 = payload["sha256"]
    assert isinstance(sha256, dict)
    lines = [
        f"notes: {payload['notes']}  misses: {payload['misses']}  threshold: {payload['threshold']}",
        "note: A1 retry (empty or partial) is a reproducible proxy, not the owner's rule.",
        *_format_sha256(sha256),
        f"{'arm':<4} {'ans':>4} {'ok':>4} {'r1':>4} {'seen':>4} {'gp5':>7} "
        f"{'na':>4} {'calls':>6} {'bytes':>8}",
        "-" * 54,
    ]
    for arm in ARMS:
        m = arms[arm]
        gp5 = "-" if m["graded_p5"] is None else f"{float(m['graded_p5']):.4f}"
        lines.append(
            f"{arm:<4} {m['answerable']:>4} {m['success']:>4} {m['rank1']:>4} {m['seen']:>4} "
            f"{gp5:>7} {m['no_answer_any']:>4} {m['calls']:>6} {m['output_bytes']:>8}"
        )
    lines.extend(_format_per_class_recall(arms))
    lines.extend(_format_comparisons(comparisons))
    lines.append("")
    lines.append("verdicts: " + ", ".join(f"{k}={v}" for k, v in verdicts.items()))
    lines.append(
        f"triggers: A1={triggers['A1']} B={triggers['B']}  "
        f"a0_exact_irrelevant={payload['a0_exact_irrelevant']}  "
        f"a0_partial_useful={payload['a0_partial_useful']}"
    )
    cue_chars_val = payload["cue_chars_per_note"]
    assert isinstance(cue_chars_val, (int, float))
    lines.append(
        f"index_bytes: plain={idx_bytes['plain']} field={idx_bytes['field']} "
        f"body={idx_bytes['body']}  cue_chars_per_note={float(cue_chars_val):.2f}"
    )
    latency = payload["latency_ms"]
    if isinstance(latency, dict):
        lines.append(
            "latency_ms: "
            + " ".join(
                f"{arm}={latency[arm]['p50']}/{latency[arm]['p95']}(n={latency[arm]['n']})"
                for arm in ARMS
            )
        )
    return "\n".join(lines) + "\n"
