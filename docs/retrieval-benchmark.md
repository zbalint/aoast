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

Measured 2026-12-31 at commit `1ff98d9` on 162 notes: Intel i5-6400 (4 cores), 12 GiB, Linux 6.18 under
WSL2, Python 3.14.4, git 2.53.0. The machine was shared (load average about 3), so compare latency
only against a run on the same machine under similar load. Score columns are deterministic.

### tuning

```
class             n   top1   hit5   rec5    sp5    gp5   zero     fm   part
---------------------------------------------------------------------------
overall         110  0.930  0.980  0.885  0.587  0.609  0.020  0.000  0.509
direct           10  1.000  1.000  1.000  1.000  1.000  0.000      -  0.000
paraphrase       10  0.700  0.900  0.900  0.409  0.409  0.100      -  0.900
typo             10  1.000  1.000  1.000  0.909  0.909  0.000      -  0.900
synonym          10  0.900  0.900  0.900  0.600  0.600  0.100      -  0.900
noisy            10  1.000  1.000  1.000  0.769  0.769  0.000      -  1.000
place-label      10  0.700  1.000  1.000  0.312  0.359  0.000      -  1.000
current          10  1.000  1.000  0.700  0.417  0.500  0.000      -  0.400
history          10  1.000  1.000  0.550  0.909  0.955  0.000      -  0.100
ambiguous        10  1.000  1.000  0.800  0.630  0.630  0.000      -  0.300
cross-project    10  1.000  1.000  1.000  0.714  0.714  0.000      -  0.100
no-answer        10      -      -      -      -      -      -  0.000  0.000
```

Latency: p50=152.0 p95=162.2 n=110 (milliseconds).

### holdout

```
class             n   top1   hit5   rec5    sp5    gp5   zero     fm   part
---------------------------------------------------------------------------
overall          66  0.867  0.933  0.900  0.347  0.379  0.017  0.000  0.591
direct            6  1.000  1.000  1.000  1.000  1.000  0.000      -  0.000
paraphrase        6  0.333  0.333  0.333  0.333  0.333  0.167      -  0.833
typo              6  1.000  1.000  1.000  0.200  0.200  0.000      -  1.000
synonym           6  1.000  1.000  1.000  0.300  0.300  0.000      -  0.667
noisy             6  1.000  1.000  1.000  0.200  0.200  0.000      -  1.000
place-label       6  1.000  1.000  1.000  0.316  0.316  0.000      -  1.000
current           6  0.500  1.000  0.917  0.316  0.447  0.000      -  0.833
history           6  0.833  1.000  1.000  0.273  0.409  0.000      -  1.000
ambiguous         6  1.000  1.000  0.750  0.750  0.750  0.000      -  0.167
cross-project     6  1.000  1.000  1.000  1.000  1.000  0.000      -  0.000
no-answer         6      -      -      -      -      -      -  0.000  0.000
```

Latency: p50=154.8 p95=177.7 n=66 (milliseconds).

The two splits were written by different authors and differ in how many notes their gold sets list, so
compare each split with its own earlier numbers, not with the other split. Each holdout class has only
6 queries: one query moves a class ratio by about 0.17.
