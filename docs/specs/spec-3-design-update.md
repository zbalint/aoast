# Spec 3: Design update after the owner discussion of 2026-12-03

## 0. Status

LOCKED. Context id: `aoast-design-2026-12-03`. Location: main checkout `/home/zbalint/workspace/aoast`,
branch `develop`. Public test seams: none (documentation only). Precondition: this spec and the
`AGENTS.md` Priorities section are committed before assignment, so the tree is clean when the
developer starts.

**Scope.** May edit: `README.md`, `AGENTS.md`, `docs/architecture.md`, `docs/getting-started.md`,
`docs/bootstrap.md`, `docs/assumptions.md`, `docs/how-this-is-built.md`, and line 8 (`description`)
of `pyproject.toml`. Does not touch: `LICENSE`, `.gitignore`, `a2amx.toml`, `docs/specs/`, `uv.lock`,
`sonar-project.properties`, `scripts/`, `.github/`, `.semgrep/`, `src/`, `tests/`, `verify`, any
other tooling file, any code.

## 1. Why

Specs 1 and 2 wrote the first design down and built the tooling. In a long discussion the owner then
reshaped the product, and Codex Dots answered a first batch of platform tests. Several pages now
describe a design the owner has dropped (a shipped runtime `AGENTS.md`, shipped skills, a routing
table, SALTMDB-style memory types and commands, a `tools/` folder, `aoa.py`). This spec brings every
page in line with the decisions in §2, records the Dots test results, and keeps open questions
marked as open. The shared architect rule applies: pages state only what §2 lists.

Alternatives rejected in the discussion, one line each:
- A shipped runtime `AGENTS.md` and skills: rejected, Dots reads `AGENTS.md` only when told to and
  has no native skills, and a second guide file would drift from the tool. The tool prints the guide.
- File-first access (agents grep the files): rejected, grep is unranked; the tool is the interface
  and the files are storage.
- Typed relations between memories (SALTMDB style): rejected as too complex for v1; untyped links
  in the note body are enough.
- Several memory types (fact, decision, issue, preference): rejected for v1; one kind of note, with
  tags doing the grouping.
- Two programs named `aoast` (a builder and an agent-side tool): rejected; one tool.
- A core tier of always-loaded memories: dropped for v1, the agent's built-in memory only holds a
  pointer.
- Designing the agent's behaviour (wake-up schedule, proactivity, notifications): out of scope,
  those belong to the platform and the user. aoast is the memory system.

## 2. The design (source of truth for every page below)

Pages state these facts and add no design decision of their own. A fact a page needs that is not
listed here is written as "not decided yet" and listed as an open question. Items marked (planned)
are decided in intent but their exact arguments are not locked.

### 2.1 Product and flow
- `aoast` is one tool, named `aoast`, in one source repository. The user clones the source, creates
  and clones a private GitHub repository, runs `aoast init <path-to-that-clone>`, then commits and
  pushes. On the agent's platform the user connects GitHub to the agent and tells it to clone the
  private repository and use it.
- `init` runs inside an existing clone, checks it is a git repository, refuses to overwrite
  unexpected files, and makes no network call. What `init` does when the clone already holds a
  README (for example from GitHub's "add a README") is not decided yet; the pages tell the user to
  create the repository empty. It copies the tool and the template into the private
  repository and prints the first message the user gives the agent. The exact text is not decided
  yet; it includes the clone URL read from the local `origin` remote.
- The private repository carries its own copy of the tool. `init` and `upgrade` are commands of the
  same tool. Where `upgrade` gets the new version from (a path to a clone of the source, or a fetch
  over git) is not decided yet.
- Credentials and re-authentication are the platform's concern. A connected GitHub account on the
  platform is a documented prerequisite.
- aoast is a memory system and nothing else: it does not schedule, wake, notify or direct the agent.
- The goal is no vendor lock-in. The private repository is the only memory the user owns; each
  platform's built-in memory holds a short pointer to it, so the user can move to
  another agent and carry on. The first target is Codex Dots. Other always-on agents (Claude Duet,
  Muse, Grok Bot) are not built or tested in the first version, and the design is not Dots-specific
  except for the bootstrap.
- Performance and accuracy are the top priorities. Claims about either need a measurement or a test.
- The code is kept short and split into several files when needed; code quality, reliability,
  maintainability and clean code are requirements. The tool is standard-library-only Python 3.12 or
  newer and makes no network call except git.

### 2.2 The private repository (planned layout)

```
README.md              written once by init, then owned by the user
.gitignore             written by init, ignores .aoast/index.db
aoast                  the tool, aoast-owned (file layout not decided yet)
.aoast/manifest.json   template version and a hash per aoast-owned file
.aoast/config.toml     settings, committed, owned by the user
.aoast/index.db        gitignored FTS5 cache
memory/                notes, one Markdown file each (flat apart from archive/)
memory/archive/        archived notes
```

- The private repository has no `AGENTS.md` and no skill files. The agent's guide is printed by
  running `aoast` with no arguments; its exact text is not decided yet. Because the guide ships
  inside the tool, an upgrade updates it.
- `aoast upgrade` may overwrite only aoast-owned files (the tool) and rewrite the manifest. The
  README and the config are never touched, and no upgrade rewrites notes unless a data-format
  migration is added; whether migrations may rewrite notes is not decided yet. The manifest lets
  `upgrade` warn about a hand-edited owned file instead of overwriting it.
- The shipped `README.md` explains the repository to its human reader: what it is, how the memory
  works, where notes live, and how the user switches agents. `init` fills in the repository name and
  the first message.
- Switching agents: the user gives the new agent the same private repository and sets that agent's
  built-in-memory pointer. Nothing more is decided; moving or backing up the repository is
  ordinary git and the pages add nothing about it.
- Packaging and installation are not decided yet.

### 2.3 Notes and search
- A note is one Markdown file, `memory/<id>.md`. The id is a UUIDv7 that the tool generates (the
  Python 3.12 standard library has no `uuid.uuid7`, verified on Dots) and that never changes, not
  even on edit. Commands accept a unique prefix of an id (planned).
- Front matter fields: `id`, `title`, `tags`, `created`, `updated`, and an optional `expiry`.
  Stored times are UTC. There is one kind of note; tags do the grouping.
- A link between notes is `[[<id>]]` in the body. `get` shows what a note links to and what links to
  it. A link to an archived or missing note is reported by `check`. There are no typed relations.
- Archiving moves a note to `memory/archive/`; it stays in git and leaves search. Whether `get`
  works on an archived note is not decided yet.
- An `expiry` is for a note the agent knows is true only for a set time. After it, the note leaves
  `search` and `recent` but stays where it is; `get` still returns it and marks it expired;
  `search --expired` includes expired notes (planned); `check` reports them. The tool never archives
  a note by itself.
- A bare date for an expiry means the end of that day in the configured time zone. The time zone
  is a setting in `.aoast/config.toml`, set once by the agent through the tool (planned:
  `aoast config set timezone <IANA name>`). If it is unset, a bare date is an error that says how to
  set it; the tool never guesses.
- The tool builds a SQLite FTS5 index from the notes, ranked with BM25 with title and tags weighted
  above the body. The index is a gitignored cache, rebuilt when missing or stale, so a wiped VM or a
  fresh clone loses nothing. How staleness is detected is not decided yet; the cost of reading the
  note files has not been measured.
- Without embeddings, retrieval depends on good titles, tags and links.
- The tool pulls before reading or writing and commits and pushes every write. Agents never run raw
  git for memory. A failed push is reported loudly, never hidden. Write-time checks are enforced by
  the tool; which checks is not decided yet.
- Commands (planned, agreed in outline in the discussion): `search "<query>"`, `get <id>`, `store "<title>" --tag a,b` (body from stdin
  or `--body`), `edit <id>`, `archive <id>`, `recent`, `check`, `config`, and for the builder side
  `init` and `upgrade`. `recent` is proposed and not confirmed. Names are chosen to be
  self-explanatory; the intent is that every result names the next command. Results are short, because command output beyond a token budget is truncated on Dots.
- Not decided yet: tasks (out of the first interface), concurrent writers, the default result limit.

### 2.4 Bootstrap on Codex Dots
- Facts in this section are reported by Dots, not tested (statuses in §2.5).
- Dots keeps its custom instructions in a Dots-specific setting, separate from ChatGPT's and from
  repository files. She can replace one marked section and keep the rest; saving is a whole-document
  update that the user approves. So the bootstrap block is set up by the user and changed with the
  user's approval, not updated by the agent alone.
- The block is short: clone or pull the private repository, then run `aoast`. The tool prints the
  rest. Putting "read this first" in each scheduled task that needs the repository is the platform
  advice from Dots.
- A cold wake gives Dots the scheduled task, its saved directions and her standing guidance; a
  checkout is not necessarily attached or read (assumption 13). So the instruction says to clone or
  pull first. Clone and pull are the one use of raw git by the agent; every memory operation after
  that goes through the tool.
- Writes outside the workspace need approval and the workspace does not (assumption 12), so the
  clone, the index and the config live inside the repository directory and nowhere else in the
  home directory.
- The built-in memory holds a short pointer to the repository. Whether it survives a VM wipe, and its capacity,
  are unknown.

### 2.5 Assumptions (the status column; `docs/assumptions.md` carries the table and checks)

| # | Assumption | Status |
| --- | --- | --- |
| 1 | Python 3.12+ and SQLite FTS5 with BM25 are available on the agent VM | Verified on Codex Dots (Python 3.12.16, SQLite 3.53.1, BM25 score returned) |
| 2 | `zoneinfo` (with the zone database) and `tomllib` work on the agent VM | Verified on Codex Dots (`ZoneInfo('Europe/Budapest')` resolved, `tomllib` imported) |
| 3 | FTS5 is fast enough to rebuild at a cold start | Partly verified: on Dots, 5000 notes of 300 words built in about 91 ms and BM25 queries took 0.05 to 2.4 ms; reading the note files was not included and is unmeasured |
| 4 | A shell command of about 20 seconds completes and output beyond a budget is truncated | Verified on Dots (20 s completed; truncation at the return budget, default 10,000 tokens; hard runtime ceiling unknown) |
| 5 | A cloned repository stays on the agent's VM between days | Partly verified: a public clone from the day before was still present; survival of a provider wipe or VM replacement is unknown |
| 6 | Dots can clone, commit and push to the user's private repository from her VM | Unverified: a local commit works; clone and push to a private repository were not tested |
| 7 | Dots can replace only a marked section of her custom instructions | Reported by Dots, not tested: she says she can replace one section and keep the rest; saving is a whole-document update that needs the user's approval |
| 8 | The custom-instruction length limit is about 5000 characters | Unverified, not published and not probed |
| 9 | The custom instructions survive a VM wipe | Unknown |
| 10 | Dots reads a repository file at the start of every conversation or wake on a standing instruction | Not reliable: Dots says it opens a file when told to but treats a standing instruction as no startup hook |
| 11 | The provider's built-in memory survives a VM wipe, and its capacity is enough for a pointer | Unknown |
| 12 | Writes outside the workspace (the home directory) need the user's approval; writes inside the workspace do not | Reported by Dots, not tested |
| 13 | A cold wake gives Dots the scheduled task, its saved directions and her standing guidance, with no checkout necessarily attached | Reported by Dots, not tested |
| 14 | Other platforms are not built or tested in v1 | Decision |

## 3. README.md

Rewrite to match §2. At most 80 lines. Keep: what `aoast` is (one paragraph, "always-on"), the
two-part flow as a numbered list, the GitHub prerequisite, the status line (design only, no
product code yet; the repository has tooling and CI), links to `docs/`. Add one short paragraph on
the goal (the user owns the memory, no vendor lock-in) and one on the first target (Codex Dots).
Remove the sentence listing memories, tasks, projects and skills. Describe the template only as
a memory workspace. No install instructions beyond the flow.

## 4. docs/ pages

Each page keeps a one-sentence purpose line, uses short sections and tables, and links to the
others instead of repeating them.

| Page | Change |
| --- | --- |
| `docs/getting-started.md` | The §2.1 flow in detail; what `init` does and refuses to do; what the user finds afterwards (the §2.2 layout); the first message (text not decided, includes the clone URL); how to switch agents (the §2.2 sentence only) |
| `docs/architecture.md` | §2.2 layout block and ownership; §2.3 notes, ids, front matter, links, expiry, config, search, the command list, and the open questions; the design goals (no lock-in, performance and accuracy first, short clean code). Drop the memory types, events, core tier, `tools/`, `skills/`, shipped `AGENTS.md`, and the SALTMDB-ideas paragraph except for the one idea still used: pull, write, commit and push by the tool |
| `docs/bootstrap.md` | §2.4. Remove the routing table and the 1500-character budget; keep the 5000-character figure only as an unverified assumption |
| `docs/assumptions.md` | The §2.5 table with, per row, how to check it in a real test with Dots; §2.5 replaces spec 1's table (old rows 1, 2, 3, 6, 7 and 8 map to new rows 1, 8, 9, 7, 6 and 14; old rows 4 and 5, about skill files and a routing table, are dropped) |
| `docs/how-this-is-built.md` | Replace the "design-only until the implementation specification lands" sentence: tooling and CI exist (spec 2), the product code does not. Name the gates that now exist (ruff, mypy, bandit, pip-audit, deptry, Sonar, CodeScene, Semgrep, gitleaks) and make no claim of measured results. Replace the last paragraph's mention of the runtime `AGENTS.md` |

## 5. AGENTS.md (this repository)

- Under `## Commands` (lines 6-13), keep the two-item bullet list (`./verify` and
  `scripts/prepush-fast.sh`, inline code) and replace only the introductory sentence (line 8) and the
  closing sentence (line 13), which say the commands do not exist until spec 2, with one sentence
  that says to run them before reporting work done.
- Keep the `## Priorities` section committed with this spec; do not reword it.
- Replace the last paragraph (about the shipped runtime `AGENTS.md`) with one sentence: the private
  repository the tool generates has no `AGENTS.md`; this file is for builders only.
- Change nothing else; the `Boundaries` bullet that says "The agent-facing tool" stays as is.

## 6. pyproject.toml

`description` (line 8) becomes wording taken from the new README only, with no mention of tasks,
projects or skills, for example `A Git-backed memory tool for always-on agents.`.
No other line changes.

## 7. Out of scope

- Writing or specifying the CLI, the template, the schema or any code (the next spec).
- Choosing packaging, the `upgrade` source, tasks, concurrent writers, or the staleness method.
- Editing specs 1 and 2: they are historical and still mention the dropped design.
- Testing against Dots (the private-repository clone and push test needs a disposable repository
  from the owner).

## 8. Acceptance

Judged by the command, or by the named reader.
1. `git status --short --untracked-files=all` lists only the §0 scope files, each ` M`. Judge: the
   command.
2. `rg -n 'always-o([^n]|$)|TODO|TBD|lorem' README.md AGENTS.md docs --glob '!docs/specs/**'` prints
   nothing. Judge: the command.
3. This command prints nothing. Judge: the command.
   ```
   rg -n 'aoa\.py|tools/|skills/|supersede|log-event|doctor|routing|revise\b|runtime `?AGENTS|shipped `?AGENTS|projects/|tasks/|1500' README.md AGENTS.md docs --glob '!docs/specs/**'
   ```
   The word "tasks" may still appear in prose that says tasks are not decided; only the path form
   `tasks/` is banned. Pages say "no `AGENTS.md`", never "shipped AGENTS.md".
4. Each of these patterns has a nonzero count in `docs/architecture.md`: `UUIDv7`, `expiry`,
   `config.toml`, `\[\[`, `memory/archive`, `BM25`, `manifest`. Judge: `rg -c '<pattern>'
   docs/architecture.md` per pattern.
5. `wc -l README.md` is at most 80. Judge: the command.
6. Every relative Markdown link in `README.md`, `AGENTS.md` and `docs/*.md` resolves. Judge:
   ```
   python3 -I - <<'E'
   import pathlib, re, sys
   bad = []
   for p in [pathlib.Path("README.md"), pathlib.Path("AGENTS.md"), *pathlib.Path("docs").glob("*.md")]:
       for m in re.finditer(r"\]\(([^)#]+)(#[^)]*)?\)", p.read_text()):
           t = m.group(1)
           if "://" not in t and not (p.parent / t).exists():
               bad.append((str(p), t))
   print(bad)
   sys.exit(1 if bad else 0)
   E
   ```
7. `gitleaks dir --redact --no-banner README.md AGENTS.md docs pyproject.toml` exits 0. Judge: the
   command.
8. `docs/assumptions.md` contains every row of §2.5 with its status wording unchanged; no page
   states a status other than the §2.5 one for an assumption. Judge: the tester, row by row.
9. `README.md`, `docs/getting-started.md`, `docs/architecture.md`, `docs/bootstrap.md` and
   `docs/assumptions.md` state no design decision absent from §2, and state nothing §2 lists as
   open or planned as settled. Judge: the tester reads each page against §2; the architect at final
   review. (`AGENTS.md` and `docs/how-this-is-built.md` carry process material §2 does not cover.)
10. `docs/how-this-is-built.md` names only gates present in `.github/workflows/ci.yml` and
    `scripts/prepush-fast.sh`, and makes no claim of measured results. Judge: the architect.
11. `pyproject.toml` differs from HEAD only on line 8, and that line's wording appears in or follows
    from `README.md`. Judge: `git diff --stat pyproject.toml` and `git diff pyproject.toml`.
12. `./verify` exits 0 after the change (documentation only, so this is a contract check that
    already passes on the old tree). Judge: the command.
No test requires new code, so there is no red phase. Known flaky tests: none.

## 9. Claims about existing state

| Claim | Where | Verified how |
| --- | --- | --- |
| Pages mention the dropped terms | `rg -c` over README, AGENTS.md, docs (non-spec): AGENTS.md 1, getting-started 1, bootstrap 5, assumptions 2, architecture 8, how-this-is-built 1 | probed |
| Only `pyproject.toml` line 8 outside README, AGENTS.md and docs holds a stale description | `rg` over the tree excluding specs, lock, venv | probed |
| `uv.lock` holds no description text | `rg -n 'description' uv.lock` found nothing | probed |
| `AGENTS.md` `## Commands` says the commands do not exist until spec 2 adds them | `AGENTS.md` lines 6-13 (sentences at 8 and 13) | read |
| `AGENTS.md` has an uncommitted `## Priorities` section | `git status`, `git diff` | probed |
| `README.md` is 28 lines | `wc -l` | probed |
| `how-this-is-built.md` says "design-only until the implementation specification lands" and lists the gates as planned | `docs/how-this-is-built.md` lines 21-23 (the runtime-AGENTS mention is line 33) | read |
| Gates in CI: ruff, mypy, bandit, pip-audit, deptry, pytest, gitleaks, actionlint, zizmor, Semgrep, CodeScene, Sonar | `.github/workflows/ci.yml`, `scripts/prepush-fast.sh` | read in the spec 2 review |
| Dots results (zoneinfo, tomllib, no `uuid.uuid7`, FTS5 timings, 20 s command, truncation, clone survival, instruction editing) | the owner's paste of Dots' answers, 2026-12-03 | owner-supplied, not independently reproduced |
