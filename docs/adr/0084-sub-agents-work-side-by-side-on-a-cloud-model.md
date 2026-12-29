# 0084. Sub-agents work side by side on a cloud model, and only their waiting overlaps

- **Status:** Accepted (amends [0045](0045-sub-agents-share-permissions-not-conversations.md) and [0080](0080-a-batch-of-sub-agent-jobs-runs-in-turn-and-each-answer-is-checked.md))
- **Date:** 2026-12-29

## Context
Sub-agents ran one after another. On a local GPU that costs nothing: it runs one model at a time. A cloud model answers several requests at once, so
three independent questions took three times as long as they had to. ADR 0080 named what stood in the way: the model lock, the record of files read
(swapped while a sub-agent runs), and one slot for questions. There were more: the audit log's hash chain, the counters for cost and limits, the
terminal's screen, and Esc, which reaches only the request's own thread.

In two real sessions on a cloud model nearly all the time went into waiting for replies. Tools took almost none.

## Options
1. **Make everything thread-safe**: locks or thread-local copies in the workspace, limits, costs, audit log, hooks, screens and approvals. Each
   tool added later has to keep to it, and a miss is a rare, silent fault.
2. **Read-only agents only.** Safer than option 1, but the shared state is the same, and `worker` jobs gain nothing.
3. **Only the waiting overlaps.** A sub-agent's thread works while it holds a baton and lets go of it while it waits for the model.
4. **Rewrite the agent loop with asyncio.** The same effect as option 3, for a change to every caller.

## Decision
Option 3 (`opengo/parallel.py`).
- **The request's thread runs everything that acts**: tools, hooks, questions, the screen, the audit log. A sub-agent's thread hands these over and
  waits. So Esc and the page's Stop work as before, a running command is killed as before, and one question is asked at a time. It says which
  sub-agent asks ("explore 2").
- **The baton carries what is a sub-agent's own**: who is acting, and which files it has read. Both are put back whenever it takes the baton.
- **Two agents and one file:** tools never run at the same moment, and an edit is refused when the file changed since that agent read it. The second
  one reads it again. Nothing is overwritten.
- **Cancelled:** the request ends at once. A reply still on its way is dropped when it comes: its thread finds the baton closed and ends.
- **What runs together:** the jobs of a `delegate_batch`, and several `delegate` calls in one reply. The prompt and the tools' descriptions say so only
  when it is true.
- **When:** `parallel_subagents` is `auto`: 3 at a time when the model's *address* is on the internet, 1 for Ollama, LM Studio, or a server on this
  computer or a private network. A number from 1 to 6 sets it. The direct engine always takes one. It follows `/provider`.
- **A report is fenced as untrusted** when that sub-agent read something untrusted, not when one beside it did. This is counted per read now, so a
  source that was known before counts too.

## Consequences
- A job split in three took 14.8 s instead of 27.0 s in the real program, against a pretend model that needs 3 s for each reply. A real provider was
  not measured. The gain exists only when the main model splits the work: its own thinking is not faster.
- Slow tools don't overlap. Three workers that each run a long test suite wait for each other.
- Up to three replies are in flight when a limit is reached, so a session can end that much above it. The tokens of a dropped reply aren't counted.
- Three agents make three times the requests a minute. A rate limit (429) is waited out by the agent that got it, while the others go on.
- Two workers can still give each other a confusing world, such as a test run while the other has edited half of its files. The description tells the model
  not to split work that shares files.
