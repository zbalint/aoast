# Spec 13: drop weak extra results from partial search

## 0. Status

REJECTED at acceptance (section 6). Not implemented; current search behaviour is unchanged.

Scope: `src/aoast/index.py`, `tests/test_search.py`, `tests/test_e2e.py`, `docs/architecture.md`
(the sentence describing the partial fallback), `docs/retrieval-benchmark.md` (new numbers).
Does not touch `queryterms.py`, `commands.py`, `scripts/retrieval_bench/`, `benchmarks/`, the index
schema or any other test. Location: main checkout, branch `develop`. Public test seams:
`index.search_partial` and the `aoast search` launcher. Context: `aoast-spec13-partial-cut`.

## 1. Why

When no note matches every word, partial search returns any note holding two query words, so a
good first answer arrives with weak ones behind it. On the tuning split, requiring a returned note
to match at least (best match - 1) distinct words changes:

| Measure | Before | After |
|---|---|---|
| strict precision@5 (grade 2 / returned) | 105/179 = 0.587 | 105/147 = 0.714 |
| graded precision@5 (grade sum / 2 x returned) | 218/358 = 0.609 | 217/294 = 0.738 |
| recall sum over 100 answerable queries | 88.5 | 88.0 |
| top1, hit@5, zero-result, false match, every class | | unchanged |

The one loss is query `t-his-06`, which asks for an earlier plan. The old plan note (grade 2)
stays first; the current recipe (grade 1, what replaced it) is dropped because it shares fewer
words. The two notes have no supersession link; with one, successor expansion keeps it. History
recall@5 goes from 0.55 to 0.50. The owner side accepted this as a precision for secondary-recall
trade.

Rejected, measured on tuning:

- best match only: precision 0.824, but current recall@5 0.70 to 0.50.
- best match - 2: precision 0.618, same history loss.
- one-word rescue for rare words when nothing has two: false match 0.4 to 0.7.
- filling short exact results with partial hits: recall up, precision down, and an unmarked exact
  result would stop meaning "matches every word". A separate question.
- field weights and coverage-first ordering: no missing class improved its top1.

Not addressed: paraphrases sharing one word or none with their note, and first-place errors in
paraphrase and place-label queries.

## 2. `src/aoast/index.py`

Today `_partial_rowids` (line 622) returns the rowids of notes matching at least
`_MIN_PARTIAL_MATCHES` stems, capped at `_PARTIAL_CANDIDATE_CAP`, and `search_partial` (line 635)
binds them as `:ids` for both `_PARTIAL_SEARCH_SQL` and `_PARTIAL_SEARCH_CHAIN_SQL`.

Target shape:

- `_partial_rowids(conn, words) -> dict[int, int]`: rowid to matched-stem count, same floor and cap.
- A constant `_MAX_PARTIAL_COVERAGE_GAP = 1` beside the other partial constants.
- A new SQL constant selecting, from `json_each(:candidate_ids)`, the rowids that pass the same tag
  and expiry conditions as `_PARTIAL_SEARCH_SQL`. It is bound to `json.dumps(list(counts))`, never
  to the dict (`json_each` over an object yields its values).
- `_strongest_rowids(conn, counts, tag, cutoff) -> list[int]`: among the eligible candidates, the
  rowids whose count is at least (highest eligible count - `_MAX_PARTIAL_COVERAGE_GAP`); empty when
  none is eligible.
- `search_partial` binds the strongest rowids as `:ids` for the primary query and keeps every
  candidate as `:ids` for the chain query.

Rules that follow, each observable:

- An expired (without `--include-expired`) or tag-excluded note never raises the bar.
- The floor of two stems stays: with a best count of 2, every note matching 2 is kept.
- The threshold is max(2, highest eligible count - 1), counts taken from the capped candidates.
  The cap still precedes the filters.
- The cut narrows the primary query only. The result limit applies after successor expansion, as
  today, so with `limit=1` a weak successor can take the place of the note it replaces.
- A kept superseded note still brings its successor even when the successor is below the bar, as
  long as the successor matches two stems and passes the filters.
- Ordering rules, header and line format are unchanged. The header ("each contains at least 2 of
  your words") stays true. The first result can differ only because a weaker primary row is gone.

The cut is computed before the primary query, so snippets are not built for rows the cut drops.

`docs/architecture.md` line 72: say that the fallback's ranked matches are limited to notes matching
at least max(2, best eligible match - 1) stems, and that a superseded match still brings its
matching replacements.

## 3. Verified facts

| Claim | Where | How |
|---|---|---|
| Both partial queries filter by `json_each(:ids)` | `index.py:100-122` | read |
| Successors are emitted only if the chain query matches them | `index.py`, `_emit_with_successors` | read |
| Existing partial tests use candidates within one stem of each other | `tests/test_search.py:260-357`, `tests/test_supersede.py:206-233,381-` | read; 47 pass at 10edb5d |
| The partial header is pinned verbatim | `tests/test_search.py:304`, `tests/test_commands.py:360`, `tests/test_e2e.py:631` | read; unchanged |
| The candidate cap test stays valid | `tests/test_search.py:309-340` | read: it expects exactly one statement containing `json_each(:ids)`; the eligibility query uses `:candidate_ids` |
| Other `search_partial` callers use three-word queries | `tests/test_task.py:248`, `tests/test_usage.py:333,410` | read; no change expected |
| `./verify` loads the holdout file to validate it | `tests/test_retrieval_bench.py:31-70` | read |
| `--json` emits ratios, not counts | `scripts/retrieval_bench/score.py:49-91` | read |

## 4. Out of scope

Stop words, synonym lists, recency boosts, embeddings or any dependency, exact search, rare-word
rescue, exact-result top-up, ranking weights, the candidate cap, installing or upgrading any live
workspace.

## 5. Acceptance

1. Tests in `tests/test_search.py`, each of which fails when its rule is broken (the first fails on
   the old code; the others are contract tests):
   - with a best match of four stems, a two-stem note is dropped and a three-stem note kept;
   - separately, an expired note and a tag-excluded note with higher coverage do not raise the bar,
     and with `include_expired` the expired note does;
   - a kept superseded note still emits a successor that is below the bar, next to an unrelated
     weak note that stays dropped, checked at limits 1 and 2;
   - with `limit=1`, a two-stem note that ranks above the four-stem note before the change (title
     against body) is not returned; the test first fails on the old code.
2. `tests/test_e2e.py`: a launcher scenario where a note matching four of five query words is
   returned and one matching two is not.
3. `PYTHONPATH=scripts .venv/bin/python -m retrieval_bench --split tuning --json`: overall strict
   p5 at least 0.70; no class worse than at 10edb5d in top1, hit5, zero_result or false_match; no
   class worse in recall5 except history, at 0.50 or higher.
4. `--split holdout --json`, run once, by the architect, after the implementation is final: no class
   worse than at 10edb5d in top1, hit5, recall5, zero_result or false_match; overall strict p5 not
   lower. The report gives graded p5 and the exact numerators and denominators beside each. A
   failure rejects the change. The rule is never adjusted against holdout. `--json` drops the
   counts, so the one holdout run goes through a wrapper under `.tmp/` that calls the benchmark's
   `main` and records the overall counts from `score._answerable_counts`; it is checked on tuning
   first. Exact fractions are overall only. Baseline ratios are those of
   `docs/retrieval-benchmark.md` (code identical to 10edb5d). A null metric stays null; for
   zero_result and false_match lower is better.
5. Latency, run by the architect: `--split tuning --latency` on a `git archive 10edb5d` copy and on
   the change, back to back on the same idle machine, each with `PYTHONPATH` set to that tree's
   absolute `src` and `scripts` and `aoast.__file__` checked: p50 and p95 no more than 10 ms
   higher. The architect also times a tag-filtered `search_partial` with 1,000 candidates on a
   synthetic store, both trees: median no more than 10 ms higher.
6. `./verify` and `scripts/prepush-fast.sh` pass. The developer and tester do not open the holdout
   file or run the benchmark on it; the validation that `./verify` itself does is allowed.

## 6. Result (2026-12-31): rejected

The candidate met sections 5.1 to 5.3 and `./verify`, then failed 5.4: holdout history recall@5 fell
from 1.0 to 0.917. Section 5.4 allows no exception, so the change was not committed. Latency (5.5)
was not measured.

| Holdout, overall | Before | Candidate |
|---|---|---|
| strict precision@5 | 59/170 = 0.347 | 59/75 = 0.787 |
| graded precision@5 | 129/340 = 0.379 | 128/150 = 0.853 |
| recall sum | 54.0 | 53.5 |
| top1, hit@5, zero-result, false match | | unchanged |

This holdout has now been seen in aggregate. It may serve as a disclosed regression set; accepting a
later candidate needs a fresh holdout, written independently and frozen before implementation.

### Proposal not yet specified: two ranked tiers

Keep today's result set and print it in two tiers: notes passing the section 2 rule first, the rest
under a "weaker matches" header, one line each. Nothing is dropped, so combined recall cannot fall.
It is a change to the public output, and formatting alone is not a precision gain: it helps only if
readers treat the second tier as weaker, which needs evidence from use.
