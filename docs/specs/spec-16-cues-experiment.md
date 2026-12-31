# Spec 16: experiment on write-time cues and multiple lexical queries

## 0. Status

LOCKED. Main checkout `/home/zbalint/workspace/aoast`, branch `develop`, context
`aoast-cues-multiquery`. Public test seam: `python -m retrieval_bench.cues` and the public names
of `retrieval_bench.cues`.

Scope of the implementation: new `scripts/retrieval_bench/cues.py`, new
`tests/test_retrieval_bench_cues.py`, and `docs/retrieval-benchmark.md` (one new section). Data
under `benchmarks/retrieval/cues/` is authored and committed later by the steps in section 3, not
by the implementer. Does not touch `src/`, the other `scripts/retrieval_bench` modules, existing
tests or data files.

## 1. Why

Two ideas might raise recall without a model or embedding in the tool: the writer of a note adds
likely future phrasings ("cues"), or the searcher runs several rewordings and merges the results.
Published evidence for a plain BM25 index is thin: in LongMemEval (arXiv 2410.10813) appending
extracted facts to the indexed text helped BM25, keyphrases were roughly flat, and merging separate
ranked lists did much worse than appending. So measure before building anything. No result of this
experiment changes the tool by itself. Rejected: appending cues to the body as the primary arm
(cues must stay separate from factual text, for previews and provenance; kept as a sensitivity
arm); adding a column in `src/` (no product change before evidence); gold-aware retry (leaks).

## 2. `scripts/retrieval_bench/cues.py`

Entry: `PYTHONPATH=scripts .venv/bin/python -m retrieval_bench.cues [--data <dir>] [--latency]
[--json]`. Default data directory `benchmarks/retrieval/cues`. Exit 0 on a completed run, 2 with
a one-line `error:` message on invalid input or arguments. Runs inside
`scratch.isolated_git_env()`; scratch directories come from `scratch.create_scratch_dir()` and are
removed on every path. Without `--latency`, two runs give byte-identical output.

### 2.1 Data

`load_experiment(data_dir)` reads and validates, using the capped loaders in `data`:

- Every input, the manifest's four included, is read through the capped loaders before it is
  hashed. `notes.json` and `questions.json` are non-empty. All rules below are checked before any
  store is built.
- `manifest.json`: object with exactly the four names below and their SHA-256. A missing name,
  extra name or mismatch is an error.
- `notes.json`: corpus format (`data.load_corpus`). No note is archived or has an `expiry`
  (`archived: false` is the same as absent); a superseding note is not itself superseded. Each note
  with its cues appended (the `body` store form) must still be a valid note within
  `data.MAX_NOTE_BYTES`.
- `questions.json`: list of `{"id","class","text","required":[keys],"secondary":[keys]}`, at most
  2000. Classes: `paraphrase`, `implicit`, `multi-note`, `current`, `history`, `cross-project`,
  `no-answer`. `required` and `secondary` are empty for `no-answer`; otherwise `required` is
  non-empty (at least 2 for `multi-note`). Together at most 5 keys, no repeats, all known. No key
  is in `required` of two questions. Ids unique.
- `cues.json`: one `{"note": key, "cues": [..]}` per note, every note exactly once, 1 to 6 cues,
  each non-empty, at most 8 whitespace-separated words and 80 characters.
- `rewrites.json`: one `{"id", "rewrites": [a, b], "retry": r}` per question id, exactly once.
  `a`, `b` and the question differ pairwise after casefolding and collapsing whitespace. `r` has 1
  or 2 whitespace-separated words.

Every question, rewrite and retry text must pass `queryterms.parse_query`.

### 2.2 Stores

Three scratch stores from the same notes, each in its own scratch directory, built with
`scratch.build_public_store`, `plain` first. Its id-to-key map serves all three (ids are stable).
Results are compared by note key, from `Output.ids`; supersession comes from the corpus's
`superseded_by`.

- `plain`: notes as written.
- `field`: a separate FTS column `cues`. A context manager replaces, for its duration,
  `index._SCHEMA_SQL` (adding `cues` after `body` in the `fts5(` column list; raise if that text is
  not found exactly once) and `index._insert_note_rows` (call the original, then
  `UPDATE fts SET cues = ? WHERE rowid = (SELECT rowid FROM note WHERE id = ?)`, values joined by
  newlines), and restores both on every exit. Build and every search of this store run inside it.
  No bm25 weight is passed for the new column, so it weighs 1.
- `body`: each note's cues appended to its body after a blank line.

### 2.3 Arms

Every call is `commands.search_notes` with `SearchOptions(limit=10, include_expired=False)`,
except A0 which uses `limit=5`.

| Arm | Store | Calls |
|---|---|---|
| A0 | plain | the question |
| A1 (baseline) | plain | the question; then `retry` if the first result is empty or `partial` |
| B | field | as A1 |
| C | plain | the question and both rewrites |
| D | field | as C |
| Bb (sensitivity) | body | as A1 |
| C2 (two-call) | plain | the question and the first rewrite, always two calls |

A1's retry is a reproducible stand-in, not the owner's rule (the owner's assistant retries when
results are empty or irrelevant; a partial result can be useful and an exact one irrelevant).
The output text and the docs say so.

**Fusion**, used whenever an arm made more than one call: a note is in the exact tier if any call
with `partial` false returned it, else in the partial tier. Score is the sum of `1/(60 + rank)`
over every call that returned it, rank from 1, computed with `fractions.Fraction`. Order: exact tier first; then higher score; then
better best rank; then note id. Then walk that list and, for a note whose superseding note is also
in the list and not yet emitted, emit the superseding note first; no note is emitted twice. Cut to
5. With one call, the result is that call's first 5.

### 2.4 Measures, per arm

For an answerable question with required set R and returned top five T:

- `success`: R is a subset of T (all-required hit@5). This is the primary measure.
- `rank1`: the number of answerable questions whose first note in T is in R.
- per-note recall: notes of R found, and total, per class.
- `graded_p5`: sum of grades (required 2, secondary 1, other 0) over twice the returned notes,
  pooled over answerable questions; null if nothing was returned. Compared unrounded.
- `seen`: R is a subset of the union of each call's own first five.

Also: no-answer questions with any result; calls made; bytes of `Output.text` summed over calls;
index file bytes per store; cue characters per note (all cue strings' lengths, no separators, over the number of notes); with `--latency`, p50 and p95 of each arm's
summed `search_notes` time per question (`score.nearest_rank_percentiles`); retry triggers for A1
and B; answerable A0 questions whose result was exact and non-empty yet held no required note, and partial yet
held one.

### 2.5 Comparisons and verdicts

Paired on `success` against A1, for B, C, D, Bb and C2: wins, losses, exact two-sided sign test
`p = min(1, 2 * sum(C(n,k), k = 0..min(wins,losses)) / 2^n)` with `n = wins + losses` (p = 1 when
n = 0), newly false and newly silent no-answer questions. D against C and D against B: wins and
losses only.

`misses` is A1's answerable failures. `threshold = max(6, ceil(misses / 3))`. If `misses < 12`,
every verdict is `inconclusive`. Otherwise an arm `helps` only if all hold, else `does-not-help`:

1. `wins - losses >= threshold`;
2. its p passes: for B, C, D by Holm's step-down over those three (sorted ascending, limits
   .05/3, .05/2, .05, stop at the first failure); for Bb, `p <= .05` (reported as sensitivity, not
   part of the family);
3. no-answer questions with any result are not more than A1's;
4. in each of `current` and `history`, required notes found are not fewer than A1's;
5. `rank1` is at least A1's minus 2;
6. `graded_p5` is at least A1's minus .03 (passes when A1's is null; fails when only the arm's is null).

C2 gets no verdict: `verdicts` has exactly the keys `B`, `C`, `D`, `Bb`. `--json` prints one object with the keys `notes`, `sha256`, `arms`,
`comparisons`, `misses`, `threshold`, `verdicts`, `triggers`, `a0_exact_irrelevant`,
`a0_partial_useful`, `index_bytes`, `cue_chars_per_note`, `latency_ms` (null without
`--latency`). The text form prints the same figures as tables. Neither prints question, cue,
rewrite or note text.

## 3. Data authoring and the run (architect's steps, after section 2 is committed)

Order: notes; then questions and gold; freeze the notes and the question ids and texts (gold may still be
corrected until the manifest is committed); then cues, from the notes only; rewrites
and retry, from the question texts only, shuffled, without class labels; an independent relabel of
gold from notes and questions, without cues or first labels; an audit of cues for added facts.

- About 180 notes, topics disjoint from the existing corpus and splits. 160 questions: 120
  answerable and 40 no-answer, at least 15 of each answerable class.
- Each author is a fresh session that works from a directory holding only its input, is told not
  to read the repository, memory or history, and writes only there. Ids are opaque. The note and
  question author runs a different model family from the cue and rewrite authors. The architect
  has read earlier benchmark queries and authors nothing.
- Gold disagreements are counted and settled by the architect before any search, without seeing
  cues or rewrites. A cue that states a new fact is removed or reworded by its author role.
- Data and `manifest.json` are committed before the first run over them. After that no data or
  harness edit; a defect voids the run and it is reported as void.
- The run is one invocation with `--latency --json`. Aggregate results, verdicts and the gold
  disagreement count go into `docs/retrieval-benchmark.md`.

**What the verdicts lead to.** B helps and Bb helps: propose a guide line about writing likely
phrasings into a note. B helps and Bb does not: report that a separate field may be needed; a new
spec and an owner decision would follow. C helps: propose a guide line about searching with two
rewordings; no built-in fusion without a separate decision. D helps while B and C do not: report
the combination for an owner decision. Otherwise record the result and stop.

**Known limits, to be stated with the results.** Isolation of authors rests on instructions.
Model-written questions and cues may share habits that flatter cues. A union of three searches
returns at least what the question alone returns, so C and D can easily fail rule 3 (neither
  necessarily contains A1's retry results). Synthetic data says
little about a real store.

## 4. `docs/retrieval-benchmark.md`

Add a section "Cue and multiquery experiment": the command, the arms table, the primary measure,
the verdict rules, the proxy caveat, and that the data is frozen before the run. No results until section 3.

## 5. Out of scope

Any change to `src/`, the guide, the note format, the CLI of `aoast`, existing splits, existing
harness modules or their tests. Weight tuning. Reproducing the "irrelevant results" retry.

## 6. Acceptance

Tests in `tests/test_retrieval_bench_cues.py`, on small fixtures written by the tests:

- A0's returned ids equal a direct `search_notes(limit=5)` call.
- A word present only in a cue is found in `field` and `body`, not in `plain`; the `field` preview
  does not contain it. On a fixture below the limit, with no query word sharing a stem or prefix
  with any cue, `field` returns the same set of notes as `plain` (order may differ: the extra
  column changes BM25 length normalisation).
- After the context manager, including on an exception, `index._SCHEMA_SQL` and
  `index._insert_note_rows` are the original objects; a schema without the marker raises.
- Fusion: tier beats score; score, best-rank and id ties; supersession reorder; cut to 5.
- Sign test: (7,0) is .015625, (8,2) is .109375, (0,0) is 1. Holm stop-at-first-failure. Each of
  verdict rules 1 to 6 and `inconclusive` has a case that flips on it alone.
- Each validation rule in 2.1 has a rejecting case; a manifest mismatch exits 2.
- Two runs give identical JSON; no input text appears in either output form.

Commands, both exit 0 (baseline: `./verify` gave 529 passed on 62c49af):

```sh
./verify
scripts/prepush-fast.sh
```

`git status --short` lists only the three scope files. The tester runs a mutation pass in a scratch
copy over fusion, verdict rules, validation and the field patch.

## 7. Claims about existing code

| Claim | Where | Verified |
|---|---|---|
| Unlisted bm25 columns weigh 1; search passes 10, 5, 1 | `src/aoast/index.py:81-108` | read; probe: column patch gave identical ids on all 110 tuning queries, cue-only hit, cue absent from output |
| The schema text holds `fts5(title, tags, body,` once; the insert function is looked up at call time | `index.py:73,355-379,400-412` | read; probe |
| `search_notes` returns `ids`, and `partial` true whenever the exact pass is empty | `commands.py:515-542` | read |
| Adding classes to `queries.CLASSES` would break the split minimum tests, so the experiment has its own loader | `tests/test_retrieval_bench.py:23-39` | read |
| `manifest.json` in the parent directory has a fixed file list, so this data has its own manifest | `tests/test_retrieval_bench.py:42-49` | read |

## Amendment 1: module layout

The one-module scope in section 0 gave one file four responsibilities. This replaces that part of
section 0 and the seam line; behaviour in sections 2 to 6 is unchanged.

Modules under `scripts/retrieval_bench/`:

- `cues_data.py`: section 2.1 (types and `load_experiment`).
- `cues_report.py`: sections 2.4 and 2.5 (measures, paired comparisons, verdicts, text form). It
  reads question outcomes and does not call search or build stores.
- `cues.py`: sections 2.2 and 2.3 (field patch, stores, arms, fusion) and the command line.
- `cli.py`: the silent argument parser and usage error now private in `__main__.py`, moved
  unchanged under public names. `__main__.py` and `cues.py` both use it. No other change to
  `__main__.py`.

Tests import each name from its owning module. Scope is these files, the test file and
`docs/retrieval-benchmark.md`. Acceptance adds: `cs review` reports 10 for each new module and for
the new test file, and no lower score for `__main__.py` than before. No `noqa` is added.

## Amendment 2: the parser stays in `__main__.py`

Amendment 1 asked both to move the silent parser out of `__main__.py` and not to lower that file's
score; moving the four small methods lowers its mean complexity score. There is no `cli.py`.
`__main__.py` keeps the parser and usage error, renamed to the public `SilentArgumentParser` and
`UsageError`, and `cues.py` imports them from `retrieval_bench.__main__`. Nothing else in
`__main__.py` changes.

## Amendment 3: shared validation helpers in the loader

`cues_data.py` repeats checks that already exist and is mostly one-line guards. Scope adds
`data.py` and `queries.py` under `scripts/retrieval_bench/`, for these changes only:

- `data.EntryRef.require(condition: bool, message: str) -> None` raises `self.fail(message)` when
  the condition is false. `cues_data.py` writes each guard as this call, with the condition stated
  as what must hold (not a negated copy of the old `if`). Existing callers of `fail` do not change.
- `queries.py`: the body of `_load_query_text` becomes the public
  `check_query_text(text, field, ref)` (NUL and `parse_query`), which `_load_query_text` calls;
  `_require_nonempty_str` becomes public `require_nonempty_str`. `cues_data.py` uses both, and
  `normalize_query_text` in place of its own copy.
- `cues_data.py` checks the manifest's key set with `data.require_entry_keys`, and compares each
  computed hash with the manifest value directly (no separate type check).

Every validation rule in section 2.1 keeps its rejecting test.
