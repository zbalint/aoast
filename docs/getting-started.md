This page explains the setup flow from cloning `aoast` to giving the private repository to an always-on agent.

## Before you start

- Clone the `aoast` source repository on your machine.
- Have a connected GitHub account on the agent platform. Credentials and re-authentication belong
  to that platform.
- Create an empty private GitHub repository and clone it locally. Creating it empty avoids the
  case where `init` finds an existing README; what `init` does with that README is not decided yet.

The first target is Codex Dots. Other always-on agents are not built or tested in the first
version.

## Create the private repository

1. Clone the `aoast` source repository.
2. Create and clone the empty private GitHub repository that will hold the agent-facing workspace.
3. Run `init` inside the existing clone:

   ```text
   aoast init <path-to-that-clone>
   ```

4. Commit and push the generated files.

`init` checks that the target path is a git repository, refuses to overwrite unexpected files,
and makes no network call. It copies the tool and the template into the private repository.
The exact generated file list is not decided yet. See the [architecture](architecture.md) page
for the planned layout.

`init` prints the first message the user gives the agent. The exact text is not decided yet; it
includes the clone URL read from the local `origin` remote.

## Connect and switch agents

On the agent platform, connect GitHub to the always-on agent. Tell it to clone the private
repository and use it. The platform handles authentication and re-authentication.

To switch agents, give the new agent the same private repository and set that agent's built-in
memory pointer. Nothing more is decided.

The [bootstrap](bootstrap.md) page describes the first Codex Dots handoff, and
[assumptions](assumptions.md) lists the design assumptions that a real Dots test must check.
