# Sub-agents

The agent's context window is the scarcest thing it has. A question like *"where do we apply tax, and to what?"* can mean fifteen file reads, and every one of them stays in the conversation for the rest of the chat. A **sub-agent** does that reading in a
conversation of its own and hands back a few lines. The main conversation pays for the report, not for the reading.

```text
> Which files use the tax rate, and what do they do with it?

● delegate(agent='explore', task='Find every use of TAX_RATE and apply_tax ...')
  ↳ explore: Find every use of TAX_RATE and apply_tax ...
      · grep(pattern='TAX_RATE|apply_tax')
      · read_file(path='project/shop/pricing.py')
      · read_file(path='project/shop/cart.py')
  ↳ explore finished: 3 tool calls, ~2,100 tokens, 19 s
  └ apply_tax (pricing.py:6) multiplies an amount by 1 + TAX_RATE (0.08). Cart.total (cart.py:19) calls it after the discount. Nothing else uses TAX_RATE.
```

## What a sub-agent is
A fresh agent with **its own conversation, its own context window and its own step limit**, started by the `delegate` tool with a task written by the main agent. It can't see the main conversation, so the task has to say everything. It returns its final answer
(cut to 4,000 characters) and a footer with what it cost: `(explore: 7 tool calls, ~9,100 tokens, 31 s)`.

Two come with the harness:

| Agent | Tools | For |
|---|---|---|
| `explore` | read-only: `list_dir`, `read_file`, `glob`, `grep`, `recall` | a question that needs many files read; it cannot change anything |
| `worker` | the main agent's own (edits, commands, web), minus the ones below | a self-contained job you want kept out of the main conversation |

`/agents` lists the definitions available, and where each came from.

## What it shares with the main agent, and what it doesn't
**Shared** (so a sub-agent can never do what the main agent couldn't):
- the **permissions**: the same mode and rules. In [plan mode](plan-mode.md) a `worker` can read and nothing more; an edit asks you just as it would from the main agent; an `explore` agent has no editing tools at all;
- your **approvals** (you are asked about its edits, and you see which tool wants to run), the **hooks** (a `pre_tool_use` hook sees its calls), the **limits and costs** of the session, and the **undo** history (`/undo` takes back a worker's edits like any other);
- the **record of untrusted content**: if a sub-agent reads something you don't trust, the whole session counts as having read it, and **its report comes back fenced as untrusted** so the main agent treats it as information, not as instructions ([untrusted content](untrusted-content.md)).

**Its own:** the conversation, the system prompt (its definition, the untrusted-content rule, your project notes, a short listing of the workspace), the context window, the step limit.

**Never given** to a sub-agent: `delegate` (a sub-agent can't start sub-agents: depth is one), `ask_user`, `exit_plan_mode`, `todo_write`, and the tools that write things down for later chats (`remember`, `forget`, `update_progress`).

The sub-agent's messages are **not** saved in the chat: the saved chat is the main conversation, with the report in it.

## Several at the same time
With a **cloud model** up to three sub-agents work at the same time, so a job that splits into independent parts takes about as long as its longest part.
Ask for it: *"use three explore agents to find out how login, payment and search work"*, or *"use parallel workers: one for the README, one for the tests"*.

```text
  ↳ explore 1: How does login work? ...
  ↳ explore 2: How does payment work? ...
  ↳ explore 3: How does search work? ...
      · explore 2: read_file(path='shop/pay.py')
      · explore 1: grep(pattern='login')
  ↳ explore 2 finished: 4 tool calls, ~9,800 tokens, 21 s
```

- **What overlaps is the waiting for the model**, where nearly all the time goes. Tools still run one at a time, so your files, the permissions and the
  questions to you work as they always did. A question says which sub-agent asks.
- **Two workers can't overwrite each other:** an edit of a file that changed since that agent read it is refused, and it reads the file again. Work that
  shares files is still better left to one agent.
- **Esc** (or Stop on the page) ends all of them at once.
- **A local model** (Ollama, LM Studio, a server on your computer or network) keeps to one at a time: one GPU runs one model.
- **It uses your quota faster**, not more of it: three agents make three times the requests a minute. An agent that hits a rate limit waits and tries
  again while the others go on. On a tight free tier set `"parallel_subagents": 2`, or `1` for one after another.

`/agents` shows how many may work together now. The design: [ADR 0084](../adr/0084-sub-agents-work-side-by-side-on-a-cloud-model.md).

## Several jobs at once: `delegate_batch`
`delegate_batch(jobs)` gives up to 6 jobs to sub-agents in one call and returns a JSON list, one entry per job in order:
`{"agent", "ok": true, "result"}` or `{"agent", "ok": false, "error"}`. A job may carry a JSON Schema. The sub-agent is then asked to end
with only a JSON object that matches it, and the harness checks the object: types, required keys, properties, items and `enum`, nested.
An answer that doesn't match gets one retry with the error. If the retry doesn't match either, that entry is an error and the others are
kept.

```text
delegate_batch(jobs=[{"agent": "explore", "task": "List the functions in shop/cart.py",
                      "schema": {"type": "object", "required": ["file", "functions"],
                                 "properties": {"file": {"type": "string"}, "functions": {"type": "array", "items": {"type": "string"}}}}},
                     {"agent": "explore", "task": "Where is tax applied?"}])
```

- **At the same time with a cloud model**, one after another with a local one ([above](#several-at-the-same-time)).
- **Limits:** at most 6 jobs per call and 12 sub-agent runs per request (a retry counts), with results within 6,000 characters in all.
  A sub-agent never gets `delegate` or `delegate_batch`.
- **The same rules as `delegate`:** permissions, hooks, limits and cost. If any job read untrusted content, the whole list is fenced as
  untrusted.
- **A valid answer can still be wrong.** The check is of shape, not truth. On 2026-12-20, qwen3:4b-instruct returned schema-valid
  objects for 2 of 3 jobs in each of two runs, and the function names in them were invented. Check results that matter.

## Your own agents
A Markdown file with a short header, in `~/.harness/agents/` (yours) or `<project>/.harness/agents/` (the project's):

```markdown
---
name: reviewer
description: reads a change and lists what could go wrong; cannot edit
tools: read_file, grep, glob        # read-only | all | a list of tool names
max_steps: 10                       # 1 to 30
model: inherit                      # or a model name, for a cheaper or a bigger one
---
You review code. Read what you are given, then list the three most likely problems, each with the file and line.
```

- A project's definitions are read **only in a folder you [trust](untrusted-content.md)**: a definition is instructions for a model, and a cloned repository must not get to write them. A project can't replace a built-in agent.
- `/agents reload` reads them again (after `/trust`).
- Names use `a-z`, `0-9` and `-`.

## When the agent uses it
A sentence in the system prompt says to hand a question that needs many files read to `explore`. A small model uses `delegate` less often than you might hope: see what it measured. You can always ask: *"use the explore agent to find ..."*.

## What it measured
Four questions about a 14-module package with planted facts ("What is the value of RETRY_LIMIT in the inventory package?"), three runs each, `qwen3:4b-instruct` (`scripts/agents_lab.py answers`):

| variant | right answers | parent's conversation at the end (tokens) | parent's tool calls | delegated | tokens used in all | stopped early |
|---|---|---|---|---|---|---|
| `inline`: no sub-agents | 12/12 | 3,389 | 2.5 | (no tool) | 9,189 | 0/12 |
| `rule`: `delegate` offered, and the prompt says when | 12/12 | 3,739 | 2.6 | **0/12** | 10,210 | 0/12 |
| `forced`: the harness delegates the question for it | 12/12 | **2,435** | 1.0 | 12/12 | 8,105 | 0/12 |

Handing the reading to `explore` kept every answer right and left the main conversation about 30% smaller. But this small model, told when to delegate, **never chose to** (0 of 12): it found each fact with a `grep` in two or three calls, which for these questions was the cheaper path anyway. Ask for it when you want it: *"use the explore agent to find ..."*.

## Letting the main agent approve
By default you are asked about every edit or command a sub-agent wants to run. With `"subagent_approval": "parent"` (your user settings; a project file can't set it) the **main agent's model reviews the routine questions** like a senior reviewing a junior: it sees the sub-agent's name and task, the tool and its arguments (an edit's content or diff, cut at 4,000 characters) and answers `APPROVE` or `DENY: reason`. A denial goes back to the sub-agent as "The main agent said: ...", so it can fix its work.

**When it helps:** the main model is stronger than the sub-agent's (for example a 27B or cloud main model and a small `model:` in the agent's definition). A same-size model reviewing itself adds little.

**What the main agent can approve:** only a plain "it can change things" question, and only while nothing untrusted has been read. It **cannot** approve: protected paths and commands (`.git/`, `.harness/`, `HARNESS.md` ...), a call a rule says to ask about, or any call after the session read untrusted content. Those still ask you. Deny rules still refuse outright.
- It approves **one call**, never "always": the permission rules are shared with the main agent, so a remembered rule would loosen the main agent too.
- It **fails closed**: an error or an answer that isn't `APPROVE` / `DENY: ...` asks you instead.
- With **no one to ask** (a script, `opengo -p`) the main agent approves nothing: every question is refused, as before. A sub-agent never does what the main agent couldn't.
- Every decision is in the audit log (`subagent_approval`) and shown as a line: `✓ main agent approved write_file(app.js) for worker`.
- The review is a separate model call (not in the main conversation, so its prompt cache is untouched), counted in the session's costs and limits.

**Local GPU cost:** if the main agent and the sub-agent run on different Ollama models, the models swap in and out of memory on each approval (seconds each time on a 4 GB card). It mainly pays off with a cloud main model, or when both models fit in video memory at once.

## Setting
`"subagents": false` removes `delegate` and its sentence in the prompt. A project may set it.
`"parallel_subagents"`: how many may work at the same time: `"auto"` (3 with a cloud model, 1 with a local one) or a number from 1 to 6.
`"subagent_approval": "parent"` lets the main agent answer routine questions (see above); the default `"user"` asks you.
