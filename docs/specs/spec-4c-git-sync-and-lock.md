# Spec 4c: Git sync and the lock

## 0. Status

LOCKED (amendment 1: publish refuses an unsafe path or commit message, Sonar S8705). Context id: `aoast-sync-2026-12-03`. Location: main checkout `/home/zbalint/workspace/aoast`,
branch `develop`. Assignee tier: senior developer (new product code that runs git against a remote, file
locking, failure handling). Public test seams: `aoast.cli.main(argv: Sequence[str] | None = None, *, root: Path | None = None) -> int`,
`aoast.sync.pull(root) -> str | None`, `aoast.sync.publish(root, rel_paths, message) -> str | None`,
`aoast.lock.hold(root)` and the module constants `aoast.lock.LOCK_TIMEOUT_SECONDS` and `aoast.lock.LOCK_POLL_SECONDS`
(tests monkeypatch them as module attributes). Precondition: this spec is committed and the tree is clean before
assignment.

**Scope.** May create: `src/aoast/sync.py`, `src/aoast/lock.py`, `tests/test_sync.py`, `tests/test_lock.py`,
`tests/test_cli_sync.py`. May edit: `src/aoast/cli.py`, `src/aoast/gitsync.py` (the child environment and stdin only, section 2.6),
`src/aoast/guide.py`, `tests/helpers.py`, `tests/conftest.py`, `tests/test_commands.py` (only where a test needs the new
`init_clone`), `README.md`, `docs/architecture.md`, `docs/getting-started.md`, `docs/how-this-is-built.md`. Does not touch:
`src/aoast/{commands,config,notes,repo,timeutil,scaffold,errors}.py`, `src/aoast/template/`, `pyproject.toml`, `uv.lock`,
`AGENTS.md`, `docs/assumptions.md`, `docs/bootstrap.md`, `docs/specs/`, `scripts/`, `.github/`, `.semgrep/`,
`sonar-project.properties`, `verify`, `tests/test_cli.py`, `tests/test_scaffold.py`, `tests/test_notes.py`,
`tests/test_repo.py`, `tests/test_config.py`, and every command not named here (`search`, `recent`, `edit`, `archive`,
`check`, `upgrade`).

## 1. Why

Spec 4b ships `store`, `get` and `config` on local files: a note exists only in `memory/` until the user commits it by
hand. The design says the tool owns git for memory: it pulls before it reads or writes and commits and pushes every write,
so a wiped VM or a second always-on agent loses nothing and sees the other's notes. This spec adds that, plus the lock that
keeps two commands in one repository from interleaving.

Decisions taken in conversation with the owner (2026-12-03):
- Every memory command that reads or writes (`store`, `get`, `config set`) first syncs with `origin`: fetch, then
  fast-forward when behind, or rebase when diverged, and on a conflict abort the rebase and report; a plain `config` read
  (a local file) and the guide and `init` do not sync.
- A sync that fails never blocks the command: a read degrades to local data with a loud warning, a write still saves and
  commits locally. Failing silently or failing the command are both wrong for an always-on agent that may be offline.
- A write commits locally always, then pushes. A failed push prints `warning: saved locally but not pushed (<reason>)`, exits
  0, and the next write pushes every unpushed commit (`git push origin HEAD`, which needs no configured upstream).
- The lock is an exclusive `flock` taken for the whole command (the owner's first idea was a file `.aoast/lock`; the architect moved it onto the
  `.aoast` directory itself, see below).

Decisions taken by the architect: the commit takes only the paths the command wrote (the user's other staged files are never
committed); the author falls back to a fixed identity only when git has none; git never prompts (`GIT_TERMINAL_PROMPT=0`),
because an agent has no terminal; text that git or a remote server returned is sanitized before it reaches the agent (a
server's `remote:` lines can hold control characters); a read does not push (read-only stays read-only), so an unpushed note
waits for the next write.

The lock sits on the `.aoast` directory descriptor, not on a file inside it: a pull replaces an ignored untracked file when a remote
tracks one at that path (probed: the inode changed under a held `flock`, so a waiting command then locked the new file and the two
interleaved), but it cannot swap the `.aoast` directory. It also needs no file, no `O_CREAT`, and no symbolic-link case for a lock file.

Alternatives rejected: a lock file `.aoast/lock` checked by inode after locking (a pull during the hold swaps it anyway); a `git pull` call (its merge-or-rebase behavior depends on user configuration; explicit steps are
testable); pushing from `get` (a read that writes to a remote); `git stash`/`--autostash` to sync with local edits (it
touches the user's work; a dirty tree gets a warning instead); a background daemon (more moving parts; the design is one
short-lived command); a lock held only around the write (a pull during another command's write would corrupt it).

## 2. Design facts for this spec

### 2.1 Modules

| Module | One responsibility | Public names |
| --- | --- | --- |
| `lock.py` | one command at a time per repository (a lock on the `.aoast` directory) | `LOCK_TIMEOUT_SECONDS`, `LOCK_POLL_SECONDS`, `hold` |
| `sync.py` | pulling from and publishing to `origin` | `pull`, `publish`, `clean_reason` |
| `cli.py` | arguments, streams, exit codes, and the order of lock, pull, command, publish | `main` |

`sync.py` returns a warning string or `None`; it never prints and never raises for a git or network failure (those become the
warning). `cli.py` alone writes the standard streams. Git runs only through `gitsync.run_git` (argument lists, no shell).

### 2.2 The lock (`aoast.lock.hold(root: Path)`)

A context manager. It opens the directory `<root>/.aoast` with `os.open(..., O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` (a symbolic link in
place of `.aoast` is refused) and takes `fcntl.flock(fd, LOCK_EX | LOCK_NB)` on that descriptor, retrying every `LOCK_POLL_SECONDS`
(0.05) until `LOCK_TIMEOUT_SECONDS` (150.0: a command that is offline or slow can hold the lock for several git calls of up to 30
seconds each, for example fetch, push, fetch, push) has passed, reading both constants at call time. On timeout it raises
`AoastError("another aoast command is running in this repository; try again in a moment")`. A failure to open the directory (missing,
a symbolic link, permissions) is an `AoastError` naming the path. The descriptor is closed (the lock released) on exit, including when
the body raises. No file is created. The `.aoast/lock` line that `init` puts in the generated `.gitignore` stays (it is user-owned and
harmless; a later spec may drop it). `fcntl` exists on Linux and macOS only: leave an inline `shortcut:` comment (Windows is not
supported; the first target is Linux; add `msvcrt.locking` if Windows becomes a target).

### 2.3 Pulling (`aoast.sync.pull(root: Path) -> str | None`)

All git calls use `cwd=root` through `run_git`. Steps; each failure returns the warning and stops:
1. `branch = git symbolic-ref --short -q HEAD`; its failure (exit 1, a detached `HEAD`) is a failure with the fixed reason
   `detached HEAD`. This call works on an unborn branch (a fresh clone of an empty remote, before the first commit), so
   the first `store` there syncs silently: fetch succeeds, no remote branch exists, step 3 returns `None`.
2. `git fetch origin`.
3. The remote branch is `refs/remotes/origin/<branch>` (always written fully qualified). If
   `git for-each-ref --format=%(refname) refs/remotes/origin/<branch>` does not print exactly that ref, there is nothing to
   merge: return `None` (the first push creates the branch).
4. `behind = int(git rev-list --count HEAD..<remote ref>)`; `0` returns `None`. `ahead = int(git rev-list --count
   <remote ref>..HEAD)`.
5. `ahead == 0`: `git merge --ff-only <remote ref>`; otherwise `git <identity args> rebase <remote ref>` (a rebase creates
   commits, so it needs a committer identity exactly as `commit` does: without one it exits 128 and leaves `.git/rebase-merge`;
   probed) and, if the rebase fails, `git rebase --abort` (a failure of the abort is appended to the reason). The reason of a
   failed rebase is `rebase onto origin/<branch> failed: ` followed by `clean_reason` of git's error text (on a conflict git prints
   the `CONFLICT` line on standard output, which `run_git` does not return, so the reason is not promised to name the file).
   Step 4 and 5 live in one helper (`_merge_remote`) so `pull` stays small; the identity arguments come from one shared
   helper (`_identity_args(root) -> list[str]`: empty when `git config user.email` succeeds with a non-empty value, else
   `["-c", "user.name=aoast", "-c", "user.email=aoast@localhost"]`) that `publish` uses too.
6. Return `None` on success.

The warning text is exactly `warning: could not sync with origin (<reason>); using local data`, where `<reason>` is
`clean_reason` of the failing step's error text. A dirty tracked file makes `git rebase` refuse (`cannot rebase: You have
unstaged changes`): that is a warning, the user's file is left alone. `git merge --ff-only` needs no clean tree when the
changes do not touch the user's edits; a refusal is a warning.

### 2.4 Publishing (`aoast.sync.publish(root: Path, rel_paths: Sequence[str], message: str) -> str | None`)

`rel_paths` are repository-relative paths the command just wrote. Steps; the first failure is the reason:
0. Refuse unsafe input before any git call: every path must `re.fullmatch` one or more `/`-separated components, each `\.?[A-Za-z0-9_][A-Za-z0-9_.-]*` (so `..`, a leading `-` or `/` never match) and the message must
   `re.fullmatch` `[A-Za-z][^\x00-\x1f\x7f]*`; otherwise return `warning: saved locally but not pushed (commit: refusing an
   unsafe path or commit message)` and run no git command. (Sonar rule S8705 flags tool arguments that reach `subprocess`
   unvalidated; the real callers always pass `memory/<id>.md`, `.aoast/config.toml`, `Store ...` and `Set ...`, so the guard never
   fires in normal use; it is the one place every commit argument is checked.)
1. `git add -- <rel_paths>`.
2. If `git status --porcelain -- <rel_paths>` prints nothing (the write changed nothing), skip the commit; otherwise
   `git <identity args> commit -m <message> -- <rel_paths>` (a pathspec commit: other staged files stay staged and
   uncommitted; probed). `<identity args>` is the shared `_identity_args(root)` of 2.3.
3. `git push origin HEAD`. If it fails: call `pull(root)`; when that returns a warning, return the push failure's warning;
   otherwise `git push origin HEAD` once more; its failure is the reason. (One retry only; the architecture states it.)
   Steps 1-2 are one helper (`_commit`) and step 3 another (`_push_with_retry`), so `publish` stays small.
4. Return `None` on success.

The warning text is exactly `warning: saved locally but not pushed (<reason>)`, with `<reason>` `clean_reason(<step
name>: <error text>)` where the step name is `add`, `commit`, or `push`.

`clean_reason(text: str) -> str`: replaces every character whose `unicodedata.category` is `Cc`, `Zl` or `Zp` with a space,
collapses runs of spaces, strips, and cuts to at most 300 characters (adding `...` when cut).

### 2.5 The command flow in `cli.py`

`store`, `get` and `config set` run as: take the lock, `pull`, the command, then for `store` and `config set` `publish`,
and release the lock. `config` with no subcommand, no arguments (the guide) and `init` take no lock and call neither `sync.pull` nor `sync.publish`
(`init` still runs its own local git queries from spec 4a). Each command has its own small function in `cli.py` (the
dispatcher stays under the complexity limit).
- `store`: standard error one pull warning line (if any); standard output `Stored <short id>: <title>`; standard error the
  link warnings of spec 4b; standard error one publish warning line (if any); standard output `Next: ./aoast get <short id>`.
  `publish(root, [f"memory/{note.id}.md"], f"Store {short id}: {title}")`.
- `get`: standard error one pull warning line (if any), then the note text on standard output.
- `config set <key> <value>`: standard error the pull warning (if any), standard output `Set <key> to <value>`, standard
  error the publish warning (if any); `publish(root, [".aoast/config.toml"], f"Set {key} to {value}")`.
- A sync or push problem never changes the exit status (0); an `AoastError` from the command or the lock is exit 1 as before.
  The pull happens before validation, so a `store` that fails validation has still pulled, and writes nothing.

### 2.6 `gitsync.run_git` environment

`gitsync._exec_git` passes `env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}` and `stdin=subprocess.DEVNULL` to `subprocess.run`, so no git
command waits for a credential prompt on a terminal or on an inherited stdin. (ssh reads its own passphrase and host-key prompts from
`/dev/tty`; an agent has none, and the 30-second `GIT_TIMEOUT_SECONDS` bounds the rest. `GIT_SSH_COMMAND` is deliberately not set: it
would override the user's `core.sshCommand`.) No other change to `gitsync.py`; the existing tests that
patch `gitsync.subprocess.run` keep passing (the keyword is accepted by their stand-ins; check).

### 2.7 Tests must not touch the network

The existing `init_clone` helper gives the clone a fake ssh origin (`git@github.com:u/demo.git`), and now every `store` and
`get` fetches. `tests/helpers.py` changes `init_clone(path)` to create an empty bare repository next to the clone
(`<path>.origin.git`, `git init --bare -b main`), use its path as `origin`, run `init_repo`, then commit the template with
`-c user.name=t -c user.email=t@t` and push it (`git push origin HEAD`, the clone's branch is `main`: `git init -b main`
or `git branch -M main` before the first commit), mirroring the flow the 4a first message tells the user; `make_repo` keeps its
signature and its default branch. Without this seed a second clone would have no `.aoast/` and its fast-forward would collide with
untracked template files. `tests/conftest.py` also sets
`GIT_ALLOW_PROTOCOL=file` for every test, so any accidental ssh or https remote fails at once instead of reaching the
network. A second helper `clone_origin(origin: Path, dest: Path) -> Path` clones that bare repository (`git clone`, then `git checkout main`) for the
two-clone tests (no identity is set by it: the identity fallback of 2.3 is what tests rely on, and a test of a configured identity
sets it with `git config --local`).

### 2.8 The guide (`guide.GUIDE`, exact text, ends with one newline)

Replace the last line of spec 4b's guide (`Search, edit and archive are not available in this version.`) with the last three lines below; the two lines before them are unchanged:

```
Notes are Markdown files in memory/. Link a note to another with [[<id>]] in the body.
Add --expiry <YYYY-MM-DD> to a note that is true only for a while (needs the time zone set).
store, get and config set sync with the remote by themselves: never run git for memory yourself.
The line "warning: saved locally but not pushed" means a note is saved but not pushed yet; the next store or config set pushes it.
Search, edit and archive are not available in this version.
```

(The commands block above is unchanged from spec 4b.)

## 3. Trust boundary (pre-lock gate step 13)

Text and files now arrive from a remote (a compromised or misconfigured `origin`, another agent's pushes) and from git's own
output. Attack paths and dispositions; each abuse-case test asserts the specific warning or message:

| Path | Disposition | Abuse-case test |
| --- | --- | --- |
| Server or git text with control characters or escape sequences reaching the agent's terminal | Constrained: `clean_reason` removes `Cc`/`Zl`/`Zp`, collapses spaces, caps length | `clean_reason` of text with ESC, NUL, `\r`, U+2028, U+2029 and a 1,000-character line: no such character, at most 300 characters; a `pull` failure whose stderr holds ESC (patched `run_git`): the warning has none |
| A pull that makes a note a symbolic link, a directory or a corrupt file | Constrained by spec 4b (`list_note_ids` ignores, `load_note` refuses); not repeated here | existing 4b tests; `get` of a pulled symlinked note prints `no note starts with` (test with two clones) |
| A hostile history that conflicts with a local commit | Constrained: the rebase is aborted, the tree left as before | two clones editing `.aoast/config.toml` differently: warning contains the conflict, `git status` clean, no `.git/rebase-merge`, local commit still present |
| A hook or alias run by git on the pulled data | Constrained: hooks and aliases live in `.git/` and config, never in pulled commits; the tool adds no alias and no `-c` other than the two fixed identity values | acceptance review of the `run_git` calls: only fixed argument lists and branch names from `git symbolic-ref` |
| A branch name or commit message steering a git option | Removed: refs are always fully qualified (`refs/remotes/origin/<branch>`), the message is the value of `-m`, paths follow `--` | a title beginning with `-` or `--amend` stores and commits with that exact subject |
| A credential or passphrase prompt hanging the command | Constrained: `GIT_TERMINAL_PROMPT=0` and `stdin=DEVNULL` for git's own prompts; ssh's `/dev/tty` prompts are bounded by the 30-second timeout | `run_git` passes the variable and `stdin=DEVNULL` (patched `subprocess.run` captures both); a fetch from a path that does not exist fails fast |
| `.aoast` as a symbolic link to somewhere else, or a remote that tracks a file at `.aoast/lock` (replacing the lock file under a held lock) | Removed for the replacement case (the lock is on the directory, not on a file a pull can swap); constrained for the link (`O_DIRECTORY\|O_NOFOLLOW`) | a symlinked `.aoast`: `AoastError` naming the path, nothing created or changed in the target; a tracked `.aoast/lock` file arriving by pull (a clone pulls it with `git add -f` in the other clone) while the lock is held: a second `hold` still times out; no `lock` file is created by `hold` |
| Two commands interleaving a pull and a write | Constrained: one lock for the whole command, bounded wait | a held lock: `store` exits 1 with the lock message, nothing written; released after the body raises |
| Unbounded git output or pull size | Constrained for output text (`clean_reason`); the data size is the remote's, bounded by `git` and the 30-second `run_git` timeout | `GIT_TIMEOUT_SECONDS` exists (spec 4a test); no new bound added |

## 4. Tests

Tests use real local git: a bare origin in `tmp_path`, clones through the helpers of 2.7, offline simulated with
`git remote set-url origin <missing path>`. The `pull` tests for "no remote branch" and "unborn branch with an empty origin" build their clone with `make_repo(path, origin=str(bare))` on
an unseeded bare repository (`init_clone` always seeds `main`); the `publish` success test (`git push origin HEAD` with no upstream, so
the mutant that drops `origin HEAD` for a bare `git push` fails) runs in an `init_clone` clone, which has no upstream, while a
`clone_origin` clone has one. Required tests, named for behavior:

`tests/test_lock.py`: `hold` acquires and releases (a second descriptor on the same directory in the same process conflicts: probed); a
second `hold` while the first is held raises the exact lock message after the patched timeout (patch `LOCK_TIMEOUT_SECONDS` to 0.2 and
`LOCK_POLL_SECONDS` to 0.01); the lock is free again after the body raised; a symbolic link at `.aoast` is refused with the path in the
message and nothing is created or changed in the target; a missing `.aoast` directory is an `AoastError`; `hold` creates no file in
`.aoast`; a tracked-style regular file written at `.aoast/lock` (and replaced by a new inode, as a pull would) while the lock is held does not
let a second `hold` in.

`tests/test_sync.py`: `pull` returns `None` and changes nothing for: no remote branch, already up to date, local ahead only (this test leaves a dirty tracked file so that an extra rebase would refuse and warn);
fast-forwards when behind (file present); rebases when diverged without conflict (both commits present, linear history); conflict:
returns the exact warning prefix, the tree is clean, `.git/rebase-merge` and `.git/rebase-apply` absent, `HEAD` is the pre-pull
commit; a dirty tracked file on a diverged branch (rebase refuses) and one a fast-forward would overwrite: warning and the file's content unchanged; with `git config merge.ff false` a behind-only pull still leaves linear history (no merge commit); detached `HEAD`: warning with `detached HEAD`; offline: warning
with the exact text and a reason; an unborn branch with an empty origin: `None` (no warning); an unborn branch whose origin already has the branch: a warning, not an exception; the warning never holds a control character. `publish`:
commits only the given paths (another staged file stays staged, uncommitted: `git status --short` shows it); the message is the commit
subject, including a subject starting with `-`; no identity configured: the author is `aoast <aoast@localhost>`; a configured identity
is kept; an unchanged path makes no new commit yet still pushes; success leaves origin at `HEAD`; a rejected push (the other clone
pushed first) is retried after a pull and succeeds, with no identity configured (the rebase takes the fallback identity); an origin `pre-receive` hook that always rejects and logs each attempt gets exactly two push attempts and a warning; offline: the warning has the exact text with `push`, the commit exists locally,
and the next successful `publish` pushes both commits (`git rev-list origin/<branch>..HEAD` count is 0 after); a failed `add` or
`commit` reports its step name; `clean_reason` cases of section 3 (ESC, NUL, `\r`, U+2028, U+2029), and the cut marker `...` only when cut; a failed rebase reason starts with `rebase onto origin/<branch> failed`.

`tests/test_cli_sync.py` (through `cli.main(argv, root=clone)`; the stream-order tests patch `sys.stdout` and `sys.stderr` to one shared `io.StringIO` and assert its whole text, since `capsys` keeps the streams apart; other tests use `capsys`): `store` prints the lines of 2.5 in order, origin
holds the new commit with subject `Store <short id>: <title>`; a second clone's `get` of the printed short id after its own pull shows the
note; `store` offline: exit 0, `Stored`, the push warning on standard error before `Next`, the note exists, the commit exists; `get`
offline: exit 0, the pull warning on standard error then the note text; `config set` pulls, commits `.aoast/config.toml` with subject
`Set timezone to Europe/Budapest`, pushes; `config` with no subcommand, `init` and the guide call neither `sync.pull`, `sync.publish` nor `lock.hold` (patch the three to raise: no error); `get` with an unpushed local commit and an online origin leaves origin's ref unchanged (a read never pushes); `store` leaves an unrelated untracked file and an unrelated staged file out of its commit; `store -- --amend` (a title beginning with a dash, through argparse's `--`) commits with that exact subject; a second clone's `get` of a note that arrived as a symbolic link by pull prints `no note starts with`; a `store` that fails validation exits 1 and makes no commit; a held lock makes `store`, `get` and `config set` exit 1
with the lock message and write nothing (these tests patch `aoast.lock.LOCK_TIMEOUT_SECONDS` to a small value too; unpatched they would wait 150 s); `run_git` passes `GIT_TERMINAL_PROMPT=0` in the child environment and `stdin=subprocess.DEVNULL` (patch
`gitsync.subprocess.run` and read the `env` and `stdin` keywords).

Contract tests (they pass on the old code without a red phase): the existing 4b tests that go through `cli.main` still pass after
`init_clone` changes (they now sync with a local bare origin); none are rewritten except where they assert standard error empty
and now also see no warning. Known flaky tests: none; each test builds its own repositories.

## 5. Docs

- `README.md`: the status line says `init`, `store`, `get`, `config` and git sync exist; `search`, `recent`, `edit`, `archive` and
  `check` do not yet.
- `docs/architecture.md`: the sync paragraph (lines 75-81; keep its write-time-rules sentences) states the implemented behavior in the present tense, replacing
  the sentence that says the pull is fast-forward-only (fetch, fast-forward when only behind, rebase on any divergence, abort and report on conflict; a read degrades with a warning; a write commits locally then pushes; a failed push warns and the
  next write retries; the lock on the `.aoast` directory; the retry rule: one pull then one push); the line that lists what exists (lines
  83-85) drops git sync from the missing list. Facts only, no promise for commands that do not exist.
- `docs/getting-started.md`: in "First steps" add two sentences: commands sync with the remote by themselves and never need raw git, and
  what a `warning: saved locally but not pushed` line means and that the next `store` or `config set` pushes it.
- `docs/how-this-is-built.md`: the sentence that lists what exists names sync and the lock (and `search`, `recent`, `edit`, `archive` and
  `check` still missing).

## 6. Out of scope

The index, `search`, `recent`, duplicate-title warning, backlinks (4d); `edit`, `archive`, `check` (4e); `upgrade`; a count of unpushed
commits shown by `get`; pushing from a read; Windows file locking; the Dots test; any change to the template, to `notes.py`, `repo.py`,
`commands.py`, `config.py`, `timeutil.py` or `scaffold.py`; ignoring a crash-orphaned `.<name>.tmp` in git (a note write leaves one only
after a crash; `git add` is limited to the written paths, so it is never committed by the tool, but a user's `git add -A` would; fix in
spec 4e's `check` or by a `.gitignore` line then).

## 7. Acceptance

1. `./verify` exits 0 with `PYTHONPATH` unset (or set to this checkout's `src`).
2. `.venv/bin/coverage run -m pytest -q tests/ && .venv/bin/coverage report -m` shows `sync.py` and `lock.py` at least 90% covered.
3. `scripts/prepush-fast.sh` exits 0 after the architect commits (CodeScene compares commits only). The developer checks complexity with
   `cs check src/aoast/sync.py src/aoast/lock.py src/aoast/cli.py` (score 10, no warnings) and
   `ruff check --select C901 --config 'lint.mccabe.max-complexity=6' src` (ruff's mccabe count is the stricter local proxy: a one-function
   `pull` or `publish` would exceed 6, hence the helpers of 2.3 and 2.4) before reporting.
4. End to end by the tester in a scratch directory with a bare origin and two clones initialised as in spec 4a (run through the installed
   launcher, `env -i PATH="$PATH" python3 -I -S <clone>/aoast ...`, an identity set only locally): `store` in A pushes; `get` in B pulls it;
   B and A both `store` (B pulls A's note first); offline (origin path moved away): `store` exits 0 with the push warning, `get` exits 0 with
   the pull warning; origin restored: the next `store` pushes the earlier note too; conflict: B offline `config set timezone Europe/Berlin`
   (local commit, push failed), A `config set timezone Europe/Budapest` pushed, origin restored for B, B `get` prints the conflict warning, `git status` in B is
   clean with no rebase directory; a held lock (another process holding `flock` on the `.aoast` directory descriptor; the launcher run waits the full 150 s, so the tester may patch the constant in a scratch copy for this one step) makes `store` exit 1; the user's
   unrelated staged file stays staged after a `store`.
5. `rg -n "subprocess|socket|urllib|http" src` finds `subprocess` only in `src/aoast/gitsync.py` and `http` only in the credential check of
   `scaffold.py`; `rg -n "run_git|subprocess" src/aoast/sync.py src/aoast/lock.py src/aoast/cli.py` shows `sync.py` calls `run_git` and the
   other two never call `subprocess`.
6. `git status --short` lists only the section 0 scope files.
7. Mutation check (scratch copy only; the tester names the failing test of each): pull `merge --ff-only` replaced by `merge` (killed under `merge.ff false`); rebase not
   aborted on failure; rebase without the identity arguments; fetch skipped; remote-branch-missing case treated as an error; `behind == 0` not short-circuiting (an extra rebase);
   commit without the pathspec (`git commit -a`); identity fallback always applied; identity fallback never applied; commit
   skipped check removed (an empty commit attempted); push retry removed; push retried more than once; pull before retry removed; `HEAD`
   replaced by a branch with upstream requirement; `clean_reason` not removing a control class (each of `Cc`, `Zl`, `Zp`); `clean_reason` not
   cutting at 300; the pull warning exit status changed to 1; a read pushing; `.aoast` opened without `O_NOFOLLOW`; the lock moved onto a file inside `.aoast`; lock never released on exception (descriptor not closed);
   lock timeout ignored (waits forever; the tester runs the lock tests under a command timeout so the mutant fails by timeout); `GIT_TERMINAL_PROMPT` or `stdin=DEVNULL` removed; publish for `store` using `git add
   -A`; the `Next:` line printed before the push warning (killed by the shared-stream test).
8. Docs: `rg -n -e 'spec 4c' -e '\(4c\)' README.md docs -g '!docs/specs/**'` prints nothing; the architect reads the four docs and checks that no
   sentence promises a command that does not exist yet.

## 8. Claims table

| Claim | Where | Verified |
| --- | --- | --- |
| `git fetch origin` on an empty bare remote succeeds and creates no remote ref; a path-only commit on an unborn branch works after `git add -- <path>` and leaves other staged files staged; `git push -q origin HEAD` with no upstream creates the remote branch | probes in `/tmp/p4c` with git 2.53.0, 2026-12-03 | probed |
| Without an identity `git commit` fails with `Author identity unknown`; `git config user.email` exits 1 when unset | same probe | probed |
| Diverged branches: `git merge --ff-only` fails (`Not possible to fast-forward`); `git rebase origin/main` fails on a dirty tracked file (`cannot rebase: You have unstaged changes`) and succeeds on a clean tree; a rejected push says `fetch first` | same probe | probed |
| `git symbolic-ref --short -q HEAD` prints `main` with exit 0 on an unborn branch; `git rev-parse --abbrev-ref HEAD` exits 128 there; `fcntl.flock` on two `os.open` descriptors of one file raises `BlockingIOError` in one process and succeeds after the first closes | same probe and a Python probe, 2026-12-03 | probed |
| `run_git` raises `AoastError` on any non-zero exit and returns stripped stdout | `src/aoast/gitsync.py:37-45` | read |
| `_exec_git` passes no `env` today; tests patch `gitsync.subprocess.run` with stand-ins in `test_scaffold.py` lines 309-345 (a `lambda *_a, **_k` and two raisers) | `src/aoast/gitsync.py:12-21`, `rg -n "gitsync" tests` | grepped, read |
| `.gitignore` template lists `.aoast/lock`; the tool no longer uses that file, the line stays | `src/aoast/template/gitignore` | read |
| `cli.main` has the `root` parameter and dispatches `store`, `get`, `config` through `_run_store`, `_dispatch`, `_run_config` (about lines 119-165 today) | `src/aoast/cli.py` | read |
| `init_clone` uses `make_repo` with the fake origin `git@github.com:u/demo.git`; `conftest.py` sets only `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_NOSYSTEM` | `tests/helpers.py`, `tests/conftest.py` | read |
| `git rebase` without an identity exits 128 (`Committer identity unknown`) and leaves `.git/rebase-merge`; on a conflict git prints `CONFLICT (content)` on stdout and `could not apply` plus hints on stderr; an ignored untracked file is overwritten by a fast-forward that brings a tracked file at that path, changing its inode under a held `flock` | consultant probes in `/tmp/p4cc` and `/tmp/p4cd`, 2026-12-03 | probed |
| `flock` on an `O_RDONLY\|O_DIRECTORY\|O_NOFOLLOW` descriptor of a directory conflicts across two descriptors in one process, succeeds after the first closes, and creates no file | architect probe, `/tmp/p4cf`, 2026-12-03 | probed |
| `scaffold.py` imports `run_git` by name (`from aoast.gitsync import run_git`) and `init` runs `rev-parse` and `remote get-url` | `src/aoast/scaffold.py:11,51,62` | read |
| `README.md:5`, `docs/architecture.md:75-81,83-85` and `docs/how-this-is-built.md:22` hold the sentences that name git sync as missing | `rg -n "git sync\|4c\|sync" README.md docs ...` | grepped |
| `docs/bootstrap.md` and `src/aoast/template/` contain no sentence naming sync as missing | same grep returned no match in them | grepped |
| CodeScene thresholds: function complexity flagged at 9 (so at most 8), at most 4 parameters, module mean at most 4, duplicated test structure | spec 4b findings and `scripts/prepush-fast.sh` | observed |
