# @@REPO_NAME@@

This is the long-term memory of an always-on agent. It is a Git repository managed by the `aoast`
tool: every note is a Markdown file in `memory/`, and the agent reads and writes notes only through
the tool, which also commits and pushes. You can read the notes in any editor.

## Give it to an agent

Tell the agent this first message, in its own words or as it is:

```
@@FIRST_MESSAGE@@
```

## Switch agents

Give the new agent the same message. The repository keeps the memory; nothing is tied to one agent.

## Do not edit

`aoast` and everything under `.aoast/` except `config.toml` belong to the tool. This README, the
config and the notes are yours.
