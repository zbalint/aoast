# Spec 1: README, design docs and AGENTS.md

## 0. Status

LOCKED. Context id: `aoast-docs-2026-12-03`. Location: main checkout `/home/zbalint/workspace/aoast`,
branch `develop`. Public test seams: none (documentation only). Precondition: the `.gitignore` change
and both specs are committed before assignment, so the tree is clean when the developer starts.

**Scope.** May create or edit: `README.md`, `AGENTS.md`, `docs/architecture.md`,
`docs/getting-started.md`, `docs/bootstrap.md`, `docs/assumptions.md`, `docs/how-this-is-built.md`.
Does not touch: `LICENSE`, `.gitignore`, `a2amx.toml`, `docs/specs/`, any code, workflow or
tooling file (spec 2 owns those).

## 1. Why

`aoast` has no code yet. Its design was settled in discussion with the owner and exists only in
conversation. This spec writes it down so every later spec and every agent starts from the same
record, and so the assumptions that a first test with a real agent must check are listed in one
place.

Alternatives rejected while designing, one line each:
- Agents clone `aoast` directly: rejected, the agents' repo is the user's private repo and `aoast`
  is only its generator.
- SQLite as the primary store: rejected, a VM wipe loses it and a binary file diffs badly in git.
- A semantic (embedding) index: rejected, the target VMs cannot run an embedding system.
- Memory tools exposed through MCP: rejected, the target platform runs shell and Python only.
- `aoast init` creating the repo or calling GitHub: rejected, the platform owns GitHub access.

## 2. The design (source of truth for every page below)

Pages must state these facts and must not add design decisions of their own. Where a page needs a
fact not listed here it says "not decided yet" and lists it as an open question.

### 2.1 Product and flow
- `aoast` is a source repository. It ships an `init` command, an `upgrade` command and a template.
- The flow has two parts. On the user's machine: clone `aoast`; create a private GitHub repository
  and clone it; run `aoast init <path-to-that-clone>`; commit and push the result. On the agent's
  platform: the user connects GitHub to their always-on agent and tells it to clone the private
  repository and use it.
- A connected GitHub account on the agent platform is a documented prerequisite. Credentials and
  re-authentication are the platform's concern; `aoast` designs and stores nothing for them.
- `aoast init` runs inside an existing clone. It checks the target is a git repository, refuses to
  overwrite unexpected files, writes the template and makes no network call.
- The first supported agent is Codex Dots. Other always-on agents (Claude Duet, Muse, Grok Bot) are
  out of scope for the first version.

### 2.2 The private repository
- The private repository holds: the agent-facing Python tool (standard library only, Python 3.12 or
  newer), a shipped `AGENTS.md` with the runtime rules, shipped skills, a manifest, and the user's
  data (memories, tasks, projects).
- Files `aoast` owns (the tool, the shipped `AGENTS.md`, the skills) may be overwritten by
  `aoast upgrade`. User data is never touched by `upgrade`.
- The manifest records the template version and a hash per owned file, so `upgrade` can warn about
  a hand-edited owned file instead of overwriting it, and can run data-format migrations.
- There are two different `AGENTS.md` files: the one in this repository (rules for the agents
  building `aoast`) and the shipped template (rules for the always-on agent at runtime).

### 2.3 Memory and search
- Markdown files in git are the only source of truth. A memory is one Markdown file with front
  matter (title, type, tags, status, links, timestamps).
- The first version's memory types are fact, decision, issue and preference. Events (an append-only
  working log) and tasks are separate. This set is a proposal the owner has not confirmed; pages
  say so.
- The tool builds a SQLite FTS5 index from the files, ranked with BM25 (title and tags weighted
  above the body). The index is a gitignored cache, rebuilt when missing or stale, so a wiped VM or
  fresh clone loses nothing. Staleness is detected by content hash.
- Without embeddings, retrieval depends on good titles, tags and explicit links between memories.
- The tool pulls before reading or writing and commits and pushes every write. Agents never run raw
  git for memory. A failed push is reported loudly, never swallowed. Write-time checks (title
  shape, required tags, no secrets) are enforced by the tool, not left to a skill.
- How the core tier is stored: not decided yet.
- The tool's planned commands: `store`, `search`, `get`, `revise`, `supersede`, `link`,
  `log-event`, `task`, `doctor`, and `routing`. They are a plan, not a locked interface.
- SALTMDB ideas carried over: title and content standards, supersede and revise instead of
  overwrite, memory-as-lead-not-fact, events versus durable memories, a small always-loaded core
  tier, redaction on write.

### 2.4 Bootstrap on Codex Dots
- Dots has a global instruction the user and the agent can both edit. It is assumed to be limited
  to 5000 characters, shared with the user's own text. The `aoast` block is budgeted at 1500
  characters.
- The block holds a pointer (which repository, clone it, read `AGENTS.md`) and a routing table
  mapping a trigger to a skill file. Dots has no native skill loading, so the table replaces a
  skill description.
- `aoa.py routing` (name provisional) prints the block with a version stamp and its character
  count and fails over budget. The agent may replace only the marked block.
- The provider's builtin memory survives a VM wipe; only a short pointer belongs there.
- `init` prints the first message the user gives the agent.

### 2.5 Assumptions (each page and `docs/assumptions.md` use this status column)

| # | Assumption | Status |
| --- | --- | --- |
| 1 | Python 3.12+ and SQLite FTS5 with BM25 are available on the agent VM | Verified on Codex Dots (Python 3.12.16, SQLite 3.53.1, BM25 score returned) |
| 2 | The global instruction limit is about 5000 characters, shared with user text | Unverified, official docs do not state it |
| 3 | The global instruction survives a VM wipe | Unknown |
| 4 | Dots reads `AGENTS.md` and skill files on demand when told to | Unknown |
| 5 | Dots follows a routing table in the global instruction reliably | Unknown |
| 6 | Dots can edit only a marked block of her own global instruction | Unknown |
| 7 | GitHub clone and push work from the platform | Taken as given |
| 8 | Other platforms are out of scope for v1 | Decision |

## 3. README.md

Replace the current two lines (`README.md` today is `# aoast` plus one description sentence) with a
landing page: what `aoast` is (one paragraph, correcting "always-o" to "always-on"), the two-part
flow from §2.1 as a numbered list, the GitHub prerequisite, the status line "design only, no code
yet", and links to `docs/`. At most 80 lines. No install instructions beyond the flow.

## 4. docs/ pages

Each page starts with a one-sentence purpose line, uses short sections and tables, and links to
the others instead of repeating them.

| Page | Content |
| --- | --- |
| `docs/getting-started.md` | The §2.1 flow in detail, what `init` does and refuses to do, what the user sees afterwards, the first message printed for the agent |
| `docs/architecture.md` | §2.2 layout (owned versus user files, manifest, upgrade) and §2.3 memory and search |
| `docs/bootstrap.md` | §2.4 |
| `docs/assumptions.md` | the §2.5 table plus, per row, how to check it in a real test with Dots |
| `docs/how-this-is-built.md` | how the project is built: AI agents in architect, developer, tester and consultant roles under a human owner, specs reviewed before they are locked, independent tester, static-analysis gates, SALTMDB memory. Model it on a2amx's page of the same name (`/home/zbalint/workspace/a2amx/docs/how-this-is-built.md`, read only) but state only what holds for this repository; claim no measured results. Describe the static-analysis gates (ruff, mypy, bandit, Sonar, CodeScene, Semgrep, gitleaks) as "planned, spec 2", not as existing |

`docs/architecture.md` includes a repository-layout block for the private repository, marked as
the planned layout:

```
AGENTS.md              shipped, aoast-owned
skills/                shipped, aoast-owned
tools/                 shipped, aoast-owned (agent-facing Python)
.aoast/manifest.json   template version and file hashes
.aoast/index.db        gitignored FTS5 cache
memory/ tasks/ projects/   user data
```

## 5. AGENTS.md (this repository)

Conventions for anyone changing this repository, modeled on a2amx's and SALTMDB's `AGENTS.md`
(`/home/zbalint/workspace/a2amx/AGENTS.md` and `/home/zbalint/workspace/SALTMDB/AGENTS.md`, both
read only). Content:
- Pointer to `docs/architecture.md` for design and `docs/specs/` for specs.
- Commands section: `./verify` and `scripts/prepush-fast.sh` as the commands to run. Write both as
  inline code, never as Markdown links. The section heading is exactly the single line
  `## Commands (added by spec 2)`; spec 2 removes the parenthetical (the commands do not exist
  until it lands).
- The workflow: specs in `docs/specs/`, work on `develop` or a feature branch, never `master`
  without the owner's explicit permission, developer and tester leave changes uncommitted, only the
  architect commits.
- Standing rules: no secrets in commits; no SALTMDB memory content in any committed file; the
  agent-facing tool is standard-library only and makes no network call except git.
- A note that this file is for builders and that the shipped runtime `AGENTS.md` is a separate file
  the template will carry.
Do not copy SALTMDB's module table or database-safety section.

## 6. Out of scope

- Writing or specifying the CLI, the template, the schema or any code.
- Choosing the packaging or install method (open: noted as "not decided yet").
- Tooling, CI and the `./verify` script (spec 2).
- Platforms other than Codex Dots.
- Editing `LICENSE`, `.gitignore` or `a2amx.toml`.

## 7. Acceptance

Judged by the command, or by the named reader.
1. `git status --short --untracked-files=all` lists only the §0 scope files, each `??` or ` M`.
   Judge: the command.
2. `rg -n 'always-o([^n]|$)|TODO|TBD|lorem' README.md AGENTS.md docs --glob '!docs/specs/**'` prints
   nothing. Judge: the command.
3. `rg -c '5000|1500|FTS5|BM25|manifest|upgrade|routing' docs/architecture.md docs/bootstrap.md`
   shows a nonzero count for both files. Judge: the command.
4. Every relative Markdown link in the new files resolves to an existing file. Judge: the tester
   opens each link target.
5. Every row of §2.5 appears in `docs/assumptions.md` with its status unchanged; no page states an
   unverified assumption as fact; `README.md`, `docs/getting-started.md`, `docs/architecture.md`,
   `docs/bootstrap.md` and `docs/assumptions.md` state no design decision absent from §2 (`AGENTS.md`
   and `docs/how-this-is-built.md` carry process material §2 does not cover). Judge: the tester
   reads each page against §2, and the architect at final review.
6. `docs/how-this-is-built.md` makes no claim of measured results and names no model or tool the
   repository does not use. Judge: the architect at final review.
7. `README.md` is at most 80 lines: `wc -l README.md`. Judge: the command.
8. No file in scope contains SALTMDB memory content, a token, or a key. Judge:
   `gitleaks dir --redact --no-banner README.md AGENTS.md docs` exits 0 (gitleaks is installed on
   the host; it ignores `.gitignore`, so it is scoped to the named paths).
No test requires new code, so there is no red phase. Known flaky tests: none.

## 8. Claims about existing state

| Claim | Where | Verified how |
| --- | --- | --- |
| `README.md` is `# aoast` plus one description sentence | `README.md` | read |
| Repo tracks only `.gitignore`, `LICENSE`, `README.md`; one commit | `git ls-files`, `git log` | probed |
| `origin` has only `master`, no `develop` | `git branch -a` | probed |
| `docs/` holds only `docs/specs/` with the two draft specs | tree | probed (`ls`) |
| `.gitignore` has an uncommitted `/a2amx.toml` entry | `git status` | probed |
| a2amx and SALTMDB reference files exist at the paths named | those paths | read |
| gitleaks is installed | `command -v gitleaks` | probed |
