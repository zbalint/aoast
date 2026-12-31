This page explains how agents build `aoast` under a human owner's direction; it reports process, not measured results.

## Roles and review

A human owner sets the direction and decides what is released. AI agents work in four roles:

| Role | Responsibility |
| --- | --- |
| Architect | Writes and locks specifications, assigns work, reviews the result, and commits accepted work. |
| Developer | Implements one locked specification and leaves changes uncommitted. |
| Tester | Independently checks the diff against the specification and runs fresh checks; it does not permanently change production files. |
| Consultant | Answers bounded design or specification questions read-only. |

Specifications live in [`docs/specs/`](specs/). They are reviewed before they are locked. A developer
who finds a contradiction stops and reports it for adjudication rather than inventing a resolution.
The tester is independent of the developer; the architect performs the final review before accepting
a change.

## Checks

Tooling and CI exist from spec 2; `init`, `store`, `edit`, `get`, `archive`, `unarchive`, `supersede`, `relate`, `unrelate`, `task` (spec 9), `search`, `recent`, `usage` (specs 10, 11), `check`, `config`, git sync, the lock, and the printed guide exist. The repository gates include ruff,
mypy, bandit, pip-audit, deptry, Sonar, CodeScene, Semgrep, and gitleaks. The repository has end-to-end tests that drive the installed launcher against a local Git origin. This page makes no claim
that any gate has produced a measured result.

## Written context

The design is recorded in locked specifications and the pages linked from the [README](../README.md).
SALTMDB memory carries working decisions, constraints, and lessons across agent sessions; it is private
working context, not repository source. Repository commits contain no SALTMDB memory content.

The [architecture](architecture.md), [getting-started](getting-started.md), and [bootstrap](bootstrap.md)
pages describe the product design. The [retrieval benchmark](retrieval-benchmark.md) documents how
search accuracy is measured. The builder rules in [`AGENTS.md`](../AGENTS.md) apply to this
source repository. The private repository the tool generates has no `AGENTS.md`.
