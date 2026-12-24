# Events reference

The agent loop reports progress through a callback passed as `on_event`:

```python
def on_event(kind: str, data) -> None: ...
agent = Agent(provider, tools, system_prompt, on_event=on_event)
```

| `kind` | `data` | Emitted when |
|---|---|---|
| `text_delta` | `str` | a piece of the model's answer arrived (streaming providers only) |
| `thinking_delta` | `str` | a piece of a thinking model's reasoning arrived (with `--think`) |
| `model_reply` | `Reply` | the model's message is complete (with or without tool calls); `Reply.usage` has the token counts, including `cache_read_tokens`, `cache_write_tokens` and `output_seconds` (generation time; 0 unless the provider reports it, as Ollama does), and `Reply.model` the model that answered |
| `model_call` | `int` | right before each model call; the number of messages being sent |
| `tool_call` | `ToolCall` | the model asked for this call (emitted before it is checked or run) |
| `permission` | `(ToolCall, Decision)` | the permission decision for a call: `Decision.action` is `allow`, `ask` or `deny`, `Decision.reason` says why ([permissions](../user-guide/permissions.md)) |
| `hook` | `(event, ToolCall or None, HookResult)` | a [hook](../user-guide/hooks.md) answered, added context or failed; `event` is `user_prompt_submit`, `pre_tool_use` or `post_tool_use` |
| `tool_approved` | `(ToolCall, answer)` | the user said yes (`True`) or "always" to a question |
| `redacted` | `(ToolCall, [kinds])` | secrets were found and hidden in a tool result |
| `fix_proof` | `(command, "proved" \| "not proved", why)` | the request changed code after a test failed: whether the same test passes now, unchanged ([terminal](../user-guide/terminal.md#proof-that-a-fix-works)) |
| `limit` | `str` | a session limit was reached; the string says which |
| `context` | `ContextStatus` | before each model call: the estimated size of the conversation, the limit, and `level` (`ok`, `warn`, `critical`, `full`) |
| `microcompact` | `MicroResult` | the window was filling and old tool results were replaced by notes; `.cleared` lists them and `.saved` is the estimated tokens given back ([context](../user-guide/context.md#when-the-window-fills-clearing-old-results)) `.earlier_requests` is true when the results were those of requests before the previous one, cleared at the start of a request (`clear_old_requests`). |
| `compacting` | `int` | the harness is about to ask the model to summarise this many older messages ([context](../user-guide/context.md#summarising-the-conversation-compact)) |
| `compact` | `Compaction` | the older messages were replaced by a summary; `.removed`, `.before` and `.after` (estimated tokens), `.fenced` (marked untrusted), `.cut` (the model hit its output limit: the summary was clipped at a line and ends with a marker) |
| `compact_failed` | `str` | the model could not write a summary (an error, or an empty one); the conversation is unchanged |
| `rolling` | `Roll` | the rolling summary moved ([context](../user-guide/context.md#summarising-in-the-background-the-rolling-summary)): `.what` is `digest` or `chapter` (written in the background; reported at the start of your next turn, from the turn's own thread) or `rolled` (the conversation started again from the summary; a `compact` event comes first); `.tokens`, `.summary` (what the summary holds now) and `.cap` are estimated tokens |
| `message` | `Message` | a message was added to the conversation (your request, the model's reply, a tool result), after it was added; a saved chat writes it down ([chats](../user-guide/chats.md)) |
| `todos` | `list[{content, status}]` | the agent wrote its todo list; the whole list, for an interface that shows it ([todo](../user-guide/todo.md)) |
| `subagent` | `(name, "start" \| "tool_call" \| "end", data)` | a [sub-agent](../user-guide/sub-agents.md) started (data: its task), called a tool (data: the `ToolCall`), or finished (data: `{calls, tokens, seconds, stop}`). Its other events are counted and audited but not sent |
| `task` | `("ended", Task)` | a [background task](../user-guide/background-tasks.md) ended; `Task` has `id`, `command`, `status`, `code`, `describe()` |
| `subagent_approval` | `(bool, str)` | with `subagent_approval: "parent"`, the main agent answered a sub-agent's routine permission question: approved or not, and a one-line description. |
| `notice` | `str` | the harness told the model, between steps, that something happened while it was busy (a background task ended, or a file it read was changed by something other than edit_file or write_file: a command, the user, another program; the note carries a short diff) |
| `overflow_retry` | `str` | the provider said the prompt was too long for the window (our estimate was low): the harness estimates higher from now on, made room (cleared results and/or summarised) and asks again, once per step; the string is the provider's error |
| `continue` | `int` | the model's reply was cut off by the output-token limit, so it was asked to carry on where it stopped (at most twice per request); the number is how many times so far. The parts are joined into one answer |
| `nudge` | `str` | the agent tried to finish with something still open (todo items, a call typed as text, a file it only said it saved, changed code that wasn't run) and was sent back to work (at most twice per request); the string is the note it was given |
| `recovered_call` | `ToolCall` | the model typed this call as text; it is now run as a real call, permission check included, and what the reply said after it is dropped from the conversation |
| `saving_code` | `ToolCall` | the model showed the code of a file you asked for without saving it, so the harness makes this `write_file` call itself; it asks like any other |
| `not_run` | `str` | the request ended with a call that was only typed, or a file that was only claimed; the string is the warning to show after the answer |
| `specialist` | `(role, step, call, outcome)` | with `specialists` on, one call of a plan step's Builder or Fixer ended: its role, the step number, the call number (at most 4) and what became of it (`ok`, `again: why`, `failed: why`) |
| `specialist_tick` | `(role, step, call)` | a specialist's reply is being written (every few pieces); nothing to show, it lets Esc and the page's Stop land in the middle of a call. Its text is never sent as `text_delta` |
| `rolled_back` | `int` | a turn that failed was undone; the conversation now has this many messages after the system prompt |
| `fresh_retry` | `int` | a plan step failed the same way twice and starts again: the conversation was cut back to the step's first request (this many messages after the system prompt). The saved chat records it like `rolled_back`; the page shows nothing but the info line |
| `interrupted` | `int` | a turn that failed or was stopped (Ctrl+C) had already run a call that changes things, so it was kept instead of rolled back; the number is how many open calls were answered with "may or may not have run", and a note to the model follows. Replaces `rolled_back` for that turn |
| `tool_refused` | `(ToolCall, str)` | the permissions denied a call (a deny rule, plan mode, a path outside the workspace); the string is the reason |
| `tool_denied` | `ToolCall` | the user answered no; the model receives a denial message instead of a result |
| `tool_result` | `(ToolCall, str)` | after every call, run or not; the string is exactly what the model will read |
| `advisor` | `str` | the [advisor](../user-guide/advisor.md) reviewed the conversation: `"no_change"`, or the correction it gave the agent |
| `turn_end` | `None` | `run()` is returning, however the request ended (an answer, a stop, a limit, an error, Esc or Ctrl+C). The session writes it to the saved chat so a resume can tell a finished request from one cut off by a crash ([chats](../user-guide/chats.md#a-request-that-never-finished)). It is not sent to the screen or the audit log |

## Stop reasons
After `run()` returns or raises, `agent.stop_reason` says why the turn ended:

| Value | Meaning |
|---|---|
| `completed` | the model gave a final answer |
| `max_steps` | the step limit was reached first |
| `stuck` | the model made the same call four times with the same result, or got the same error four times in a row (whatever it changed) |
| `loop` | the model kept repeating itself after being stopped and told twice |
| `max_tokens` | the final answer was cut off by the output-token limit |
| `context_full` | the conversation wouldn't fit the model's window, so the model wasn't called ([context](../user-guide/context.md)) |
| `limit` | a session limit (tool calls, cost, tokens, minutes) was reached; the model wasn't called again |
| `blocked` | a `user_prompt_submit` hook refused the message; the model was never called and nothing was added to the conversation |
| `cancelled` | Ctrl+C (`KeyboardInterrupt`); the turn was rolled back |
| `error` | an exception (e.g. the model server failed); the turn was rolled back |

While a reply streams, `text_delta` events arrive in order and always before that reply's
`model_reply`. Text the model writes *before* asking for tools is streamed too.

When one reply contains several calls, `tool_call` is emitted for every call in a batch
before the batch runs, and `tool_result` for each afterwards, in the order the model asked.
All events are emitted from the thread that called `run()`, and every question to the user is
asked from it too: the calls of a batch are checked and decided first, then the allowed ones run.

Handlers must not raise: an exception in a handler aborts the turn (and rolls it back).
