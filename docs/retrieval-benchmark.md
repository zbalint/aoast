# Retrieval benchmark

This benchmark measures `aoast search` accuracy and latency across a synthetic, reproducible
corpus (`benchmarks/retrieval/`). It does not change ranking or enforce score thresholds.

## Running

Run from the repository root:

```sh
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench [--split tuning|holdout] [--latency] [--json]
```

- `--split` defaults to `tuning`.
- `--data <dir>` overrides `benchmarks/retrieval` (used by tests with small fixtures).
- `--latency` also executes every query once through the scratch clone's `./aoast search` launcher
  and reports nearest-rank `p50`, `p95` (milliseconds, 1 decimal), and `n`.
- `--json` emits one JSON object: `split`, `notes`, `sha256`, `overall`, `classes`, `latency_ms`,
  and `skipped_notes`. Without `--latency`, repeated runs on identical files produce byte-identical
  output.
- Exit code is `0` on a completed run and `2` on invalid input or arguments.

## Query classes

| Class | Meaning |
| --- | --- |
| `direct` | Words drawn from the answering note |
| `paraphrase` | Same meaning, mostly different words |
| `typo` | One misspelled content word |
| `synonym` | A synonym replaces a key word |
| `noisy` | Answerable query with extra unknown or irrelevant words |
| `place-label` | Place name plus a generic label word not in the note |
| `current` | Broad query with current intent; current note is grade 2, history/planning note grade 1 |
| `history` | Broad query for earlier plan or past state; history/planning note is grade 2, current note grade 1 |
| `ambiguous` | Two or more notes are equally the answer (grade 2) |
| `cross-project` | Answer competes with similar notes from other projects |
| `no-answer` | Nothing in the corpus answers it (`gold` is `{}`) |

## Metrics

Every query runs through `commands.search_notes` with `SearchOptions(limit=5, include_expired=...)`.
Gold grades are `2` (the answer) and `1` (useful secondary context). Unlisted returned notes have
grade `0`. Ratios are rounded to 3 decimals; a metric with a zero denominator is `null`.

| Metric | Definition |
| --- | --- |
| `queries` | Number of queries in the block |
| `top1` | Fraction of answerable queries whose first result is grade 2 |
| `hit5` | Fraction of answerable queries with at least one grade-2 result |
| `recall5` | Mean over answerable queries of (gold keys returned, both grades / total gold keys) |
| `strict_p5` | Grade-2 results / all results, pooled over answerable queries |
| `graded_p5` | Sum of result grades / (2 × all results), pooled over answerable queries |
| `zero_result` | Fraction of answerable queries returning no results |
| `false_match` | Fraction of `no-answer` queries returning at least one result |
| `partial` | Fraction of all queries where the partial fallback flag is set **and** at least one result came back |

## Holdout rule

`corpus.json` and `tuning.json` are authored first, with their SHA-256 digests recorded in
`manifest.json`. The tester writes `holdout.json` from `corpus.json` and the specification alone,
before running any search, test, or benchmark and before reading `tuning.json`. Cross-split tests
report only colliding indexes so `holdout.json` can be fixed without exposing query text or gold
labels. The architect then freezes `holdout.json` and adds its hash to `manifest.json`. Whoever
tunes ranking does not read `holdout.json`.

## Private mode

Measure a disposable copy of a private clone without printing any note or query content:

```sh
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench --snapshot <clone-dir> --queries <file> [--json]
```

- Keep private query files under `.tmp/` (gitignored), never in tracked paths.
- Supply a disposable snapshot copy that no other process is writing. The runner only reads the
  source and never writes, locks, syncs, or runs git inside it.
- `--latency` and `--split` are rejected in private mode so query text never appears in a process
  argument list.
- Gold keys are note ids or id prefixes resolved against every id listed in the source (copied or
  skipped).
- Output is aggregate counts and ratios only (`split` is `"private"`, `sha256` is `{}`). Errors on
  stderr are fixed lines naming only the input kind (`snapshot`, `queries`, `scratch`) and, for an
  invalid query entry, its index.

## Baseline

*To be filled in by the architect at acceptance with commit SHA, machine description, overall and
per-class tables for both `tuning` and `holdout`, and `p50`/`p95` latency.*
