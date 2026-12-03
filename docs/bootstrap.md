This page describes the Codex Dots bootstrap block and the assumptions that surround it.

## Scope

Codex Dots is the first target. Other always-on agents are not built or tested in the first
version, and the design is not Dots-specific except for the bootstrap.

## The block

Dots keeps custom instructions in a Dots-specific setting, separate from ChatGPT's setting and
from repository files. Dots can replace one marked section and keep the rest; saving is a
whole-document update that the user approves. These facts are reported by Dots, not tested.

The block is short: clone or pull the private repository, then run `aoast`. The tool prints the
rest. Putting “read this first” in each scheduled task that needs the repository is platform
advice from Dots.

As reported by Dots and not tested, a cold wake gives Dots the scheduled task, its saved
directions, and its standing guidance; a checkout is not necessarily attached or read. So the
instruction says to clone or pull first.
Clone and pull are the one use of raw git by the agent; every memory operation after that goes
through the tool.

As reported by Dots and not tested, writes outside the workspace need approval and the workspace
does not, so the clone, the index, and the config live inside the repository directory and nowhere else in the home directory.

The built-in memory holds a short pointer to the repository. Whether it survives a VM wipe and
what its capacity is are unknown.

The custom-instruction length limit is about 5000 characters; this is an unverified assumption. The
first message is fixed by the template (see [getting started](getting-started.md)); the printed guide
lists the commands that exist.

See [assumptions](assumptions.md) for the status of the Dots assumptions and
[architecture](architecture.md) for the private-repository layout.
