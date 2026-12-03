This page describes the planned Codex Dots bootstrap block and the assumptions that surround it.

## Scope

Codex Dots is the first supported agent. Claude Duet, Muse, Grok Bot, and other always-on agents are
out of scope for the first version.

Dots has a global instruction that both the user and the agent can edit. It is assumed to be limited
to about 5000 characters, shared with the user's own text. The `aoast` block is budgeted at 1500
characters; these limits are assumptions, not verified platform facts.

## The block

The block contains:

- a pointer saying which repository to clone and to read its `AGENTS.md`;
- a routing table mapping a trigger to a skill file.

Dots has no native skill loading, so the routing table replaces a skill description. The planned
`aoa.py routing` command (name provisional) prints the block with a version stamp and character count
and fails when the block is over budget. The agent may replace only the marked block.

The provider's builtin memory is expected to survive a VM wipe; only a short repository pointer belongs
in that memory. Whether Dots' global instruction survives a wipe, whether Dots reads `AGENTS.md` and
skill files on demand, whether it follows the routing table reliably, and whether it can edit only the
marked block are open assumptions. See [assumptions](assumptions.md).

## First handoff

`aoast init` prints the first message the user gives the agent. The exact message text and the
mechanism for delivering it are not decided yet. After the user connects GitHub, the agent is told to
clone the private repository and use it; the private-repository design is in [architecture](architecture.md).
