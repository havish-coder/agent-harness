# 0076. Think to plan, build without it, and no last check when every step is proved

- **Status:** Accepted
- **Date:** 2026-12-18

## Context
Stage F's runs (qwen3:4b-instruct, specialists on) took 49 and 57 minutes for the mini GitHub request. In the first: planning 3 minutes, the split and the
Tester 1, building the 10 steps 37 (6 compactions, retries), the model's last check 8. The owner wants the harness to work the way Claude Code and Codex do,
speed first, and decided (18 December 2026): G-D2, a thinking model plans and an instruct model builds; G-D3, a 64K window by default (a user setting, not code);
G-D4, the specialists stay, off. Measured on the direct engine: `qwen3:4b-thinking` keeps its reasoning out of the answer (`reasoning_content`) and makes clean
tool calls, at 27.8 tokens a second warm, but it can think for 1,500 tokens on a one-line task.

## Decision
- **`plan_model`** (default none): entering plan mode switches the chat to it, leaving plan mode switches back to the model it replaced. The setting `model`
  isn't changed. A `/model` while planning clears the way back, so the user's choice stays. A model that can't be built gives a warning, and the chat stays where
  it is. The plan's split runs before the yes, so the thinking model makes it too.
- **The last check without the model when nothing is wrong:** when the steps are done the harness re-runs every proof that exited 0 (as the table always did).
  If every step was proved, every one still passes, and the coverage check found nothing of the request left out, the plan ends with the table. Otherwise the
  model gets `LAST_CHECK` with one more sentence naming the steps that fail now or have no proof.
- **Progress:** while the model writes, a `progress` event says "step k of n · writing · N tokens" ("thinking" while it thinks; no step outside a plan), at most once a second (the web server keeps
  only its last 5,000 events). A streamed piece counts as one token.

## Consequences
- A plan whose steps are all proved saves the last check (8 minutes in the run above). It is only as good as the proofs: a proof that checks only that a command
  doesn't crash lets a wrong program through, so the expected part (`prints`, `creates` ...) matters more now.
- Each switch on the direct engine restarts it: about 15 seconds when plan mode starts and again at the yes.
- The terminal shows the count only while the answer streams, not while the model thinks (the spinner's line is in use); the web page shows both.
- Starting in plan mode (`--mode plan`) doesn't switch: only a change of mode does.
