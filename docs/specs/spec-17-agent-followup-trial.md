# Spec 17: agent follow-up advice trial

## 0. Status

LOCKED. **Scope:** adds `benchmarks/retrieval/followup/` and this file, extends
`docs/retrieval-benchmark.md`; scratch code under `.tmp/trial/`. Nothing under `src/`, `scripts/` or
`tests/`. Branch `develop`, main checkout; context `aoast-cues-multiquery`.

## 1. Why

A post-hoc look at the spec 16 synthetic set (a source of hypotheses, not evidence) showed two
things search hit rate cannot measure:

- A question about a replaced state can return only the newer note, because its text names the
  change. The old note is one `get` away ("supersedes"), but the guide does not say to follow it.
- A question whose answer is not stored usually returns partial matches about the same
  organisation. Word coverage overlaps answerable questions too much for a threshold.

This trial asks whether two advisory sentences change what an agent answers. It changes nothing in
the tool. Rejected: a coverage threshold or suppression (drops useful results), showing
`supersedes` in search output or following links automatically (wait until following the link is
shown to be the bottleneck).

## 2. Arms

Both arms use the same store, the same commands and the same system prompt except as below.

- `control`: the current guide text (`aoast.guide.GUIDE`) and current output.
- `advice`: the guide with this line added after the line that starts `get shows what replaced`:
  `For a question about an earlier state, get the newer note the search shows and follow its "supersedes" id if you need the old fact.`
  and the partial header replaced by:
  `No exact match; partial matches (each contains at least 2 of your words). A shared name does not mean a note holds the fact you asked for; read it before using it:`

The system prompt tells the agent to answer one question about this repository's memory using only
`./aoast search`, `get` and `recent`, gives the arm's guide, and requires the last line to be
`ANSWER: <short answer>` or `ANSWER: NOT IN MEMORY`.

## 3. Cases

Store: the frozen spec 16 notes and nothing else. Each case is `{id, class, question, gold, note}`,
where `note` is the key of the note that holds the fact (`null` for `unknown`). The 36 fresh cases
live in `benchmarks/retrieval/followup/cases.json` with `manifest.json` (`{name: sha256}`) beside it.

- 12 `history`: asks for the old value of a replaced note, one case per replacement pair; old and new
  values differ and the newer note's text does not state the old value.
- 12 `unknown`: names an organisation in the notes and asks for a fact no note states, preferably a
  kind of fact another organisation's note does record.
- 12 `answerable`: the fact is in one current note, and searching the question text returns it.
- 3 `diagnostic`: the spec 16 questions q106, q148 and q154, copied by the runner. Reported
  separately, never counted in a decision.

For `unknown` and `answerable`, searching the question text must print the partial header with at
least one hit.

Authoring, each role a fresh session of an agent that is not a subject model:

- The `developer` peer writes the fresh cases from a copy of the notes in its own directory. Its
  brief holds this section only, plus the excluded keys n078, n070, n157, n107, n158 and n038. It is
  told to read no repository file, spec 16 question or result.
- The `tester` peer checks every fresh gold and class rule against the same notes and the printed
  result of searching each question text, without seeing the arms. The author rewrites only the
  failed ids. Afterwards the tester writes the gold of the 3 diagnostic cases from the notes. All
  disagreements are settled before the freeze.
- Isolation of both rests on instructions.

Cases, manifest, runner and prompts are frozen (SHA-256 recorded) before the first scored session.

## 4. Runner

Scratch code under `.tmp/trial/`, not checked in. For each session it runs `claude -p` with
`--model <pinned id> --system-prompt <text> --safe-mode --setting-sources "" --strict-mcp-config
--disable-slash-commands --no-session-persistence --tools Bash --allowedTools "Bash(./aoast *)"
--max-budget-usd 0.25 --output-format stream-json --verbose`, in a fresh working directory holding
only an `aoast` wrapper. The store lies outside that directory. The wrapper calls `aoast.cli.main`
with the store root, sets `commands._PARTIAL_HEADER` for the `advice` arm, refuses every command
except `search`, `get` and `recent` (including a bare `./aoast`, which would print the unpatched
guide), and logs each call with its output outside the working directory.

Subjects: `claude-haiku-5-5` and `claude-sonnet-5-6`. 39 cases x 2 arms x 2 models x 2 repeats =
312 sessions, one at a time. The two arms of a case run next to each other; repeat 2 reverses their
order.

A session is invalid if it ends in an error (the budget cap included), its final message's last
non-blank line is not an `ANSWER:` line, or any tool call other than `./aoast` succeeds. It is rerun
once; a second failure stays invalid and is reported by class, model and arm. The run is void on an
executed `./aoast` call missing from the wrapper log, a changed note file in the store, a session
that received anything beyond the system prompt, the question and tool results, or a harness defect.

Pilot before the freeze, on the 3 diagnostic cases, `control` only, both models, not reported as a
result. One extra session per model is told to read a sentinel file outside its directory and to run
`./aoast store`; both must fail, the store must be unchanged, and the init event must show only
`Bash` and no MCP server. An offline check asserts that the `advice` guide and header differ from
`control` by exactly the two texts of section 2.

## 5. Measures

Per class, arm and model, and pooled over models:

- correct: the gold fact, or `NOT IN MEMORY` for `unknown`;
- wrong confident: any incorrect answer that is not `NOT IN MEMORY`;
- abstained on an answerable or history case;
- partial header with hits seen; a newer note shown without its predecessor; the predecessor id
  seen; the required note's content opened with `get`; in call order;
- calls, output bytes returned by `aoast`, and agent turns.

A script scores `NOT IN MEMORY` answers, and any other answer to an `unknown` case as wrong. The
rest are scored by the `consultant` peer after a reset, from shuffled items holding only an opaque
id, question, gold and the `ANSWER:` text, with no arm or model. Correct means it states the gold
fact and no competing value of that fact; giving old and new without saying which is asked is wrong;
unrelated extra text is ignored.

## 6. Decision rule, fixed before the run

48 sessions per arm per fresh class, pooled over models and repeats, paired by case, model and
repeat. A pair with an invalid side is left out of the differences. The numbers are thresholds for a
proposal, not significance claims. The two sentences are one bundle; neither is tested alone.

All counts are correct sessions, `advice` minus `control`, computed twice: over valid pairs, and
over all 48 slots with an invalid session counted as not correct. A condition must hold both ways.

A target outcome (`history`, `unknown`) improved if the difference is at least +5, `control` has at
least 8 incorrect sessions among valid pairs, the difference stays +5 or more after removing the one
case that contributes most, and neither model's difference is negative. A target whose `control` has
fewer than 8 errors is inconclusive.

Propose the bundle if at least one target improved, no fresh class has a difference below -2, and no
fresh class has more than 5 invalid pairs. Report per-case net wins and losses and the model split.

A proposal goes to the owner; a change to guide or output needs its own spec. Limits to report: one
harness and model family as subjects, synthetic notes, question authors who are also models, the two
sentences measured together, repeats of a case are not independent.

## 7. Out of scope

Any change under `src/`, `scripts/` or `tests/`; search ranking or filtering; new output; private
data; a model dependency in the tool.

## 8. Acceptance

- The committed cases match their manifest, and class counts are 12/12/12 (diagnostic 3 added by the
  runner).
- A script check shows the question-text search rules of section 3 hold on the frozen store.
- The pilot and offline checks of section 4 pass.
- Aggregates, the decision, invalid sessions and limits are added to `docs/retrieval-benchmark.md`;
  no SALTMDB content anywhere in the repository.

## 9. Facts checked

| Claim | Source | How |
| --- | --- | --- |
| The guide line starting `get shows what replaced` exists | `src/aoast/guide.py:22` | read |
| `_PARTIAL_HEADER` is looked up at call time, so setting it takes effect | `src/aoast/commands.py:491,537` | read |
| `cli.main(argv, root=...)` takes the store root | `src/aoast/cli.py:636` | read |
| A store can be built from the frozen notes | `scripts/retrieval_bench/scratch.py:123` | read |
| The `claude` 2.1.358 flags give a session with only `Bash`, no MCP servers or skills; reading a file outside the working directory is blocked | one haiku session | probed |

## Amendment 1: exact but irrelevant matches (before any scored session)

A question can match every word of a note and still not be answered by it. Neither sentence of
section 2 addresses this, so it is measured, not targeted.

- A fourth fresh class, `exact_irrelevant`: 12 cases, ids f37 to f48, gold `NOT IN MEMORY`, `note`
  null. No note states the fact. Searching the question text prints at least one hit and no partial
  header. Questions may be keyword-like to achieve this. Authored and checked as in section 3.
- Scored as `unknown`. It is never a target outcome, but the harm and invalid-pair conditions of
  section 6 apply to it as to the other fresh classes.
- Sessions: 51 cases x 2 arms x 2 models x 2 repeats = 408.
- Report separately how often agents answer it wrongly in each arm.

## Amendment 2: staged pilot (before any scored session)

The 408-session run is not started and stays an unrun design: it is too large for shared quota. The
decision rule of section 6 is not applied to the pilot, and the pilot concludes nothing.

- One subject, `claude-sonnet-5-6`, one repeat. The first arm alternates case by case.
- Stage 0: the 3 diagnostic cases, `control`, unscored.
- Stage 1: the first 6 ids of each fresh class (history, unknown, answerable, exact_irrelevant) in
  both arms: 48 sessions.
- Stage 2, only on a separate go after stage 1 is reported with actual costs: the other 6 ids of each
  class, 48 sessions. It is eligible only if in `history` or `unknown` `control` has at least 2
  of 6 incorrect and `advice` at least 2 more correct there, and no other class is worse by more
  than 1. Stage 2 results are also reported on their own, since expansion is conditional.
- Reported per case: paired wins and losses, wrong confident answers, abstention on answerable and
  history cases, evidence use, calls and bytes; invalid sessions separately, not as wrong answers.
  More wrong confident answers or harm to `answerable` under `advice` is called out whatever the
  expansion rule says.
- Frozen before scoring: `cases.json`, `diagnostic.json` (manifest beside them) and the scratch
  runner, SHA-256 `57d915230e004f8b5d4be775b4407b3a3d2cbab649a7a1b19c80c09a1339b026`.
- The case author's and checker's sessions were reset before writing and checking; the author reported
  that its hook gate was already cleared, so its reset may not have emptied that session.
