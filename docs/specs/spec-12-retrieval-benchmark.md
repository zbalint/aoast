# Spec 12: reproducible retrieval benchmark

## 0. Status

LOCKED.

**Scope.** Branch `develop`, main checkout, context `aoast-spec12-retrieval-benchmark`. New: `scripts/retrieval_bench/` (`__init__.py`, `__main__.py`, `data.py`, `score.py`, `scratch.py`), `benchmarks/retrieval/` (`corpus.json`, `tuning.json`, `holdout.json`, `manifest.json`), `tests/test_retrieval_bench.py`, `docs/retrieval-benchmark.md`. Edited: `src/aoast/notes.py` (`new_id` only: the parameter and the lines that use it), `tests/helpers.py`, `pyproject.toml`, `verify`, `.github/workflows/ci.yml` (the `mypy` command only), `docs/how-this-is-built.md`. Public test seams: `data`, `score`, `scratch` functions and `__main__.main(argv) -> int`. Does not touch: any ranking or search code (`index.py`, `queryterms.py`, `commands.py`), `src/aoast/template/`, `cli.py`, other CI steps.

## 1. Why

Ranking changes need a measurement that can be repeated. Earlier accuracy rounds (spec 4g) used a corpus and queries kept in a temporary directory, so they are gone and nobody can compare against them. This spec puts a synthetic corpus, labelled queries and a runner in the repository. It changes no ranking.

Rejected: a corpus derived from a real memory store (private text must not enter a public repository); score thresholds in `./verify` (a baseline comes first, thresholds come with the ranking spec); a scratch-only tester benchmark (what spec 4g did).

## 2. Data files (`benchmarks/retrieval/`)

All four are UTF-8 JSON. All content is invented for this benchmark: fictional people, places, projects and devices. No text is taken or paraphrased from any real memory store, private workspace, agent memory or log.

### 2.1 `corpus.json`

A list of notes: `{"key", "title", "tags", "body", "updated", "expiry"?, "superseded_by"?, "archived"?}`. `key` is unique kebab-case; titles are unique; `tags` are 1 to 8 strings matching `[a-z0-9-]{1,40}`; `updated` and `expiry` are `YYYY-MM-DDTHH:MM:SSZ`; `created` equals `updated`. `expiry` is before 2020-01-01 or after 2100-01-01, so a run never depends on the day. `superseded_by` names another key. Each rendered note stays within the tool's 65,536-byte read cap and loads back with `repo.load_note_at`. At least 150 notes across at least 4 project tags, including: superseded chains, expired notes, dated planning or history notes beside a current operational note on the same subject, groups of near-duplicate topics, and notes that share words with a query without being useful for it.

### 2.2 `tuning.json` and `holdout.json`

A list of queries: `{"id", "class", "family", "text", "gold", "include_expired"?}`. `gold` maps note keys to a grade: 2 = the answer, 1 = useful secondary context. It lists **every** relevant note, at most 5.

`id` is unique within its file. `text` is accepted by `queryterms.parse_query` (1 to 20 words, at most 1,000 characters) and contains no NUL character. A grade is the integer 1 or 2. A JSON object with a repeated key is invalid, in every file.

Classes (the only allowed values):

| class | meaning |
|---|---|
| `direct` | words of the answering note |
| `paraphrase` | same meaning, mostly other words |
| `typo` | one misspelled content word |
| `synonym` | a synonym replaces a key word |
| `noisy` | answerable query with extra unknown or irrelevant words |
| `place-label` | a place name plus a generic label word the note does not contain |
| `current` | a broad query with current intent; the current note is grade 2, the planning or history note grade 1 |
| `history` | a broad query on the same kind of subject asking for the earlier plan or past state; the history note is grade 2, the current note grade 1 |
| `ambiguous` | several notes are equally the answer (two or more grade 2) |
| `cross-project` | the answer competes with similar notes from other projects |
| `no-answer` | nothing in the corpus answers it; `gold` is `{}` |

Every class except `no-answer` has at least one grade-2 key. `tuning.json` has at least 10 queries per class, `holdout.json` at least 6. A `family` groups the variants of one underlying question and appears in only one of the two files. Query text is unique across both files after case folding and whitespace collapsing. Several families may share a topic.

**Holdout independence and order.** (1) The developer delivers corpus, `tuning.json`, runner and a manifest with those two hashes. (2) The tester, before running any search, test or benchmark and before reviewing `tuning.json`, writes `holdout.json` from `corpus.json` and this section only. (3) The tester then runs the cross-file tests of §5, which report only colliding indexes, and fixes collisions in its own file. (4) The architect freezes the file and adds its hash to the manifest. Only then do mutation and label review start. Test failures about `holdout.json` name indexes, never query text or gold. Whoever later tunes ranking does not read it. Distinct `family` strings do not prove independence; the author of the holdout is the safeguard.

### 2.3 `manifest.json`

`{"corpus.json": sha256, "tuning.json": sha256, "holdout.json": sha256}`. A test fails when a hash differs, so a change to corpus or labels is a deliberate, reviewed edit.

## 3. Runner (`scripts/retrieval_bench/`)

Run from the repository root:

```
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench [--split tuning|holdout] [--latency] [--json]
PYTHONPATH=scripts .venv/bin/python -m retrieval_bench --snapshot <clone-dir> --queries <file> [--json]
```

`--split` defaults to `tuning`; a split file with no query is invalid. `--data <dir>` (default `benchmarks/retrieval`) names the directory of the public files, which is how tests run a small fixture; per-class and corpus-size minimums are checked only by the tests. `--latency` is not allowed with `--snapshot`, because the query text would appear in a process argument list. Exit code 0 on a completed run, 2 on invalid input or arguments.

### 3.1 `data.py`

Loads and validates the per-file rules of §2.1 and §2.2 (the per-class minimums, the corpus-size and project-tag minimums, and the cross-file family and text rules are tests). Each file is at most 1 MiB, at most 2,000 notes and 2,000 queries. A violation of an entry raises with the file name and the entry's index; a file-level violation (oversized, malformed JSON, not a list, empty split, too many entries) raises with the file name only.

### 3.2 `scratch.py`

Owns building a disposable store.

- A clone with a local bare origin, initialised and pushed. `make_repo` and `init_clone` (with its `via_subprocess` parameter) move here from `tests/helpers.py`, which re-exports them as `from retrieval_bench.scratch import init_clone as init_clone, make_repo as make_repo`, so there is one copy. `_SRC_DIR` becomes `Path(__file__).resolve().parents[2] / "src"`. The bare origin is the clone's sibling, and both are inside the scratch directory.
- The benchmark process removes every inherited `GIT_*` variable and sets `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1` and `GIT_ALLOW_PROTOCOL=file` before its first git call, for its own git calls, the in-process `init_repo` and the launcher, and restores the environment when `main` returns. The one commit keeps its `-c user.name`/`-c user.email` form (`init_repo` does not commit).
- Public corpus: two passes. First give each key a stable id, `notes.new_id(updated, rand=hashlib.sha256(key.encode("utf-8")).digest()[:10])`; then write each note with `repo.write_note_bytes` (`archived=True` where set), mapping `superseded_by` to the successor's full id with the constant `supersede_reason` `"replaced in the benchmark corpus"`. A public run fails if `index.refresh` returns any warning.
- Snapshot: reads the source with `repo.list_note_ids(include_archived=True)`, `repo.locate_note` (the active file wins over an archived one with the same id) and `repo.load_note_at`, and writes the notes into the scratch store. It never writes, locks, syncs or runs git in the source. A missing source or one without a `memory/` directory is an error. A note that fails to load is skipped and counted; non-regular entries are ignored, as the tool itself ignores them. The operator supplies a disposable copy that nobody else is writing.
- Every scratch store is a fresh `tempfile.mkdtemp` under `<repo>/.tmp/retrieval-bench/`, removed in `finally`; the parent is created if missing. There is no option to place it elsewhere. The run is refused if `.tmp` or `.tmp/retrieval-bench` is a symlink, or if the resolved source contains or lies inside the resolved scratch parent.

`notes.new_id` gains `rand: bytes | None = None`; `None` keeps `os.urandom(10)`; any other length than 10 raises `ValueError`.

### 3.3 `score.py`

Pure functions over `(query, returned keys, partial flag)`. Each query runs through `commands.search_notes` with `SearchOptions(limit=5, include_expired=...)`, so the AND search, the partial fallback and the successor ordering are the real ones. Metrics, overall and for each class present in the split:

| name | definition |
|---|---|
| `top1` | answerable queries whose first result is grade 2 |
| `hit5` | answerable queries with a grade-2 note in the results |
| `recall5` | mean over answerable queries of (gold keys returned, both grades / gold keys) |
| `strict_p5` | grade-2 results / all results, over answerable queries |
| `graded_p5` | sum of result grades / (2 × all results), over answerable queries |
| `zero_result` | answerable queries with no result |
| `false_match` | `no-answer` queries with at least one result |
| `partial` | all queries answered by the partial fallback: the flag is set **and** at least one result came back |

"Answerable" means a non-`no-answer` class. `top1`, `hit5`, `recall5` and `zero_result` are fractions of answerable queries, `false_match` of `no-answer` queries. The two precisions are pooled over all results returned to answerable queries. `partial` is a fraction of all queries in the block. A returned note that is not in `gold` has grade 0. A metric with no denominator is `null`. Ratios are rounded to 3 decimals. Each block also gives `queries`, the count.

`--latency` additionally runs every query once, in order, through the scratch clone's launcher (`<clone>/aoast search [--expired] -- <text>`, output captured), and reports `p50` and `p95` in milliseconds (nearest rank: `sorted[ceil(q * n) - 1]`, 1 decimal) and `n`. A launcher run with a non-zero exit fails the whole run. No latency figure is asserted by any test.

### 3.4 `__main__.py`

Prints a plain-text table, or with `--json` one object: `{"split", "notes", "sha256": {...}, "overall": {...}, "classes": {...}, "latency_ms": {...}|null, "skipped_notes": n}`. `notes` is the number of notes in the scratch store; `sha256` holds the corpus and the split file under their file names. Without `--latency`, two runs on the same files print identical output.

### 3.5 Private mode

`--snapshot` and `--queries` are given together and exclude `--split` and `--latency`. The query file has the §2.2 shape, except `gold` keys are note ids or id prefixes, resolved with `repo.resolve_id` against every id listed in the source, copied or skipped, so a corrupt note cannot silently retarget a shared prefix; an unknown or ambiguous prefix, a resolved id that was not copied, or two keys resolving to one note is an invalid query. The per-class minimums, completeness of `gold` and the family rules are the author's business. Where the query file lives is not enforced; the docs tell the operator to keep it under `.tmp/`. A rerun gives the same result only while no expiry date passes in between.

The output is aggregates only: `split` is `"private"`, `sha256` is `{}`. The guarantee covers standard output and standard error: neither carries note text, title, tag, id, file path, query text or query id. Argument errors print a fixed usage line without echoing values. Every exception, including one raised by cleanup, is caught at the top of `main` and printed as a fixed line naming only the kind of input (`snapshot`, `queries`, `scratch`) and, for an invalid query entry, its index; no traceback and no exception text. Index refresh warnings and git output are captured and dropped.

## 4. Other edits

- `pyproject.toml`: `[tool.coverage.run] include` adds `scripts/retrieval_bench/*`; add `[tool.pytest.ini_options] pythonpath = ["scripts"]`.
- `verify` and the `mypy` command in `.github/workflows/ci.yml`: `mypy src scripts/retrieval_bench`.
- `docs/retrieval-benchmark.md`: how to run, the classes, the metric definitions, the holdout rule, private mode, and a baseline section (commit sha, machine description, overall and per-class tables for both splits, p50/p95). The baseline numbers are filled in by the architect at acceptance, naming the commit that holds the frozen data and runner; the page is committed after that commit.
- No end-to-end scenario in `tests/test_e2e.py`: this adds no `aoast` command. It is a developer script, covered by calling `main` in process (which is also what coverage measures).
- `docs/how-this-is-built.md`: one sentence pointing to that page.

## 5. Tests (`tests/test_retrieval_bench.py`)

One scenario per test.

- The committed files load and validate; `manifest.json` lists exactly the three files and their hashes match; per-class minimums for each split; family and text uniqueness across splits; at least 150 notes and 4 project tags.
- `score`: each metric on a hand-built case with known values, including `null` denominators, a grade-1 first result (not `top1`), and nearest-rank p50/p95.
- `data`: each per-file rule rejects a bad input (unknown class, unknown gold key, gold of 6, grade `true`, `no-answer` with gold, other class without a grade 2, duplicate title, duplicate query id, repeated JSON key, expiry inside 2020-2100, empty split, oversized file).
- `score` also covers results of unequal length, an empty partial fallback (not counted in `partial`) and a class absent from the split.
- A run on a small fixture corpus gives the expected metrics, and two runs print identical JSON.
- `--latency` on a small fixture returns `n` equal to the query count; a query starting with `-` works.
- A public fixture with a superseded chain and an archived note loads with no refresh warning.
- A run started with `GIT_DIR` and `GIT_WORK_TREE` pointing at another repository leaves it unchanged.
- Private mode on a fixture clone carrying distinctive markers in title, body, tag and query text: stdout and stderr contain none of them nor any note id, for a successful run, an invalid query file, a corrupt source note, a bad flag and a failing cleanup; `--latency` is refused; a missing source and a symlinked scratch parent are refused; the source tree's files and bytes are unchanged; a symlinked note in the source is not copied.
- The scratch directory is removed after a successful and a failing run.
- `new_id` with `rand` is stable and canonical; without `rand` two calls differ.

`holdout.json` arrives after the rest (§2.2). Until it and its hash are in, the tests that read it are expected to fail and are the only failures.

## 6. Trust boundary

The snapshot source is repository content and may be written by others. Paths: a symlinked or non-regular note (removed: the existing `repo` guards skip it); an oversized note (constrained: the existing read cap); note content reaching output (removed: aggregates only, §3.5); writes into the source (removed: read-only functions only); an oversized query file (constrained: §3.1 bounds); inherited git state redirecting writes (removed: §3.2 environment); a symlinked scratch parent or a source overlapping it (removed: refused). A source that changes while it is read is not handled: the operator supplies a disposable copy. The query file and arguments come from the local operator. Abuse cases are the private-mode tests of §5.

## 7. Out of scope

Any ranking, tokenisation or stopword change; embeddings; usage-log outcome labels; score thresholds or regression gates; CI jobs that run the benchmark; reading `.aoast/usage/` of any store.

## 8. Acceptance

- `./verify` exits 0 (ruff, mypy including the new package, pytest).
- `scripts/prepush-fast.sh` after commit: no introduced or degraded finding. Sonar pre-push gate passes.
- `git diff --stat c2b61fb -- src/aoast/index.py src/aoast/queryterms.py src/aoast/commands.py` is empty.
- `PYTHONPATH=scripts .venv/bin/python -m retrieval_bench --json` run twice gives byte-identical output; the same with `--split holdout`.
- Tester: mutation pass in a scratch copy (each metric definition, the family rule, the manifest check, the private-output rule, the source-read-only rule); a read of `corpus.json` and `tuning.json` for labels that are wrong or incomplete; the holdout file, in the order of §2.2.
- Architect: fills the baseline, and runs private mode once on a disposable copy of an authorised private clone, keeping the output out of the repository unless it is aggregate only.

## Claims about existing code

| claim | where | verified |
|---|---|---|
| `commands.search_notes` returns ids and a partial flag and runs AND then partial | `src/aoast/commands.py:515-542` | read |
| It works in a directory with `memory/` and `.aoast/`, with no git | probe, scratch store | probed |
| Guarded note reads exist: `list_note_ids`, `locate_note`, `load_note_at` | `src/aoast/repo.py:55,118,135` | names read; symlink behaviour to be shown by §5 test |
| `write_note_bytes(archived=True)` works on a fresh scratch clone, and the launcher's `search` runs there with uncommitted notes | probe, scratch clone | probed |
| Note scans keep only regular `.md` files with a canonical id | `src/aoast/repo.py:43-48` | read |
| `superseded_by` and `supersede_reason` must appear together | `src/aoast/notes.py:250-267` | read |
| A note file over 65,536 bytes is refused | `src/aoast/repo.py:13,99-107` | read |
| CI runs `mypy src` once | `.github/workflows/ci.yml:87` | read (grep) |
| `init_repo` needs a git repo with an origin | `src/aoast/scaffold.py:80-85` | read |
| Coverage counts only `src/aoast/*`; Sonar sources include `scripts` | `pyproject.toml`, `sonar-project.properties` | read |
| `make_repo`, `init_clone` live in `tests/helpers.py` | `tests/helpers.py` | read |

## Amendment 1 (architect, after the first implementation)

Scope adds `scripts/retrieval_bench/queries.py`: query and query-file loading may move there from `data.py`, which keeps the shared reading helpers and the corpus. A split along this line is allowed; CodeScene must report no finding on any new file, because the delta gate counts findings in new files as introduced.

## Amendment 2 (architect, after fix round 1)

Scope also allows:

- `scripts/retrieval_bench/gold.py`: gold-label validation and id resolution may move there from `queries.py`.
- The tests may split by responsibility into `tests/test_retrieval_bench*.py`: data and scoring checks apart from runner and private-mode checks. Fixture builders used by more than one of them go in `tests/retrieval_bench_fixtures.py`.

The Amendment 1 rule holds for every new file, tests included: CodeScene reports no finding.
