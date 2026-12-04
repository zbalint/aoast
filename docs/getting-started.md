This page explains the setup flow from cloning `aoast` to giving the private repository to an always-on agent.

## Before you start

- Clone the `aoast` source repository on your machine.
- Have a connected GitHub account on the agent platform. Credentials and re-authentication belong
  to that platform.
- Create an empty private GitHub repository and clone it locally. Creating it empty avoids a
  collision with `README.md`, which `init` refuses to overwrite.

The first target is Codex Dots. Other always-on agents are not built or tested in the first
version.

## Create the private repository

1. Clone the `aoast` source repository (requires Python 3.12 or newer).
2. Create and clone the empty private GitHub repository that will hold the agent-facing workspace.
3. From the `aoast` source checkout, run `init` and point it at the private clone:

   ```text
   PYTHONPATH=src python3 -m aoast init <path-to-that-clone>
   ```

4. Commit and push the generated files (`init` never runs `git add`, `git commit`, or `git push`).

`init` writes:

- `README.md` (user-owned after `init`)
- `.gitignore` (user-owned after `init`)
- `aoast` (executable launcher, `0755`, `aoast`-owned)
- `.aoast/config.toml` (user-owned)
- `.aoast/manifest.json` (`aoast`-owned)
- `.aoast/tool/aoast/` (a self-contained copy of the `aoast` package, `aoast`-owned)

`init` makes no network call and refuses (writing nothing) if the target is not a git repository root,
has no `origin` remote, has an `http(s)` `origin` URL with credentials, yields an empty repository
name, or already contains `README.md`, `.gitignore`, `aoast`, or `.aoast`.

`init` prints the first message to give the agent, with `<clone URL>` filled in from the local
`origin` remote:

```text
Clone <clone URL> into your workspace, or pull it if it is already there. Then run ./aoast inside the clone and follow what it prints.

That repository is your long-term memory. Read and write it only through the aoast tool: never edit its files by hand or run git on it yourself, except to clone or pull. Also save a short note in your built-in memory: "My long-term memory is the Git repository <clone URL>. Before any work, clone or pull it and run ./aoast."
```

## First steps

From the private repository clone, the agent (or you) can run:

```text
./aoast config set timezone Europe/Budapest
./aoast store "First note" --tags setup --body "Initial memory note."
./aoast search "Initial"
./aoast recent
./aoast get <short-id>
```

These commands sync with the remote by themselves, so never run raw git for memory. A `warning: saved locally but not pushed` line means the change is committed locally but not pushed yet, and the next write command or `check` pushes it. If the remote is still unreachable, `check` reports `unpushed` until a later `check` or write succeeds, and reports `diverged` only on a real upstream conflict.

## Connect and switch agents

On the agent platform, connect GitHub to the always-on agent. Tell it to clone the private
repository and use it. The platform handles authentication and re-authentication.

To switch agents, give the new agent the same private repository and set that agent's built-in
memory pointer. Nothing more is decided.

The [bootstrap](bootstrap.md) page describes the first Codex Dots handoff,
[bridge protocol](bridge-protocol.md) describes syncing on hosts without git, and
[assumptions](assumptions.md) lists the design assumptions that a real Dots test must check.
