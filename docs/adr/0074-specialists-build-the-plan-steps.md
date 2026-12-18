# 0074. A Builder and a Fixer, each in a clean chat, build the plan steps that have a harness proof

- **Status:** Accepted (behind the `specialists` setting, off by default until the scored runs of stage F compare it with stage D)
- **Date:** 2026-12-18

## Context
With ADR 0068 and 0073 the main agent builds each step inside one long conversation that holds the request, the plan, every earlier step and their output. On
the 4B model that conversation is the problem: it fills the window, the model mixes steps up, and attempt 6 spent most of its calls on what earlier steps left
behind. The owner's idea (PIPELINE section 7, step 4) is specialised helpers that each see only what their job needs. D4: the Tester and the Builder see the
step only, not the request. A read-only review of the first design found 15 problems; the ones that shaped this record are named below.

## Decision
- **Builder:** a clean chat with the step text as the split made it and the file as it is now; no tools. It answers with a ```python block; the harness takes the
  last block that parses and merges it with the stage C merger (a new file is written whole). The merger's "the new one no longer handles ..." warning is a
  refusal here, because the helper can't be asked to read a warning.
- **Fixer:** after a failed or broken harness proof, a clean chat with the failure report, the step's Add line and the code that matters (the whole file up to 150
  lines, else `main()` and the definitions the report and the step name). D4 doesn't bind it: a "broke step N" is in code the Builder never sent. Two tries,
  each a merge and the proof again. Then D3's undo, as for the main agent's steps.
- **Runner** (`harness/specialists.py`): at most 4 calls per helper, each a fresh message list. Calls are streamed, because only streaming reports a reply that
  repeats itself, and Esc or the page's Stop land between pieces. A loop, a cut-off reply or a model error is one failed call; four model errors in a row stop
  the plan. Each call checks the limits first, runs under the session's GPU lock, is paid for and audited, and never enters the main conversation.
- **Writes** go through `Permissions.decide`, the hooks and the user, like the main agent's. A no stops the plan; `after_plan` then never answers "carry out the
  plan". The helpers' reads are recorded apart from the main agent's (as a sub-agent's are), and afterwards the main agent's stamp for the file is dropped, so it
  re-reads before it edits. One file-history turn per step.
- **Taint:** a file shown to a helper counts as read (T31) only if it existed when the plan was approved.
- **Evaluation:** `scripts/minigit_eval.py --specialists/--no-specialists`; it also keeps and judges the program as it was before the last check, so the score
  says what the steps built, not what the main agent's last check changed.

## Consequences
- Off by default. Stage F runs 3 scored runs with it and 3 without (owner's decision D5); the default follows the result.
- A helper sees less than the main agent: a step that leaves out a command or a format of the request can't be built from it. The coverage check of stage E2 is
  for that.
- `/rewind` can't cut the conversation at a specialist step (no message of the chat belongs to it); `/undo` works per step.
- A file with a syntax error can't be merged into: the Builder's calls are refused and the step fails.
- Web Stop doesn't land while the retrying provider waits between attempts.
