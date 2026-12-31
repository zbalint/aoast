# aoast

`aoast` is a Git-backed memory tool for always-on agents, in one source repository.

**Status:** `init`, `store`, `edit`, `get`, `archive`, `unarchive`, `supersede`, `relate`, `unrelate`, `task`, `search`, `recent`, `usage`, `check`, `config` and git sync exist; `upgrade` is deferred. `check` publishes pending valid changes, pushes ahead-only local commits, pulls from `origin`, rebuilds the index, and reports problems (including `unpushed` when pushing fails and `diverged` on a real upstream conflict).

**Tasks:** A task is a note with an optional `status:` front-matter field (`planned`, `in-progress`, or `done`). Use `task add "<title>" [--tag T]... [--tags a,b] [--body TEXT|-]`, `task list [--status open|all|planned|in-progress|done] [--limit N]`, `task start <id>`, `task done <id>`, and `task reopen <id>`, and link a task to decision notes with `relate <task> <note> --kind rationale`. Every clone and bridge folder must run this version before the first `task add` (older copies read a note with `status:` as unreadable).

**Usage logging (opt-in, local only):** Off by default. An owner can enable per-clone logging with `./aoast usage on` (on until `./aoast usage off`), or pass `--days N` to set an optional end with no upper limit (`usage off`, `usage status`, `usage show [--limit N]`, `usage clear`, `usage label`, `usage report`). When active, `search`, `recent`, and `get` append JSON lines to `.aoast/usage/events.jsonl` inside a self-ignoring directory (`.aoast/usage/.gitignore` containing `*`) that is never committed, synced, or published through the bridge; nothing leaves the machine. Logged fields are timestamp, command kind, exact search query (queries over 1,000 characters are refused by `search` itself, and the log truncates defensively at 1,000 characters), tag/limit/expired/partial flags, and ordered canonical note ids (`get` records that a note was opened, not that it was useful); note titles, snippets, and bodies are never logged. Pass `--event` to `search` to include a 16-hex-digit handle (`eid`) on the logged line and print `Usage event: <eid>`; `./aoast usage label <eid> [--useful ID]... [--irrelevant ID]... [--missed ID]... [--no-answer]` appends a complete optional self-report snapshot (`{"t":..,"cmd":"label","eid":..,"useful":[..],"irrelevant":[..],"missed":[..],"no_answer":bool}`), and `./aoast usage report` prints aggregate counts (including searches without a usable handle: no handle or ambiguous handle) without queries, handles, ids, or titles. Any single appended log line longer than 1 MiB (newline included, excluding a torn-line separator) is refused before writing. The log is never trimmed and grows until `usage clear`. An existing finite or expired window keeps its meaning after an upgrade; do not run older and newer copies of the tool in one clone. Note that queries are stored as typed (so a pasted secret in a query would appear in the local log), and `git add -f` or `git clean -X` can still reach the ignored directory.

## Flow

1. Clone the `aoast` source (Python 3.12 or newer). Create an empty private GitHub repository, clone it, run
   `PYTHONPATH=src python3 -m aoast init <path-to-that-clone>`, then commit and push.
2. Connect GitHub to the agent platform. Tell the always-on agent to clone the private
   repository and use it.

A connected GitHub account on the agent platform is a prerequisite. Credentials and
re-authentication are the platform's concern.

The goal is no vendor lock-in: the private repository is the only memory the user owns,
and each platform's built-in memory holds a short pointer to it.

The first target is Codex Dots. Other always-on agents are not built or tested in the
first version.

## Docs

- [Getting started](docs/getting-started.md): the setup flow and `init` behavior.
- [Architecture](docs/architecture.md): the private repository, memory, and search design.
- [Bootstrap](docs/bootstrap.md): the Codex Dots instruction block.
- [Bridge protocol](docs/bridge-protocol.md): sync protocol for hosts without git.
- [Assumptions](docs/assumptions.md): assumptions and real-Dots checks.
- [How this is built](docs/how-this-is-built.md): the builder process and gates.
