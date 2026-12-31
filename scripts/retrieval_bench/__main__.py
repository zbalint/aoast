"""CLI entry point for the reproducible retrieval benchmark."""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import NoReturn

from retrieval_bench import data, diagnostic, queries, score, scratch

from aoast import commands, repo

_USAGE_LINE = (
    "usage: python -m retrieval_bench [--split tuning|holdout|diagnostic] [--data <dir>] "
    "[--latency] [--json] | --snapshot <clone-dir> --queries <file> [--json]"
)
_DIAGNOSTIC_NOTES_FILE = "diagnostic-notes.json"
_DEFAULT_DATA_DIR = scratch.REPO_ROOT / "benchmarks" / "retrieval"
_SEARCH_LIMIT = 5
_LAUNCHER_TIMEOUT = 60


class _UsageError(ValueError):
    """Invalid command-line arguments."""


class _SilentArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that never echoes argument values or prints usage itself."""

    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        del status
        raise _UsageError(message or "invalid arguments")

    def print_help(self, file: object = None) -> None:
        del file

    def print_usage(self, file: object = None) -> None:
        del file


@dataclass(frozen=True)
class _CliArgs:
    split: str = "tuning"
    split_explicit: bool = False
    data_dir: Path = _DEFAULT_DATA_DIR
    latency: bool = False
    as_json: bool = False
    snapshot: Path | None = None
    queries_file: Path | None = None


def _build_parser() -> _SilentArgumentParser:
    parser = _SilentArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--split", default=None)
    parser.add_argument("--data", default=None)
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--queries", default=None)
    parser.add_argument("--latency", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _parse_args(argv: Sequence[str]) -> _CliArgs:
    parser = _build_parser()
    try:
        ns = parser.parse_args(list(argv))
    except argparse.ArgumentError as exc:
        raise _UsageError("invalid arguments") from exc
    args = _CliArgs(
        split="tuning" if ns.split is None else str(ns.split),
        split_explicit=ns.split is not None,
        data_dir=_DEFAULT_DATA_DIR if ns.data is None else Path(str(ns.data)),
        latency=bool(ns.latency),
        as_json=bool(ns.as_json),
        snapshot=None if ns.snapshot is None else Path(str(ns.snapshot)),
        queries_file=None if ns.queries is None else Path(str(ns.queries)),
    )
    _validate_args(args)
    return args


def _validate_private_args(args: _CliArgs) -> None:
    if args.snapshot is None or args.queries_file is None:
        raise _UsageError("snapshot and queries must be given together")
    if args.split_explicit or args.latency:
        raise _UsageError("split and latency are not allowed with snapshot")


def _validate_args(args: _CliArgs) -> None:
    if args.snapshot is not None or args.queries_file is not None:
        _validate_private_args(args)
        return
    if args.split not in ("tuning", "holdout", "diagnostic"):
        raise _UsageError("invalid split")


def _run_queries(
    clone: Path,
    query_list: Sequence[queries.Query],
    id_to_key: dict[str, str] | None = None,
) -> list[score.QueryResult]:
    results: list[score.QueryResult] = []
    for query in query_list:
        opts = commands.SearchOptions(limit=_SEARCH_LIMIT, include_expired=query.include_expired)
        out = commands.search_notes(clone, query.text, opts)
        if id_to_key is None:
            returned = tuple(out.ids)
        else:
            returned = tuple(id_to_key[nid] for nid in out.ids if nid in id_to_key)
        results.append(score.QueryResult(query=query, returned=returned, partial=out.partial))
    return results


def _measure_latency(clone: Path, query_list: Sequence[queries.Query]) -> dict[str, int | float]:
    samples: list[float] = []
    launcher = str(clone / "aoast")
    for query in query_list:
        cmd = [launcher, "search"]
        if query.include_expired:
            cmd.append("--expired")
        cmd.extend(["--", query.text])
        start = time.perf_counter()
        proc = subprocess.run(
            cmd,
            cwd=clone.parent,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LAUNCHER_TIMEOUT,
        )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if proc.returncode != 0:
            raise scratch.ScratchError("scratch", f"launcher exited with {proc.returncode}")
        samples.append(elapsed_ms)
    return score.nearest_rank_percentiles(samples)


def _fmt_metric(val: object) -> str:
    if val is None:
        return "-"
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return f"{val:.3f}"
    return str(val)


def _format_row(label: str, block: dict[str, object]) -> str:
    cols = (
        ("queries", 4),
        ("top1", 6),
        ("hit5", 6),
        ("recall5", 6),
        ("strict_p5", 6),
        ("graded_p5", 6),
        ("zero_result", 6),
        ("false_match", 6),
        ("partial", 6),
    )
    cells = " ".join(f"{_fmt_metric(block[key]):>{width}}" for key, width in cols)
    return f"{label:<14} {cells}"


def _format_table(payload: dict[str, object]) -> str:
    header = (
        f"{'class':<14} {'n':>4} {'top1':>6} {'hit5':>6} {'rec5':>6} "
        f"{'sp5':>6} {'gp5':>6} {'zero':>6} {'fm':>6} {'part':>6}"
    )
    lines = [
        f"split: {payload['split']}  notes: {payload['notes']}  "
        f"skipped: {payload['skipped_notes']}",
        header,
        "-" * len(header),
    ]
    overall = payload["overall"]
    assert isinstance(overall, dict)
    classes = payload["classes"]
    assert isinstance(classes, dict)

    lines.append(_format_row("overall", overall))
    for cls, block in classes.items():
        lines.append(_format_row(cls, block))

    latency = payload["latency_ms"]
    if isinstance(latency, dict):
        lines.append(f"latency_ms: p50={latency['p50']} p95={latency['p95']} n={latency['n']}")
    diag_rows = payload.get("diagnostic")
    if isinstance(diag_rows, list):
        lines.append("")
        lines.append(diagnostic.format_diagnostic_table(diag_rows))
    return "\n".join(lines) + "\n"


def _emit(payload: dict[str, object], as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        sys.stdout.write(_format_table(payload))


def _remove_scratch(scratch_dir: Path | None) -> bool:
    if scratch_dir is None:
        return True
    try:
        shutil.rmtree(scratch_dir)
    except Exception:
        return False
    return True


def _load_public_inputs(
    args: _CliArgs,
) -> tuple[list[data.CorpusNote], list[queries.Query], dict[str, str], frozenset[str] | None]:
    corpus_path = args.data_dir / "corpus.json"
    split_name = f"{args.split}.json"
    split_path = args.data_dir / split_name
    is_diagnostic = args.split == "diagnostic"
    extra_path = args.data_dir / _DIAGNOSTIC_NOTES_FILE

    groups = (
        data.load_corpus_groups(corpus_path, extra_path)
        if is_diagnostic
        else data.load_corpus_groups(corpus_path)
    )
    corpus = [note for group in groups for note in group]
    valid_keys = frozenset(note.key for note in corpus)
    query_list = queries.load_queries(split_path, valid_keys=valid_keys)
    new_keys: frozenset[str] | None = None
    sha256 = {"corpus.json": data.sha256_file(corpus_path)}
    if is_diagnostic:
        diagnostic.validate_diagnostic_queries(query_list, split_name)
        new_keys = frozenset(note.key for note in groups[1])
        sha256[_DIAGNOSTIC_NOTES_FILE] = data.sha256_file(extra_path)
    sha256[split_name] = data.sha256_file(split_path)
    return corpus, query_list, sha256, new_keys


def _run_public(args: _CliArgs) -> dict[str, object]:
    corpus, query_list, sha256, new_keys = _load_public_inputs(args)

    scratch_dir: Path | None = None
    try:
        scratch_dir = scratch.create_scratch_dir()
        clone, id_to_key = scratch.build_public_store(scratch_dir, corpus)
        results = _run_queries(clone, query_list, id_to_key)
        latency = _measure_latency(clone, query_list) if args.latency else None
    finally:
        if not _remove_scratch(scratch_dir):
            raise scratch.ScratchError("scratch", "failed to remove scratch directory")

    overall, classes = score.score_all(results)
    payload: dict[str, object] = {
        "split": args.split,
        "notes": len(corpus),
        "sha256": sha256,
        "overall": overall,
        "classes": classes,
        "latency_ms": latency,
        "skipped_notes": 0,
    }
    if new_keys is not None:
        payload["diagnostic"] = diagnostic.build_rows(results, corpus, new_keys)
    return payload


def _run_private(args: _CliArgs) -> dict[str, object]:
    assert args.snapshot is not None
    assert args.queries_file is not None

    scratch_dir: Path | None = None
    cleanup_ok = True
    try:
        scratch_dir = scratch.create_scratch_dir(source=args.snapshot)
        store = scratch.build_snapshot_store(scratch_dir, args.snapshot)
        query_list = queries.load_queries(
            args.queries_file,
            resolve_key=lambda prefix: repo.resolve_id(store.all_source_ids, prefix),
            copied_keys=store.copied_ids,
        )
        results = _run_queries(store.clone, query_list)
    finally:
        cleanup_ok = _remove_scratch(scratch_dir)

    if not cleanup_ok:
        raise scratch.ScratchError("scratch", "cleanup failed")

    overall, classes = score.score_all(results)
    return {
        "split": "private",
        "notes": store.note_count,
        "sha256": {},
        "overall": overall,
        "classes": classes,
        "latency_ms": None,
        "skipped_notes": store.skipped_notes,
    }


def _private_error_line(exc: BaseException) -> str:
    if isinstance(exc, data.DataError):
        if exc.index is None:
            return "error: invalid queries"
        return f"error: invalid queries entry at index {exc.index}"
    if isinstance(exc, scratch.ScratchError):
        return f"error: invalid {exc.kind}"
    return "error: scratch failure"


def main(argv: list[str] | None = None) -> int:
    """Run the retrieval benchmark CLI and return an exit code (0 or 2)."""
    tokens = sys.argv[1:] if argv is None else argv
    try:
        args = _parse_args(tokens)
    except _UsageError:
        sys.stderr.write(_USAGE_LINE + "\n")
        return 2

    is_private = args.snapshot is not None
    try:
        with scratch.isolated_git_env():
            payload = _run_private(args) if is_private else _run_public(args)
    except Exception as exc:
        if is_private:
            sys.stderr.write(_private_error_line(exc) + "\n")
        else:
            sys.stderr.write(f"error: {exc}\n")
        return 2

    _emit(payload, args.as_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
