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

The repository is design-only until the implementation specification lands. The static-analysis gates
are planned in spec 2, not existing checks: ruff, mypy, bandit, Sonar, CodeScene, Semgrep, and gitleaks.
This page makes no claim that any of those gates has produced a measured result.

## Written context

The design is recorded in locked specifications and the pages linked from the [README](../README.md).
SALTMDB memory carries working decisions, constraints, and lessons across agent sessions; it is private
working context, not repository source. Repository commits contain no SALTMDB memory content.

The [architecture](architecture.md), [getting-started](getting-started.md), and [bootstrap](bootstrap.md)
pages describe the product design. The builder rules in [`AGENTS.md`](../AGENTS.md) apply to this source
repository; the runtime `AGENTS.md` is a separate file that the generated template will carry.
