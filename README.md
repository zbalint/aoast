# aoast

`aoast` is a source repository for generating a private, Git-backed workspace for an always-on
agent. It ships the planned `init` and `upgrade` commands and the template that the agent uses for
memories, tasks, projects, and skills.

**Status:** design only, no code yet.

## Flow

1. On your machine, clone `aoast`. Create a private GitHub repository, clone that repository, and
   run `aoast init <path-to-that-clone>`. Commit and push the generated files.
2. On the agent platform, connect GitHub to your always-on agent. Tell it to clone the private
   repository and use it.

A connected GitHub account on the agent platform is a prerequisite. The platform owns credentials
and re-authentication; `aoast` stores and designs nothing for them.

The first supported agent is Codex Dots. Claude Duet, Muse, Grok Bot, and other always-on agents
are out of scope for the first version.

## Docs

- [Getting started](docs/getting-started.md): the planned setup flow and `init` behavior.
- [Architecture](docs/architecture.md): the private repository, memory, and search design.
- [Bootstrap](docs/bootstrap.md): the planned Codex Dots instruction block.
- [Assumptions](docs/assumptions.md): assumptions and how a real Dots test could check them.
- [How this is built](docs/how-this-is-built.md): the agent roles and review process.
