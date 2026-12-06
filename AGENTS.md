# AGENTS.md

These conventions apply to anyone changing this source repository. Read [docs/architecture.md](docs/architecture.md)
for the design and [docs/specs/](docs/specs/) for locked specifications before making a change.

## Commands

Run these commands before reporting work done:

- `./verify`
- `scripts/prepush-fast.sh`

## Priorities

Performance and accuracy are the top priorities for the tool. When a design or implementation
choice trades them against convenience or feature count, choose performance and accuracy. Back a
claim about either with a measurement or a test, not an assumption.

## Code hygiene

Leave no dead, unused, or unnecessary code in the repository. Remove code the moment nothing needs it,
and keep one copy of anything shared.

## Workflow

- Work on `develop` or a feature branch.
- Never modify `master` without the owner's explicit permission naming that action.
- Developers and testers leave changes uncommitted.
- Only the architect commits accepted work.
- Stop and report a material contradiction in a locked specification; do not invent a design decision.
- Every spec that adds or changes a command adds an end-to-end scenario to `tests/test_e2e.py` that runs it through the launcher.
- Put scratch files (logs, drafts, probe output, scratch copies) in `.tmp/` at the repository root, which is gitignored. Never use `/tmp` or an agent's own temp directory.

## Boundaries

- Keep secrets out of commits.
- Never commit SALTMDB memory content, including titles, excerpts, or copied snippets.
- The agent-facing tool is standard-library-only Python and makes no network call except Git.

The private repository the tool generates has no `AGENTS.md`; this file is for builders only.
