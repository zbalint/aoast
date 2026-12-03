This page explains the planned setup flow from cloning `aoast` to giving the private repository to an always-on agent.

## Before you start

- Clone the `aoast` source repository on your machine.
- Have a connected GitHub account on the agent platform. Credentials and re-authentication belong to that platform; `aoast` stores and designs nothing for them.
- Create a private GitHub repository and clone it locally.

The first supported agent is Codex Dots. Other always-on agents are out of scope for the first version.

## Create the private repository

1. Clone `aoast`.
2. Create and clone the private GitHub repository that will hold the agent-facing workspace.
3. Run the planned command inside the existing clone:

   ```text
   aoast init <path-to-that-clone>
   ```

4. Inspect the generated template, then commit and push it to the private repository.

`init` checks that the target path is a Git repository. It refuses to overwrite unexpected files and
makes no network call. The exact generated file list and the packaging or installation method are
not decided yet.

After `init`, the clone contains the template for the agent-facing Python tool, runtime `AGENTS.md`,
skills, a manifest, and user data locations described in the [architecture](architecture.md). The
exact first-message text is not decided yet, but `init` prints the first message the user gives the
agent.

## Connect the agent

On the agent platform, connect GitHub to the always-on agent. Tell it to clone the private repository
and use it. The platform handles authentication and re-authentication.

The planned Codex Dots bootstrap is described in [bootstrap](bootstrap.md). The design assumptions
that a real Dots test must check are listed in [assumptions](assumptions.md).
