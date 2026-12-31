# Retrieval benchmark

This benchmark measures `aoast search` accuracy and latency across a synthetic, reproducible
corpus (`benchmarks/retrieval/`). It does not change ranking or enforce score thresholds.

## Running

Run from the repository root:

```sh
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench [--split tuning|holdout|diagnostic] [--latency] [--json]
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

## Diagnostic split

`--split diagnostic` loads `corpus.json` together with `diagnostic-notes.json` (16 extra notes
forming 8 `<subject>-now` / `<subject>-earlier` pairs) and evaluates `diagnostic.json` (20 queries
each of `paraphrase`, `current`, `history`, and `no-answer`). All three files appear in `sha256`.
This is a diagnostic set, not an acceptance holdout: any ranking change requires its own fresh
holdout written and frozen before implementation.

The JSON payload adds `"diagnostic"`, a list of rows for each non-empty `(class, pairs, overlap)`
bucket ordered by class (`paraphrase`, `current`, `history`, `no-answer`), `pairs` (`corpus`,
`new`), and `overlap` (`0-1`, `2+`). The plain-text output prints the same rows as a table after
the existing one.

| Column | Meaning |
| --- | --- |
| `pairs` | `new` when every gold key is in `diagnostic-notes.json`, else `corpus`; `-` for `no-answer` |
| `overlap` | `0-1` or `2+`, the max count of distinct query content-word stems matching one grade-2 note via FTS5 `"stem"*` (with `tokenize='porter unicode61', prefix='1 2 3'`); `-` for `no-answer` |
| `queries` (`n`) | Number of queries in the row |
| `rank1` (`r1`) | Answerable queries whose first grade-2 result is at rank 1 |
| `rank2_5` (`r2_5`) | Answerable queries whose first grade-2 result is at ranks 2–5 |
| `absent` (`abs`) | Answerable queries with no grade-2 result in the top 5 |
| `grade1_returned` (`g1r`) | Grade-1 gold keys returned across queries in the row |
| `grade1_total` (`g1t`) | Grade-1 gold keys listed across queries in the row |
| `returned_any` (`any`) | `no-answer` queries returning at least one result (`0` in other rows) |

### Investigation triggers

Over the 60 answerable queries only (excluding `no-answer`):

- 11 or more at `rank2_5` is a reason to investigate reranking.
- 11 or more `absent` is a reason to investigate retrieval of that kind (note writing or another
  method).

Both can apply. They are not proof and oblige no change. Counts are reported by class and pairs;
synthetic class sizes do not reflect real-use frequency.

### Frozen results

Two labellers marked the gold sets blind to each other and differed on 1 of 80 queries (a grade-1
note), settled by a third. All query and gold text was written for this split. The query author
reworded the 60 answerable queries before the freeze to reduce echoes of note titles, so ranks may
be lower than for queries that reuse a note's words. Run after the hash freeze (`notes` 178):

```text
class        pairs  ovlp    n   r1 r2_5  abs  g1r  g1t  any
paraphrase   corpus 0-1     1    0    0    1    0    0    0
paraphrase   corpus 2+      3    3    0    0    0    0    0
paraphrase   new    0-1     4    0    0    4    0    0    0
paraphrase   new    2+     12    8    4    0    0    0    0
current      corpus 2+     12    6    6    0   13   13    0
current      new    2+      8    5    3    0    8    8    0
history      corpus 2+     12   11    1    0   12   12    0
history      new    2+      8    8    0    0    8    8    0
no-answer    -      -      20    0    0    0    0    0    9
```

Of the 60 answerable queries, 41 had the answer at rank 1, 14 at ranks 2-5 and 5 not in the top 5.
By class, ranks 2-5: paraphrase 4, current 9, history 1; absent: paraphrase 5 (all five of the
queries sharing at most one content-word stem with the answer), current 0, history 0. The
`rank2_5` trigger (11 or more) is met; the `absent` trigger is not.

## Cue and multiquery experiment

Spec 16 defines a separate, frozen experiment measuring write-time cues and multiple lexical
queries without changing `src/`:

```sh
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench.cues [--data <dir>] [--latency] [--json]
```

The default data directory is `benchmarks/retrieval/cues`. Its four input files (`notes.json`,
`questions.json`, `cues.json`, `rewrites.json`) and their SHA-256 manifest were authored and frozen
before the single run reported under "Results" below.

### Arms

Every call uses `commands.search_notes` with `limit=10` and `include_expired=False`, except `A0`
which uses `limit=5`. Multi-call arms fuse results by exact tier first, then reciprocal-rank sum
`1 / (60 + rank)` computed with `fractions.Fraction`, then best rank, then note id, followed by
supersession reordering and cut to 5.

| Arm | Store | Calls |
| --- | --- | --- |
| `A0` | `plain` | Question only (`limit=5`) |
| `A1` (baseline) | `plain` | Question; then `retry` if the first result is empty or `partial` |
| `B` | `field` (separate FTS `cues` column, weight 1) | Same as `A1` |
| `C` | `plain` | Question and both rewrites |
| `D` | `field` | Question and both rewrites |
| `Bb` (sensitivity) | `body` (cues appended after a blank line) | Same as `A1` |
| `C2` (two-call) | `plain` | Question and first rewrite, always two calls |

`A1`'s retry rule (empty or `partial`) is a reproducible stand-in, not the owner's rule (the
owner's assistant retries when results are empty or irrelevant; a partial result can be useful and
an exact one irrelevant).

### Primary measure and verdicts

- **Primary measure:** `success` — answerable questions where every required note key appears in
  the top 5 returned results.
- **Comparisons:** Paired on `success` against `A1` with an exact two-sided sign test (`p = 1` when
  `wins + losses == 0`), plus `D_vs_C` and `D_vs_B` win/loss counts.
- **Verdicts** (`B`, `C`, `D`, `Bb`; `C2` gets no verdict): with `misses` = `A1` answerable
  failures and `threshold = max(6, ceil(misses / 3))`, every verdict is `inconclusive` when
  `misses < 12`. Otherwise an arm is `helps` only when all six rules hold (else `does-not-help`):
  1. `wins - losses >= threshold`;
  2. `p` passes Holm step-down at `.05` over `{B, C, D}` (stopping at the first failure), or
     `p <= .05` for `Bb` (sensitivity);
  3. no-answer questions returning any result are at most `A1`'s;
  4. in each of `current` and `history`, required notes found are at least `A1`'s;
  5. `rank1` is at least `A1`'s minus 2;
  6. unrounded `graded_p5` is at least `A1`'s minus `.03` (passes if `A1`'s is `null`; fails if
     only the arm's is `null`).

### Results

One run over 180 synthetic notes and 160 questions (120 answerable, 40 no-answer), data committed
in `04268f6`, harness `5e78489`.

**Every verdict is `inconclusive`.** `A1` missed 3 answerable questions; the rules need at least
12 misses before any arm can be judged. No guide or tool change follows from this run.

| Arm | All required in top 5 | Rank 1 | Graded p@5 | No-answer with results | Calls | Output bytes | ms p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `A0` | 116/120 | 94 | 0.287 | 39/40 | 160 | 208600 | 9.5 / 11.5 |
| `A1` | 117/120 | 95 | 0.290 | 39/40 | 312 | 411697 | 17.8 / 20.7 |
| `B` | 117/120 | 97 | 0.291 | 39/40 | 311 | 417764 | 19.6 / 23.3 |
| `C` | 120/120 | 96 | 0.276 | 40/40 | 480 | 979969 | 29.6 / 33.3 |
| `D` | 120/120 | 96 | 0.276 | 40/40 | 480 | 1016700 | 33.1 / 37.6 |
| `Bb` | 117/120 | 97 | 0.291 | 39/40 | 311 | 424324 | 18.1 / 21.1 |
| `C2` | 120/120 | 91 | 0.277 | 40/40 | 320 | 711870 | 20.1 / 24.3 |

Paired against `A1` (wins / losses on the primary measure):

| Arm | Wins | Losses | p |
| --- | --- | --- | --- |
| `B` | 1 | 1 | 1.00 |
| `Bb` | 1 | 1 | 1.00 |
| `C` | 3 | 0 | 0.25 |
| `D` | 3 | 0 | 0.25 |
| `C2` | 3 | 0 | 0.25 |

`D` against `C`: 0 / 0. `D` against `B`: 3 / 0.

- **Where the differences are.** `A1`'s 3 misses were all `history` questions (17 of 20 required
  notes found). `C`, `D` and `C2` found all 20. `B` and `Bb` found 18, and lost one `multi-note`
  required note (39 of 40). Why those questions were missed was not diagnosed.
- **No-answer.** Nearly every no-answer question returned something in every arm. `C`, `D` and
  `C2` each returned results for one more of them than `A1`, so `C` and `D` would also have failed
  rule 3, and their margin of 3 is below the threshold of 6.
- **Cost.** `C` and `D` made 480 calls to `A1`'s 312 and returned about 2.4 times the bytes. `C2`
  made 320 calls, returned about 1.7 times the bytes and ranked a required note first 91 times to
  `A1`'s 95. Cues averaged 197 characters per note; the index was 487424 bytes plain,
  692224 with the `cues` field and 552960 with cues in the body.
- **The retry proxy barely selects.** `A1` retried on 152 of 160 questions, mostly because the first
  result was `partial`; a partial first result still held a required note on 110 of the 120
  answerable questions.
- **The set was too easy to test the idea.** A single question (`A0`) already succeeded on 116 of
  120. Probably the model-written questions share too many words with their notes; this was not
  measured.

How the data was authored, and where it departed from the plan:

- One model family wrote the notes and questions and, in fresh sessions, relabelled the gold and
  audited the cues; another wrote the cues and rewrites. Isolation rested on instructions.
- The relabel matched the required notes of all 160 questions. 11 differed only in secondary notes
  and were settled by also listing the replaced or replacing version (this affects graded p@5 only).
  The architect had seen a few sample cues and rewrites by then, none for those questions.
- The audit flagged 78 of 900 cues as adding facts; 71 were reworded and 7 removed. The reworded
  cues were not audited again.
- A session hook made each of the three cue and rewrite sessions run one unrelated memory search
  before it could write. The result was a note about that hook, older than this data.
- Latencies were measured while another process was building and testing on the same machine; do
  not compare them with other runs.
- Synthetic data says little about a real store.

## Agent follow-up advice pilot (spec 17)

Question: do two advisory sentences (follow `supersedes` for an earlier state; a shared name in a
partial match is not evidence) change what an agent answers? Protocol:
[spec 17](specs/spec-17-agent-followup-trial.md), staged pilot of Amendment 2; cases in
`benchmarks/retrieval/followup/`. One run of isolated `claude-sonnet-5-6` sessions over the spec 16
synthetic store: 6 cases each of history, unknown, answerable and exact-but-irrelevant, both arms.

**Result: every one of the 48 sessions was correct, so the pilot found no effect to measure.** No
session was invalid. The current guide made no errors, so the rule for stage 2 was not met and the
larger run was not started. No guide or output change follows.

| Class (6 cases per arm) | Correct, current / advice | Calls | Output bytes |
| --- | --- | --- | --- |
| history | 6 / 6 | 17 / 18 | 10607 / 10426 |
| unknown | 6 / 6 | 20 / 20 | 22300 / 18436 |
| answerable | 6 / 6 | 16 / 13 | 11823 / 7508 |
| exact-but-irrelevant | 6 / 6 | 19 / 20 | 11195 / 9901 |

- In 3 of 6 history cases per arm the newer note first appeared without the old one; the agent went
  on to the old note in both arms.
- Wrong confident answers and wrong abstentions: none in either arm.
- Cost: $0.69 at list price, including 3 unscored harness sessions.
- Limits: one model, a small synthetic store, cases written by a model, 6 cases per class. It says
  nothing about weaker models or large real stores. The case author's session may not have been
  emptied by its reset (it had written cues for the same notes before).
