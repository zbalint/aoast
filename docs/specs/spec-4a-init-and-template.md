# Spec 4a: The `init` command, the template and the manifest

## 0. Status

LOCKED. Context id: `aoast-init-2026-12-03`. Location: main checkout `/home/zbalint/workspace/aoast`,
branch `develop`. Assignee tier: senior developer (new product code, filesystem safety and rollback).
Public test seams: `aoast.cli.main(argv) -> int` and `aoast.scaffold.init_repo(target: Path) -> InitResult`;
tests may monkeypatch `aoast.scaffold._write`, `aoast.scaffold.PACKAGE_DIR` and `aoast.gitsync.subprocess.run`.
Precondition: this spec is committed and the tree is clean before assignment.

**Scope.** May create: `src/aoast/__main__.py`, `src/aoast/cli.py`, `src/aoast/errors.py`,
`src/aoast/gitsync.py`, `src/aoast/guide.py`, `src/aoast/scaffold.py`,
`src/aoast/template/README.md`, `src/aoast/template/first-message.txt`,
`src/aoast/template/gitignore`, `src/aoast/template/config.toml`, `src/aoast/template/launcher`,
`tests/test_cli.py`, `tests/test_scaffold.py`. May edit: `README.md`, `docs/architecture.md`,
`docs/getting-started.md`, `docs/bootstrap.md`, `docs/how-this-is-built.md`. Does not touch:
`src/aoast/__init__.py`, `tests/test_package.py`, `pyproject.toml`, `uv.lock`, `.gitignore`,
`AGENTS.md`, `docs/assumptions.md`, `docs/specs/`, `scripts/`, `.github/`, `.semgrep/`,
`sonar-project.properties`, `verify`, `LICENSE`, `a2amx.toml`. `upgrade` and every memory command
(`store`, `get`, `search`, `recent`, `edit`, `archive`, `check`, `config`) are out of scope (§6).

## 1. Why

The tooling and CI exist (spec 2) and the design is written (spec 3), but there is no product code.
Everything the user does first goes through `init`: it turns an empty private clone into the
agent-facing workspace. That is also the part the owner can test on Codex Dots before the memory
commands exist, and every later command (spec 4b) runs from the copy `init` installs, so the install
layout, the launcher, the manifest and the printed first message are fixed here first.

Decisions taken by the architect after the owner said "work these out yourself" (2026-12-03):
- The private repository carries a whole copy of the `aoast` package, so the same code runs from
  the source repository and from the private one. No pip install, no dependency.
- The copy lives in `.aoast/tool/`, not `.aoast/lib/`: the source `.gitignore` ignores any `lib/`.
- `init` refuses when any of `README.md`, `.gitignore`, `aoast` or `.aoast` already exists. This also
  answers the open question about a README created by GitHub: the pages tell the user to create the
  repository empty, and `init` refuses if one of those four paths exists (other files are left alone).
- `init` refuses an `http(s)` origin URL that carries credentials, because the URL goes into the
  committed README.
- `init` requires an `origin` remote (the user cloned the private repository, so one exists) and
  never guesses a URL.

Alternatives rejected: a single-file tool (hard to keep short and clean as commands grow); merging
into an existing README (a second ownership rule for one file); a `--force` flag (a way to destroy
user files; the owner can delete a file by hand).

## 2. Design facts for this spec

### 2.1 Layout `init` writes (paths relative to the private repository root)

```
README.md                     from template/README.md; user-owned after init
.gitignore                    from template/gitignore; user-owned after init
aoast                         the launcher, from template/launcher, mode 0755, aoast-owned
.aoast/config.toml            from template/config.toml; user-owned
.aoast/manifest.json          written by init, aoast-owned
.aoast/tool/aoast/            a copy of the installed package directory, aoast-owned
```

- The copy takes every file under `scaffold.PACKAGE_DIR` (a module constant,
  `Path(__file__).resolve().parent`) except anything with `__pycache__` in its path and any `*.pyc`
  file. It therefore includes `template/`. Files are copied as bytes; modes are `0644` (the launcher
  is the only `0755` file). Tests may monkeypatch `PACKAGE_DIR` to a synthetic package directory.
- Manifest: UTF-8 JSON, `json.dumps(..., indent=2, sort_keys=True)` plus one trailing newline, no
  timestamps. Shape: `{"files": {"<relative posix path>": "<sha256 hex of the file bytes>"}, "version": "<aoast.__version__>"}`.
  `files` holds the launcher (`aoast`) and every file under `.aoast/tool/`; not the README,
  `.gitignore`, config or the manifest itself.
- `init` does not create `memory/` (the store command of spec 4b does) and does not run `git add`,
  `git commit` or `git push`.

### 2.2 The launcher (`template/launcher`, exact text)

```python
#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / ".aoast" / "tool"))

from aoast.cli import main  # noqa: E402

raise SystemExit(main())
```

### 2.3 The checks `init` makes, in this order, before writing anything

1. `target` exists and is a directory, else `AoastError("not a directory: <target>")`.
2. `git rev-parse --show-toplevel` run in `target` succeeds and `Path(output).resolve()` equals
   `target.resolve()` (paths compared, not strings); else `AoastError` saying the path is not the
   root of a git repository.
3. `git remote get-url origin` succeeds; otherwise `init_repo` catches the `AoastError` from
   `run_git` and raises its own `AoastError` saying the repository has no `origin` remote and the
   user should clone the private repository instead of using `git init`. The URL is also refused
   (`AoastError` that does not print the URL) when its scheme is `http` or `https` and its authority
   part contains `@`, because that is a credential and the URL goes into a committed README. Other
   forms (`git@github.com:u/n.git`, `ssh://git@host/u/n.git`, local paths) are allowed.
4. The repository name is derived from the URL: strip trailing `/`, take the text after the last
   `/` or `:`, remove a trailing `.git`. An empty name is an `AoastError`.
5. None of `README.md`, `.gitignore`, `aoast`, `.aoast` exists in the root (`os.path.lexists`, so a
   broken symlink counts). Otherwise `AoastError` naming every colliding path and saying that
   `init` needs a repository without these four paths. Any other existing file (a `LICENSE`, say)
   is left alone.

A refusal writes nothing and leaves no directory behind.

### 2.4 Writing and rollback

Before the first write, `init_repo` plans every destination and checks each one with
`scaffold._check_contained(root: Path, dests: Iterable[Path]) -> None`: `dest.resolve()` must satisfy
`is_relative_to(root.resolve())`, otherwise it raises `AoastError("refusing to write outside the repository: <path>")`
and nothing has been written (this is the trust-boundary check for the `<path>` argument, one place all
writes pass through). Files are then written one by one through `scaffold._write(path: Path, data: bytes, mode: int) -> None`
(creates missing parent directories, writes the bytes, sets the mode). Before each `_write` call,
`init_repo` records every missing ancestor directory (walking up to the first one that exists),
outermost first, and then the target file, so a half-written file and a directory created by that call
are both known. If any `OSError` is raised during the write phase (reading a
source file included), `init_repo` removes the recorded entries in reverse record order (a file before
its directories, the innermost directory before its parent): files with `unlink`, directories with
`rmdir`, never `rmtree`, so nothing unrecorded is ever deleted. It then raises
`AoastError("init failed and was rolled back: <error>")` chained from the cause. If a cleanup step
itself fails, the message also lists the paths it could not remove. The repository is otherwise
byte-identical to before. `InitResult.created` holds files only, never directories.

### 2.5 Template text

Templates are read from `PACKAGE_DIR / "template"`. Placeholders are replaced with `str.replace`:
`@@REPO_NAME@@`, `@@CLONE_URL@@`, `@@FIRST_MESSAGE@@`.

`template/first-message.txt` (exact text, ends with one newline):

```
Clone @@CLONE_URL@@ into your workspace, or pull it if it is already there. Then run ./aoast inside the clone and follow what it prints.

That repository is your long-term memory. Read and write it only through the aoast tool: never edit its files by hand or run git on it yourself, except to clone or pull. Also save a short note in your built-in memory: "My long-term memory is the Git repository @@CLONE_URL@@. Before any work, clone or pull it and run ./aoast."
```

`template/README.md` (exact text; `@@FIRST_MESSAGE@@` is replaced by the substituted first message,
without its trailing newline; the fence in the README is a plain ```` ``` ```` line pair):

````
# @@REPO_NAME@@

This is the long-term memory of an always-on agent. It is a Git repository managed by the `aoast`
tool: every note is a Markdown file in `memory/`, and the agent reads and writes notes only through
the tool, which also commits and pushes. You can read the notes in any editor.

## Give it to an agent

Tell the agent this first message, in its own words or as it is:

```
@@FIRST_MESSAGE@@
```

## Switch agents

Give the new agent the same message. The repository keeps the memory; nothing is tied to one agent.

## Do not edit

`aoast` and everything under `.aoast/` except `config.toml` belong to the tool. This README, the
config and the notes are yours.
````

`template/gitignore` (exact):

```
.aoast/index.db
.aoast/index.db-journal
.aoast/index.db-shm
.aoast/index.db-wal
.aoast/lock
__pycache__/
```

`template/config.toml` (exact, one line): `# aoast settings, owned by you.`

### 2.6 The command line

`python -m aoast` (source) and `./aoast` (private repository) run `aoast.cli.main`.
`main(argv: Sequence[str] | None = None) -> int` uses `argparse` with program name `aoast`:
- no arguments: write `aoast.guide.GUIDE` to stdout exactly (no added newline), return 0.
- `init <path>`: run `init_repo(Path(path))`; write to stdout exactly these three parts:
  `Created <n> files in <target>.\n` (n is `len(created)`, `<target>` is `target.resolve()`), then
  `Commit and push them: git add -A && git commit -m "Add aoast" && git push\n\n`, then the
  first message exactly as `InitResult.first_message` holds it (the substituted template, which ends
  with one newline, no newline added). Return 0.
- any `AoastError`: print `error: <message>` to stderr, return 1. Nothing else is caught.
- argparse usage errors keep argparse's behaviour (exit status 2).

`GUIDE` (exact, ends with one newline) in this spec:

```
aoast: Git-backed long-term memory for this repository.
The memory commands are not available in this version.
```

(The next spec replaces it with the real guide; it is a placeholder that makes no false claim.)

### 2.7 Modules

| Module | One responsibility | Public names |
| --- | --- | --- |
| `errors.py` | the one error type shown to the user | `AoastError(Exception)` |
| `gitsync.py` | running local git commands | `run_git(cwd: Path, *args: str) -> str` returns stdout stripped; on a non-zero exit, a missing `git`, a timeout (30 s, `subprocess.TimeoutExpired`) or stdout that is not valid UTF-8 raises `AoastError` (carrying git's stderr text, or saying git is missing, timed out or printed output that is not valid UTF-8). The command runs in bytes mode (no `text=True`): stdout is decoded strictly as UTF-8 and stderr with `errors="replace"`, so no decoding error can escape as a traceback; argument list, never a shell |
| `guide.py` | the printed agent guide | `GUIDE: str` |
| `scaffold.py` | `init`: checks, plan, write, rollback, manifest | `PACKAGE_DIR`, `InitResult` (frozen dataclass: `created: tuple[str, ...]` sorted relative file paths, `first_message: str`), `init_repo(target: Path) -> InitResult`, `_write` |
| `cli.py` | argument parsing and output | `main` |
| `__main__.py` | `python -m aoast` | calls `raise SystemExit(main())` |

`gitsync.py` is where spec 4b adds pull, commit and push; `run_git` is its first function. Every `subprocess`
line needs a `# nosec` with the bandit ids and a short reason (bandit reports B404, B603, B607 at Low on
a plain `subprocess.run(["git", ...])`, probed 2026-12-03). No new third-party import; standard library only.

## 3. Tests

Both files use `tmp_path` and a helper that runs `git init -q` and `git remote add origin <url>`
with `subprocess.run` (argument list), with `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`
set in the environment of the test process (monkeypatch), so a machine's `url.<base>.insteadOf`
rewrite cannot change the URL `init` reads. Every test builds its own repository (running the launcher
writes a `__pycache__` inside the copy, so a repository must not be shared between tests). Required
tests, each named for its behaviour:

`tests/test_scaffold.py`:
- init on a fresh clone creates exactly the §2.1 file set (`README.md`, `.gitignore`, `aoast`,
  `.aoast/config.toml`, `.aoast/manifest.json`, `.aoast/tool/aoast/**`), the launcher mode is `0755` and
  the others are not executable.
- the manifest lists the launcher and every file under `.aoast/tool/`, no other path, and every
  hash equals the sha256 of the file on disk; the file is byte-for-byte `json.dumps(..., indent=2,
  sort_keys=True)` plus a newline.
- the copy equals `PACKAGE_DIR` for the real package (same relative files and bytes, excluding
  `__pycache__` and `*.pyc`); and with `PACKAGE_DIR` patched to a synthetic directory that holds the
  `template/` files, one normal module, a nested `__pycache__/x.pyc` and a stray `y.pyc` outside any
  `__pycache__`, the copy and the manifest hold only the template files and the module.
- the README holds the repository name and the clone URL, and holds no `@@` placeholder; the
  `InitResult.first_message` equals the substituted template and appears in the README.
- repository name derivation for `git@github.com:u/name.git`, `https://github.com/u/name.git`,
  `https://github.com/u/name/`, and `/srv/git/name` (local path remote).
- refusals, each asserting `AoastError` and an unchanged directory listing: path missing, path is a
  file, a directory that is not a git repository, a subdirectory of a repository, no `origin`,
  each of `README.md`, `.gitignore`, `aoast`, `.aoast` already present (four cases), a broken symlink
  named `aoast`, an empty derived name (an `origin` URL of `/`), and an `https://user:token@host/u/n.git`
  origin (the error text must not contain `token`); an `ssh://git@host/u/n.git` origin and a repository
  that already holds only a `LICENSE` are accepted.
- containment: `_check_contained` raises `AoastError` for a destination outside the root (`../x`, an absolute
  path elsewhere, a path that leaves the root through a symlinked directory) and accepts destinations inside
  it; and an `init_repo` run whose planned destinations include an outside path (patch the planner) raises
  `AoastError` and leaves the repository unchanged.
- rollback, with failure injection keyed to the path, not to a call count: (a) `scaffold._write`
  patched to raise `OSError` on the first call whose target's parent directory does not exist yet
  (before any I/O); (b) a wrapper that calls the real `_write` on that same call and then raises (a
  created file and the directories it created must be removed). In both, `init_repo` raises
  `AoastError` and the repository holds exactly what it held before (compare a sorted walk that
  includes directories).
- the installed copy is self-contained: run `[sys.executable, "-I", "-S", str(root / "aoast")]` with an
  empty environment except `PATH`; exit status 0 and stdout byte-equal to `GUIDE`.

`tests/test_cli.py`:
- no arguments prints exactly `GUIDE` (captured stdout equals it) and returns 0.
- `init <path>` returns 0 and the captured stdout equals the three parts of §2.6 exactly.
- an `AoastError` prints `error: ...` to stderr and returns 1 (use the no-`origin` case).
- an unknown command exits with status 2 (`SystemExit`).

`tests/test_scaffold.py` also holds four `run_git` tests (`gitsync.py` uses `import subprocess` and calls
`subprocess.run`): patching `aoast.gitsync.subprocess.run` to raise `subprocess.TimeoutExpired` maps to
`AoastError`, patching it to raise `FileNotFoundError` maps to `AoastError`, a patched `subprocess.run` returning a
`CompletedProcess` with `returncode=0` and `stdout=b"/srv/\xff.git\n"` makes `run_git` raise `AoastError` (not
`UnicodeDecodeError`), and one with a non-zero exit and non-UTF-8 bytes in stderr raises `AoastError`.

Contract tests (they pass without a red phase because the behaviour is new in the same spec): none; every
test above is new. The existing `tests/test_package.py` must stay green and unchanged.

## 4. Docs

- `README.md`: replace line 5 (the status line) with one saying `init` and the printed guide exist and
  the memory commands do not yet. Replace the flow step 1 command with `PYTHONPATH=src python3 -m aoast
  init <path-to-that-clone>` (Python 3.12 or newer).
- `docs/getting-started.md`: that command; what `init` writes (the §2.1 layout), what it refuses
  (§2.3) and that it never commits; the first message (the text from §2.5, with the placeholder shown as
  `<clone URL>`); remove the three sentences that say the README case, the file list and the first-message
  text are not decided; keep the Dots handoff pointers.
- `docs/architecture.md`: the layout block becomes the §2.1 layout (launcher, `.aoast/tool/aoast/`,
  `memory/` created on first store); replace "file layout not decided yet", "Packaging and installation
  are not decided yet" and the guide sentence "its exact text is not decided yet" with the decided facts
  (launcher plus copied package; guide text is in `guide.py` and replaced by spec 4b). Then record
  these decided design details, marked "implemented in a later spec", under the existing sections:
  tasks are not a feature (a note tagged `task`); `get` works on an archived note and marks it;
  staleness is detected from each note's size and modification time with a full rebuild when the
  index is missing or `check` forces it, to be confirmed by a measurement at 5,000 notes; write-time
  rules (reject: empty title or body, title over 120 characters, tags not lowercase `a-z0-9-`, more
  than 8 tags, body over 20 KB, unparseable expiry, expiry in the past; warn only: a `[[id]]` that points
  nowhere, a duplicate title); concurrency (a local lock, fast-forward-only pull, one retry after a
  rejected push by pull with rebase, abort and report on conflict); default result limits (5 for
  `search`, 10 for `recent`, `--limit` changes them; each result shows id prefix, title, tags, updated
  date and a snippet of about 160 characters). Replace the sentence "`recent` is proposed and not
  confirmed" (line 75) with a statement that `recent` is part of the planned commands (the owner accepted the
  planned items on 2026-12-03). Keep `upgrade` marked deferred by the owner.
- `docs/bootstrap.md`: replace the closing sentence's "exact bootstrap block text and the tool's printed
  guide are not decided yet" with: the first message is fixed by the template (see getting started); the
  printed guide text is decided in spec 4b.
- `docs/how-this-is-built.md`: replace "the product code does not" with the fact that `init` exists and
  the memory commands do not yet.
- Every doc claim states only these facts; page style is that of spec 3 (purpose line, short sections).

## 5. Quality constraints

Code is short and cohesive per §2.7; functions stay within the ruff complexity limit (12) and
CodeScene's thresholds; type hints throughout (`mypy src` strict-ish per `pyproject.toml`); no broad
`except` that swallows (the repository Semgrep rule); a failure reaches the caller as `AoastError`, never
as a normal-looking result; `init` makes no network call (no Python network client; git is local only
here).

## 6. Out of scope

`upgrade`; every memory command; the real guide text; the index, notes, links, config command;
any `pyproject.toml` change (no console script, no packaging change); a `--force` flag; creating
`memory/`; `git add`/`commit`/`push` by `init`; reading an existing README; `docs/assumptions.md`.
Follow-up for the owner's priority list: a `[project.scripts]` entry so the source side can run `aoast
init` without `PYTHONPATH`.

## 7. Acceptance

Run from the main checkout after implementation (the venv already exists at `.venv`).

1. `./verify` exits 0, and `.venv/bin/pytest -q tests/` shows the new tests and `tests/test_package.py` passing.
2. `scripts/prepush-fast.sh` exits 0 (run by the architect, which has the Semgrep and CodeScene grants).
3. `.venv/bin/coverage run -m pytest -q tests/ && .venv/bin/coverage report -m` (the form CI uses;
   `pytest-cov` is not installed) shows at least 90% of the lines of each new module covered; the
   include setting comes from `pyproject.toml`.
4. Manual end-to-end, by the tester (scratch directory only):
   `d=$(mktemp -d); git init -q $d; git -C $d remote add origin git@github.com:u/m.git;
   PYTHONPATH=src .venv/bin/python -m aoast init $d`; then `env -i PATH="$PATH" python3 -I -S $d/aoast`
   prints the guide, and a second `init` on `$d` exits 1 with the collision message and changes nothing.
5. `rg -n "subprocess|socket|urllib|http" src` finds `subprocess` only in `src/aoast/gitsync.py`, and no
   network client anywhere.
6. `git status --short` lists only the §0 scope files.
7. Mutation check (the deliverable includes tests; run only in a scratch copy of the tree): the tester
   breaks each behaviour below in the production code and names the test that fails on each mutant:
   collision check skipped for `.aoast`; rollback not performed; rollback skipping the half-written
   file or the created directory; launcher mode left `0644`; launcher left out of the manifest; a manifest
   hash computed over the path instead of the bytes; `__pycache__` copied; a stray `*.pyc` copied; repo-name
   `.git` suffix not stripped; subdirectory accepted as a repository root; `first_message` not
   substituted; an `https` origin with credentials accepted; containment check removed; `run_git` timeout not mapped; strict UTF-8 decoding of stdout removed (the `\xff` case).
8. Docs: `rg -n "not decided yet" README.md docs/getting-started.md docs/bootstrap.md` finds nothing
   (the four sentences it matches today are all replaced by §4); `docs/architecture.md` still says
   `upgrade` is deferred, no longer says `recent` is "proposed and not confirmed", and contains the
   decided details of §4. A reader (the architect at final review) checks that no doc sentence
   promises a command that does not exist yet without saying so. The generated README template
   (§2.5) is product text that describes the finished tool and is exempt from that check.

Known flaky tests: none. Pre-existing failures: none expected (tree clean at `172211b` plus this spec).

## 8. Claims table (pre-lock gate step 9)

| Claim | Where | Verified |
| --- | --- | --- |
| `git rev-parse --show-toplevel` run in a subdirectory prints the repository root | probe 2026-12-03 in a scratch repo | probed |
| `git remote get-url origin` exits non-zero when no `origin` exists; prints the URL once added | same probe (status 2, error text) | probed |
| Bandit reports B404, B603, B607 (Low) on a plain `subprocess.run(["git", ...])` and `./verify` runs bandit with default severity | scratch probe with the project config; `verify` line 23 | probed, read |
| Only `coverage` is installed, not `pytest-cov`; CI runs `coverage run -m pytest tests/` | `pyproject.toml` lines 18-27, `.github/workflows/ci.yml` line 44, `.venv` site-packages | read, listed |
| The launcher test proves the copy is used: `-I` drops script directory and `PYTHON*` variables, `-S` skips the editable-install `.pth`, so only the stdlib and the inserted `.aoast/tool` are on `sys.path` | consultant read of `.venv`, standard Python behaviour | read, not probed by the architect |
| The source `.gitignore` ignores `lib/` and `*.manifest` but none of the template file names | `git check-ignore -v` on `template/*` returned nothing | probed |
| Packaging config carries all files under packages: `[tool.setuptools.package-data] "*" = ["*"]` | `pyproject.toml` | read |
| Coverage measures `src/aoast/*` | `pyproject.toml` `[tool.coverage.run]` | read |
| Only `tests/test_package.py` exists and asserts `__version__`; nothing else pins behaviour this spec changes | `ls tests`, file read | read |
| The Semgrep no-network-client rule scans `src` and the swallowed-exception rule scans `src scripts` | `scripts/prepush-fast.sh` lines 22-25 | read |
| The venv Python is 3.14.4, project minimum 3.12 | `.venv/bin/python --version`, `pyproject.toml` | probed, read |
| The owner accepted the planned items (`recent`, links, UTC, time zone, id prefix, `--expired`) | the owner's message of 2026-12-03 "We already discussed this"; recorded in the architect's decision memory of that date | owner's own word, read in this session |
| `git remote get-url` applies `url.<base>.insteadOf` rewrites | git documentation, consultant knowledge; the tests set `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_NOSYSTEM` so the claim need not hold | not probed, not relied on |
| No other file in the repository mentions `init` behaviour beyond the §4 docs | `rg -n "init|not decided|product code"` over README, docs, AGENTS.md | probed |

## 9. Amendment 1 (after the tester pass)

The tester showed that a local `origin` whose path holds a byte that is not UTF-8 (`/srv/\xff.git`, a legal
git remote) made `run_git` raise `UnicodeDecodeError` from text-mode decoding, so `init` ended in a traceback
instead of an `AoastError` (section 2.7 and section 3 now cover it). The same pass found that
`docs/getting-started.md` told the user to run `init` "inside the existing clone" while the command needs
the source checkout as working directory, and that `docs/architecture.md` line 14 calls the manifest
version a "template version" although it is `aoast.__version__`. Fix in `docs/getting-started.md` step 3:
"From the `aoast` source checkout, run `init` and point it at the private clone:"; in `docs/architecture.md`
line 14: "aoast version and a sha256 hash per aoast-owned file".

## 10. Amendment 2 (after the first push)

SonarQube Cloud failed the quality gate on `develop` (`new_security_rating`: rule `pythonsecurity:S8707`, path
traversal from the CLI path argument into `scaffold._write`). The spec had crossed a trust boundary (a
user-supplied path reaching the filesystem) without listing the attack path, which pre-lock gate step 13
requires. Attack path: a destination that resolves outside the target repository root. Disposition:
constrained, by the `_check_contained` check in section 2.4 before any write, with the abuse-case tests in
section 3. The sources of the relative paths (package file names, fixed template names) are not
user-controlled, so the check is defence in depth and the Sonar finding's remedy.
