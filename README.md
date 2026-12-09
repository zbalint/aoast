# aoast

`aoast` is a Git-backed memory tool for always-on agents, in one source repository.

**Status:** `init`, `store`, `edit`, `get`, `archive`, `unarchive`, `supersede`, `relate`, `unrelate`, `task`, `search`, `recent`, `check`, `config` and git sync exist; `upgrade` is deferred. `check` publishes pending valid changes, pushes ahead-only local commits, pulls from `origin`, rebuilds the index, and reports problems (including `unpushed` when pushing fails and `diverged` on a real upstream conflict).

**Tasks:** A task is a note with an optional `status:` front-matter field (`planned`, `in-progress`, or `done`). Use `task add "<title>" [--tag T]... [--tags a,b] [--body TEXT|-]`, `task list [--status open|all|planned|in-progress|done] [--limit N]`, `task start <id>`, `task done <id>`, and `task reopen <id>`, and link a task to decision notes with `relate <task> <note> --kind rationale`. Every clone and bridge folder must run this version before the first `task add` (older copies read a note with `status:` as unreadable).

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
