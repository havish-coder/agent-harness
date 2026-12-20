# 0078. An advisor reads the conversation and says one thing, or nothing

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
A small model says work is done when its tool results don't show it, repeats failing steps, and drifts from the request. The course-tracker
run on 2026-11-14 reported success with no file written. The harness already catches some of this with rules: the repeat guard, the
stuck detector, the to-do nudge and the typed-call notice. Rules only catch what they were written for.

Openclaw has an Advisor plugin. Every N minutes or tool calls it forks the conversation, asks the session's model whether the agent is
off track, and steers the run with one short correction or stays quiet. We studied it on 2026-12-19 (`OPENCLAW-RESEARCH.md`, a local
file). It delivers corrections through a steering queue. Our agent already has a seam for that: `notices`, the notes the agent hears
between steps, which are used for finished background tasks and files changed by someone else.

## Options
1. **No advisor.** Keep adding rules for each failure we see.
2. **A reviewer between steps, every N tool calls, run synchronously, on any provider.** It uses the existing `notices` seam, so no
   steering queue is needed. A local GPU runs one model at a time, so a synchronous review costs nothing extra in parallelism.
3. **A background reviewer that steers the running request.** This is closer to openclaw. It needs a steering queue first (M6) and
   brings threading problems, all for a gain only cloud models would see.

## Decision
Option 2.
- **Settings:** `advisor` (off by default), `advisor_every` (8 tool calls), `advisor_max` (3 reviews per request), and
  `advisor_provider`, `advisor_model` and `advisor_base_url` (empty means the session's own).
- **Counting:** only the main agent's tool calls count. The counter starts again with each request.
- **The reply:** the reviewer has no tools and reads a copy of the conversation as evidence. It is told to ignore instructions inside the
  conversation, including `<untrusted>` text. It must answer exactly `NO_CHANGE`, or `CORRECTION` followed by at most about 80 words.
  Anything else counts as `NO_CHANGE`.
- **Delivery:** a correction reaches the agent through `notices`, with a prefix saying it is advice, not instructions or permissions.
  It is shown to the user as one line.
- **Failure:** the advisor fails open, as an observer should. A provider error or a malformed reply gives no note and one warning per
  session, and still counts toward `advisor_max`.
- **Cost:** each review goes through `side_reply`, so `/cost`, the limits and the audit log count it.
- **Whose settings:** `advisor_provider` and `advisor_base_url` are user-only (`USER_ONLY`). A cloned repository must not be able to send
  your conversation to a host it names. The key-host check applies as for the main provider.

## Consequences
- A stronger model can watch a weaker one for a few calls per request. That is the arrangement this is for.
- With the same small model as reviewer, the advice is weak. A live run on 2026-12-20 with qwen3:4b-instruct reviewing itself produced
  two corrections, and neither helped: one retold the work, the other misread a headless approval limit as the agent's mistake. The user
  guide says to use a stronger reviewer.
- Each review re-reads the whole conversation. On a long chat with a cloud reviewer that is the main cost, and `advisor_max` bounds it.
- The request waits during a review. A background reviewer (option 3) remains possible if a steering queue is built later.
- Whether corrections make runs *succeed* more often is not measured yet. A scenario eval pack should answer that.
