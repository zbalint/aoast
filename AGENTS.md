# AGENTS.md

These conventions apply to anyone changing this source repository. Read [docs/architecture.md](docs/architecture.md)
for the design and [docs/specs/](docs/specs/) for locked specifications before making a change.

## Commands

Run these commands for the repository checks when spec 2 lands:

- `./verify`
- `scripts/prepush-fast.sh`

They do not exist until spec 2 adds the tooling.

## Priorities

Performance and accuracy are the top priorities for the tool. When a design or implementation
choice trades them against convenience or feature count, choose performance and accuracy. Back a
claim about either with a measurement or a test, not an assumption.

## Workflow

- Work on `develop` or a feature branch.
- Never modify `master` without the owner's explicit permission naming that action.
- Developers and testers leave changes uncommitted.
- Only the architect commits accepted work.
- Stop and report a material contradiction in a locked specification; do not invent a design decision.

## Boundaries

- Keep secrets out of commits.
- Never commit SALTMDB memory content, including titles, excerpts, or copied snippets.
- The agent-facing tool is standard-library-only Python and makes no network call except Git.

This file is for agents and people building `aoast`. The shipped runtime `AGENTS.md` is a separate
file carried by the generated template for the always-on agent.
