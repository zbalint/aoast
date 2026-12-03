This page describes the planned private-repository layout, ownership boundaries, and Markdown-backed memory search.

## Private repository

The private repository is the agent-facing workspace generated from `aoast`. It holds a standard-library-only
Python tool for Python 3.12 or newer, a shipped runtime `AGENTS.md`, shipped skills, a manifest, and the
user's memories, tasks, and projects.

The planned layout is:

```text
AGENTS.md              shipped, aoast-owned
skills/                shipped, aoast-owned
tools/                 shipped, aoast-owned (agent-facing Python)
.aoast/manifest.json   template version and file hashes
.aoast/index.db        gitignored FTS5 cache
memory/ tasks/ projects/   user data
```

Files owned by `aoast` are the tool, shipped `AGENTS.md`, and shipped skills. `aoast upgrade` may
overwrite those files. User data is never touched by `upgrade`.

The manifest records the template version and a hash for every owned file. An upgrade can warn about
a hand-edited owned file instead of overwriting it, and can run data-format migrations. The migration
format and the packaging or installation method are not decided yet.

There are two different `AGENTS.md` files: this source repository's builder rules, and the shipped
runtime rules for the always-on agent. The distinction is also noted in the repository [AGENTS.md](../AGENTS.md).

## Markdown source of truth

Markdown files in Git are the only source of truth. A memory is one Markdown file with front matter
for its title, type, tags, status, links, and timestamps. The first memory types are a proposal the
owner has not confirmed: fact, decision, issue, and preference. Events are an append-only working log,
and tasks are separate.

The tool builds a SQLite FTS5 index from the Markdown files. BM25 ranks results, with titles and tags
weighted above the body. The index is a gitignored cache: it is rebuilt when missing or stale, so a
wiped VM or fresh clone loses no source data. Content hashes detect staleness. Without embeddings,
retrieval depends on good titles, tags, and explicit links between memories.

The tool pulls before reading or writing and commits and pushes every write. Agents do not run raw Git
for memory operations. A failed push is reported loudly. Write-time checks enforce title shape,
required tags, and no secrets in the tool rather than leaving those checks to a skill.

How the core tier is stored is not decided yet. SALTMDB ideas carried over are memory title and content standards, supersede and revise instead of overwrite, memory as a lead not a fact, events versus durable memories, a small always-loaded core tier, and redaction on write.

Planned commands are `store`, `search`, `get`, `revise`,
`supersede`, `link`, `log-event`, `task`, `doctor`, and `routing`; these names are a plan, not a locked
interface.

See [bootstrap](bootstrap.md) for Codex Dots and [assumptions](assumptions.md) for the behaviors that
need a real test.
