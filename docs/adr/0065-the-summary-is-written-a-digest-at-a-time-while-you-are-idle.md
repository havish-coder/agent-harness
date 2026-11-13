# 0065. The summary is written a digest at a time while you are idle, and the conversation starts over from it

- **Status:** Accepted
- **Date:** 2026-11-13

## Context
Compaction ([ADR 0036](0036-summarise-when-clearing-is-not-enough.md)) asks the model for a summary when the window is already full.
On the target machine (qwen3:4b-instruct, RTX 3050 4 GB) the model decodes about 10.5 tokens a second and reads a prompt at about
1,250 tokens a second, so a 3,000-token summary is five minutes of waiting at the worst moment. Measured on Ollama: a request that
appends to the previous request's messages re-reads only the new tail (43 tokens, 0.19 s); a request that changes an early message
re-reads everything after it. The user's design: past a threshold, send only `[system][summary][last exchange][new prompt]`.

## Options
1. **Summarise earlier, all at once** (at 60% instead of 100%). The same wait, only sooner.
2. **Summarise in the background, in one piece.** One long generation holds the model; a message that arrives meanwhile waits or throws it away.
3. **A digest at a time while idle**, each the conversation as it stands plus one appended note (cache reuse), folded into chapters
   when they outgrow their share, and used by a rollover at the start of a turn.
4. **A second small model for summaries.** More to install and load on a 4 GB card.

## Decision
Option 3, in `harness/context/rolling.py`.
- **Threshold.** The conversation's tokens (user, agent, results) over the room it has (limit minus system prompt and tools). Rolling
  starts at `rolling_threshold` (0.6); digests start at half of it, so they exist before they are needed. The summary may use
  `rolling_share` (0.12) of the window; no single generation more than 80% of the reply reserve.
- **Anchor.** Digests are anchored on `Message.checkpoint`, the id each turn's first message already carries, plus the identity of
  `messages[1]`. Positions shift on compaction, rewind, reset and resume; an anchor that no longer matches drops the digests. After any
  compaction the summary becomes the first "chapter", so a second rollover still carries the first summary.
- **Rollover** in `Agent.run` before the turn's first call, through the helper `compact()` now shares (`replace_head`), so the
  `compact` event, saved chats, replay and the audit log are unchanged. It needs no model call; if the digests don't reach the last
  exchange it does nothing and the old path (clear results, summarise when full) applies.
- **One lock.** `Session.gpu_lock` (a re-entrant lock) is held by `handle_line`, which both the terminal and the web worker go through,
  by the web worker's actions, by the journal checkpoint, and by each digest. The web server had no model lock to reuse: `WebApp.lock`
  guards the queue and is held for microseconds, and holding it for a turn would make `/api/send` block instead of queueing.
- **Cancelling.** A new message sets the job's stop event and takes the lock. The job stops reading its stream and closes it, which
  closes the connection so Ollama stops. Nothing half-written is kept. The job calls the unwrapped provider, so a retry wait can't
  hold the lock.

## Consequences
- A long conversation costs no pause at the threshold; the price is idle-time generation (heat, and a busy GPU that the next
  message waits for until the digest's next token arrives).
- Digest requests are as long as the conversation, but cached. On a server without prompt caching each digest re-reads everything.
- A server busy reading a long prompt can't be interrupted, so cancelling waits for the first token. Providers that can't stream can't
  be stopped half-way.
- Once chapters form, digests are summaries of summaries; detail is lost as in any summary, and the harness doesn't check them.
- Digest and fold calls are counted in `/cost` and the limits but bypass the UI's `model_reply` display. The `rolling` event is raised at the
  start of the next turn, from the turn's thread: the terminal's line editor (prompt_toolkit, without `patch_stdout`) would be garbled by
  a print from the digest thread while you type.
- A fold is an appended note like a digest (same system prompt, same tool definitions), not a separate short request: a request with a
  different start would make the server read the whole conversation again at the next turn.
