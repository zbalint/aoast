"""Store execution, fusion, and CLI for the spec 16 cue and multiquery experiment."""

import argparse
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import time

from retrieval_bench import cues_data, cues_report, data, scratch
from retrieval_bench.__main__ import SilentArgumentParser, UsageError

from aoast import commands, index, notes

_SCHEMA_MARKER = "fts5(title, tags, body,"
_SCHEMA_REPLACEMENT = "fts5(title, tags, body, cues,"
_RRF_K = 60
_TOP_LIMIT = 5
_ARM_LIMIT = 10
_DEFAULT_DATA_DIR = scratch.REPO_ROOT / "benchmarks" / "retrieval" / "cues"
_USAGE_LINE = "usage: python -m retrieval_bench.cues [--data <dir>] [--latency] [--json]"


@dataclass(frozen=True)
class ArmSpec:
    """Definition of one experiment arm."""

    name: str
    store: str
    limit: int = _ARM_LIMIT
    rewrites: int = 0
    retry: bool = False

    def queries_for(
        self, question: cues_data.Question, rewrite: cues_data.RewriteEntry
    ) -> tuple[str, ...]:
        """Return the ordered query texts issued for this arm."""
        return (question.text, *rewrite.rewrites[: self.rewrites])


ARM_SPECS: tuple[ArmSpec, ...] = (
    ArmSpec(name="A0", store="plain", limit=_TOP_LIMIT),
    ArmSpec(name="A1", store="plain", retry=True),
    ArmSpec(name="B", store="field", retry=True),
    ArmSpec(name="C", store="plain", rewrites=2),
    ArmSpec(name="D", store="field", rewrites=2),
    ArmSpec(name="Bb", store="body", retry=True),
    ArmSpec(name="C2", store="plain", rewrites=1),
)


@dataclass(frozen=True)
class StoreInfo:
    """Built scratch store handle and index file size."""

    clone: Path
    scratch_dir: Path
    index_bytes: int


@dataclass(frozen=True)
class StoreContext:
    """Shared store lookup context for executing arms."""

    id_to_key: dict[str, str]
    id_superseded_by: dict[str, str]

    def keys_for(self, ids: Sequence[str]) -> list[str]:
        """Map known note ids to their corpus keys, preserving order."""
        return [self.id_to_key[nid] for nid in ids if nid in self.id_to_key]


@contextmanager
def patch_cues_field(cues_by_id: dict[str, tuple[str, ...]]) -> Iterator[None]:
    """Temporarily add a `cues` FTS column and populate it during note insertion."""
    orig_schema = index._SCHEMA_SQL
    orig_insert = index._insert_note_rows
    if orig_schema.count(_SCHEMA_MARKER) != 1:
        raise ValueError("index schema marker not found exactly once")
    patched_schema = orig_schema.replace(_SCHEMA_MARKER, _SCHEMA_REPLACEMENT, 1)

    def _insert_with_cues(
        conn: sqlite3.Connection, note: notes.Note, meta: index._NoteStat
    ) -> None:
        orig_insert(conn, note, meta)
        cue_text = "\n".join(cues_by_id.get(note.id, ()))
        conn.execute(
            "UPDATE fts SET cues = ? WHERE rowid = (SELECT rowid FROM note WHERE id = ?)",
            (cue_text, note.id),
        )

    index._SCHEMA_SQL = patched_schema
    index._insert_note_rows = _insert_with_cues
    try:
        yield
    finally:
        index._SCHEMA_SQL = orig_schema
        index._insert_note_rows = orig_insert


def _reorder_supersession(ordered: Sequence[str], superseded_by: dict[str, str]) -> list[str]:
    present = set(ordered)
    emitted: set[str] = set()
    result: list[str] = []

    def _emit(nid: str) -> None:
        if nid in emitted:
            return
        target = superseded_by.get(nid)
        if target in present and target not in emitted:
            assert target is not None
            _emit(target)
        emitted.add(nid)
        result.append(nid)

    for nid in ordered:
        _emit(nid)
    return result


def fuse_rankings(
    calls: Sequence[tuple[Sequence[str], bool]],
    superseded_by: dict[str, str],
    limit: int = _TOP_LIMIT,
) -> tuple[str, ...]:
    """Fuse multiple `(ids, partial)` rankings using exact tier, Fraction RRF, and supersession."""
    if len(calls) == 1:
        return tuple(calls[0][0][:limit])
    exact: set[str] = set()
    scores: dict[str, Fraction] = {}
    best_rank: dict[str, int] = {}
    for ids, is_partial in calls:
        for rank, nid in enumerate(ids, start=1):
            if not is_partial:
                exact.add(nid)
            scores[nid] = scores.get(nid, Fraction(0)) + Fraction(1, _RRF_K + rank)
            prev = best_rank.get(nid)
            best_rank[nid] = rank if prev is None else min(prev, rank)
    ordered = sorted(
        scores,
        key=lambda nid: (0 if nid in exact else 1, -scores[nid], best_rank[nid], nid),
    )
    return tuple(_reorder_supersession(ordered, superseded_by)[:limit])


def build_body_corpus(exp: cues_data.ExperimentData) -> list[data.CorpusNote]:
    """Return the corpus with each note's cues appended to its body."""
    return [cues_data.note_with_cues(note, exp.cues[note.key]) for note in exp.corpus]


def _run_call(clone: Path, query_text: str, limit: int) -> cues_report.CallOutcome:
    opts = commands.SearchOptions(limit=limit, include_expired=False)
    start = time.perf_counter()
    out = commands.search_notes(clone, query_text, opts)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return cues_report.CallOutcome(
        ids=tuple(out.ids),
        partial=out.partial,
        text_bytes=len(out.text.encode("utf-8")),
        elapsed_ms=elapsed_ms,
    )


def _run_arm_question(
    clone: Path,
    ctx: StoreContext,
    spec: ArmSpec,
    pair: tuple[cues_data.Question, cues_data.RewriteEntry],
) -> cues_report.QuestionOutcome:
    question, rewrite = pair
    calls = [_run_call(clone, qtext, spec.limit) for qtext in spec.queries_for(question, rewrite)]
    triggered = spec.retry and (not calls[0].ids or calls[0].partial)
    if triggered:
        calls.append(_run_call(clone, rewrite.retry, spec.limit))
    fused_ids = fuse_rankings([(c.ids, c.partial) for c in calls], ctx.id_superseded_by, _TOP_LIMIT)
    top5_keys = tuple(ctx.keys_for(fused_ids))
    seen_keys = frozenset(key for call in calls for key in ctx.keys_for(call.ids[:_TOP_LIMIT]))
    return cues_report.QuestionOutcome(question, top5_keys, seen_keys, tuple(calls), triggered)


def _run_arms(
    exp: cues_data.ExperimentData,
    ctx: StoreContext,
    stores_by_name: dict[str, StoreInfo],
    specs: Sequence[ArmSpec],
) -> dict[str, list[cues_report.QuestionOutcome]]:
    return {
        spec.name: [
            _run_arm_question(stores_by_name[spec.store].clone, ctx, spec, (q, exp.rewrites[q.id]))
            for q in exp.questions
        ]
        for spec in specs
    }


def _make_store(corpus: Sequence[data.CorpusNote]) -> tuple[StoreInfo, dict[str, str]]:
    sdir = scratch.create_scratch_dir()
    try:
        clone, id_to_key = scratch.build_public_store(sdir, corpus)
        idx_bytes = (clone / index.INDEX_PATH).stat().st_size
        return StoreInfo(clone, sdir, idx_bytes), id_to_key
    except BaseException:
        shutil.rmtree(sdir, ignore_errors=True)
        raise


def _remove_stores(stores: Sequence[StoreInfo]) -> None:
    failed = False
    for store in stores:
        try:
            shutil.rmtree(store.scratch_dir)
        except Exception:
            failed = True
    if failed:
        raise scratch.ScratchError("scratch", "failed to remove scratch directory")


def run_experiment(exp: cues_data.ExperimentData, *, latency: bool = False) -> dict[str, object]:
    """Run all 7 arms across `plain`, `field`, and `body` scratch stores."""
    stores_by_name: dict[str, StoreInfo] = {}
    outcomes: dict[str, list[cues_report.QuestionOutcome]] = {}
    try:
        plain_store, id_to_key = _make_store(exp.corpus)
        stores_by_name["plain"] = plain_store
        key_to_id = {key: nid for nid, key in id_to_key.items()}
        ctx = StoreContext(
            id_to_key=id_to_key,
            id_superseded_by={
                key_to_id[n.key]: key_to_id[n.superseded_by]
                for n in exp.corpus
                if n.superseded_by is not None
            },
        )
        cues_by_id = {key_to_id[key]: vals for key, vals in exp.cues.items()}

        with patch_cues_field(cues_by_id):
            field_store, _ = _make_store(exp.corpus)
            stores_by_name["field"] = field_store
            outcomes.update(
                _run_arms(exp, ctx, stores_by_name, [s for s in ARM_SPECS if s.store == "field"])
            )

        body_store, _ = _make_store(build_body_corpus(exp))
        stores_by_name["body"] = body_store
        outcomes.update(
            _run_arms(exp, ctx, stores_by_name, [s for s in ARM_SPECS if s.store != "field"])
        )
    finally:
        _remove_stores(list(stores_by_name.values()))

    index_bytes = {name: stores_by_name[name].index_bytes for name in ("plain", "field", "body")}
    return cues_report.build_report(exp, outcomes, index_bytes, latency=latency)


def _parse_args(argv: Sequence[str]) -> tuple[Path, bool, bool]:
    parser = SilentArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--data", default=None)
    parser.add_argument("--latency", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    try:
        ns = parser.parse_args(list(argv))
    except argparse.ArgumentError as exc:
        raise UsageError("invalid arguments") from exc
    data_dir = _DEFAULT_DATA_DIR if ns.data is None else Path(str(ns.data))
    return data_dir, bool(ns.latency), bool(ns.as_json)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the spec 16 cue and multiquery experiment CLI."""
    tokens = sys.argv[1:] if argv is None else argv
    try:
        data_dir, latency, as_json = _parse_args(tokens)
    except UsageError:
        sys.stderr.write(f"error: {_USAGE_LINE}\n")
        return 2
    try:
        with scratch.isolated_git_env():
            exp = cues_data.load_experiment(data_dir)
            payload = run_experiment(exp, latency=latency)
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if as_json:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        sys.stdout.write(cues_report.format_report(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
