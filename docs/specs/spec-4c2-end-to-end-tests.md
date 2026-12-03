# Spec 4c2: end-to-end tests

## 0. Status

**LOCKED.** Context id: `aoast-e2e-2026-12-03`. Location: main checkout, branch `develop`, base = HEAD at lock time.

**Scope.** Create `tests/test_e2e.py`. Edit `tests/helpers.py` (shared helpers only if needed), `AGENTS.md` (one rule line),
`docs/how-this-is-built.md` (one sentence). Does not touch `src/`, `.github/`, `verify`, `pyproject.toml`, or any other test file.
Public test seam: the launcher process (`./aoast` inside a clone made by `python -m aoast init`); the code under test always runs out of process.

## 1. Why

Every existing test calls `aoast.cli.main` in the pytest process or patches git. Nothing checks what an agent actually runs:
the copied package under `.aoast/tool`, the launcher's shebang and `sys.path` line, real exit codes, real stdout/stderr, real
`git` against a real bare origin, and several processes at once. The owner asked for end-to-end tests besides unit and mutation
tests. Each later command spec (4d `search`/`recent`, 4e `edit`/`archive`/`check`) must add its scenarios here.
Rejected: a shell script outside pytest (not run by `./verify`/CI); a separate CI job (slower, same result).

## 2. `tests/test_e2e.py`

All tests run the launcher by executing `str(clone/"aoast")` directly (its shebang and `sys.path` line are part of what is
tested; the interpreter on `PATH` must be Python >= 3.12) through one helper `run_aoast(clone, *args, cwd=None)` (no stdin is ever given, so there is no `input` parameter; it would be dead code)
returning `subprocess.CompletedProcess[str]` (`capture_output=True, text=True, check=False, timeout=60, stdin=DEVNULL`, argument list; default `cwd` is `clone.parent`, so the launcher must locate itself). The environment is
`os.environ` plus the conftest isolation (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_ALLOW_PROTOCOL=file`).
A fixture `workspace(tmp_path)` builds a bare origin (`git init --bare -b main`), makes a `git init -b main` clone with that
origin, runs `[sys.executable, "-m", "aoast", "init", <dir>]` as a subprocess with `PYTHONPATH=<Path(__file__).parents[1]/"src">`
(the tree under test, never the editable venv install, so a scratch-copy mutant reaches `.aoast/tool`), commits with
`-c user.name=t -c user.email=t@t` and pushes the template, and returns origin and clone paths. Second clones use
`helpers.clone_origin`. Share code with `helpers.init_clone` by extending it (a parameter choosing the init mechanism) rather than
duplicating it; the extension stays in scope of `tests/helpers.py`.

Required scenarios, each a separate test:

1. `store` then `get`: `store "Hello" --body "World" --tag t1` exits 0, stdout starts `Stored `, `get <printed prefix>` exits 0
   and prints the title, body and tag; the origin's `main` log has the `Store ...` commit and the note file.
2. Two clones: clone A stores, clone B stores (B pulls first inside the command); afterwards `get` of A's note works in B and B's in
   A after one more command in A; `git -C origin log main` is linear (no merge commits) and holds both `Store` commits.
3. Offline: the origin directory is renamed away; `store` exits 0, stderr has BOTH `warning: could not sync with origin` and
   `warning: saved locally but not pushed`, the note exists and `get` works; the origin is renamed back; the next `store` exits 0
   with empty stderr and the origin holds both notes.
4. Conflict (only reachable through divergence, because every write command pulls first, so sequential two-clone edits always
   fast-forward): clone B, with the origin renamed away, runs `config set timezone Asia/Tokyo` (local commit, push warning);
   the origin is renamed back; clone A runs `config set timezone America/New_York`; then B runs `store X --body y`. B exits 0,
   stderr has `warning: could not sync with origin (rebase onto origin/main failed` and `warning: saved locally but not pushed`,
   `git status --porcelain` is empty, `.git/rebase-merge` does not exist, and B's `Set timezone to Asia/Tokyo` commit is in
   `git log` (the actual commit subject text is fixed by `commands`/`config` code; the test reads it from `git log`, not from a
   guess, and asserts the Tokyo value string appears). The origin still holds A's change.
5. Concurrency: eight launcher processes run `store` at once on one clone (`subprocess.Popen`, all started before any is
   waited on); every one exits 0 AND has empty stderr, `memory/` holds eight notes, every note parses (`get` of each exits 0),
   `git status --porcelain` is empty, and the origin holds eight `Store` commits.
6. Contract of failures: `get` with a malformed prefix exits 1 with `error:` on stderr and nothing on stdout; an unknown command
   exits 2; `store` with an empty title exits non-zero, writes nothing, makes no commit.
7. Launcher independence: run `get` with `cwd=clone.parent` and with `cwd=Path("/")`, same output as scenario 1's `get`.

No test may sleep to wait for a result; use process completion. Total added runtime must stay under 30 s on the dev machine
(the pytest summary line of `pytest tests/test_e2e.py -q` is the judge; expected about 5 s). Subprocess runs are not counted by coverage; that is accepted, the unit tests carry coverage.

## 3. Standing rule

`AGENTS.md` Workflow gets one line: "Every spec that adds or changes a command adds an end-to-end scenario to
`tests/test_e2e.py` that runs it through the launcher." `docs/how-this-is-built.md` Checks gets one sentence saying the
repository has end-to-end tests that drive the installed launcher against a local Git origin.

## 4. Trust boundaries

The tests create no new boundary: no network, local `file` protocol only, temp directories. Not applicable beyond that.

## 5. Out of scope

New commands, production changes, a CI job, Windows, ssh remotes, the 150 s lock timeout (unit-tested; a subprocess cannot patch it),
`upgrade`, and the Dots test (owner does it).

## 6. Acceptance

1. `env -u PYTHONPATH ./verify` exits 0 (judge: the command); the new tests are collected (`pytest tests/test_e2e.py -q` shows 7 or more tests passed).
2. Mutation check by the tester in a scratch copy: for each of (a) launcher `sys.path.insert` line removed (killed by scenario 1, because the launcher runs under system Python where the copy is the only `aoast`; the tester confirms), (b) `pull` before
   `store` removed from `cli._run_store` (killed by scenario 3, which needs both warnings), (c) `publish` removed (scenarios 1, 5), (d) the push-failure warning removed (scenario 3), (e) the lock removed (scenario 5), (f) the rebase abort removed (scenario 4), the e2e suite fails on every mutant, naming the failing test. Mutants are applied to the scratch copy's `src/` and its `.aoast/tool` is regenerated by the fixture's `init`. Restore each.
3. `rg -n "from aoast|import aoast" tests/test_e2e.py` matches nothing (the code under test stays out of process; `helpers` may import `aoast.scaffold`).
4. `pytest tests/test_e2e.py -q` summary under 30 s; rerun twice, no failure (flaky means fix, not rerun).
5. `git diff --stat` touches only the scoped files. `cs check`, `ruff` and CodeScene limits (complexity <= 8, <= 4 params) hold for the test file; no duplicated test structure (parametrize or share a helper).
