# Plan mode

For a change you want to approve **before** anything happens, tell the agent to plan first. In plan mode it can read, search and think, look around with `ls`, `cat`, `head`, `tail`, `wc`, `grep` and `pwd`, and ask you to let it use the web, but **nothing that changes your project runs**. When it knows what to do, it shows you a plan, and
only your answer lets it start.

```text
> /plan add a "usage" section to the README and a test for quantity 0
plan mode on: the agent can read but not change anything, and will propose a plan for you to approve. /plan off leaves it.

● read_file(path='project/README.md')
● read_file(path='project/tests/test_cart.py')

┌ Proposed plan ───────────────────────────────────────────────────────┐
│ Goal: document Cart and test the quantity-0 case.                     │
│ 1. Edit project/README.md: add a "## Usage" section with a Cart example│
│ 2. Edit project/tests/test_cart.py: add test_zero_quantity_raises()   │
│ 3. Run the tests: cd project && python -m pytest -q                  │
│ Unsure: whether quantity 0 should raise ValueError or be ignored.     │
└──────────────────────────────────────────────────────────────────────┘
What should happen with this plan?
  [y] Accept and implement (ask before each change) / [a] Accept and implement (accept file edits) / [r] Revise: I'll say what to change / [k] Keep planning:
```

The agent can hand you its plan two ways: with the `exit_plan_mode` tool, or simply as its answer. Either way you get the
same choices. (Small models almost always write the plan as their answer; before v0.9 that left you to switch modes and ask
again by hand.)

## Turning it on
- `/plan` turns plan mode on. `/plan some task` turns it on **and** sends the task.
- `opengo --mode plan` starts in it. `/mode plan` is the same as `/plan`.
- `/plan off` leaves it, back to the mode you were in. `/plan show` shows the last plan (this session's, or the newest saved one).

## What you answer
| | |
|---|---|
| `y` **Accept and implement** (ask before each change) | the mode becomes **default** and the agent starts at once: each change still asks you |
| `a` **Accept and implement** (accept file edits) | the mode becomes **accept-edits** and the agent starts at once: file edits in the workspace run without asking; commands still ask. When the plan ends or is stopped, edits ask again |
| `e` **Edit the plan myself** | in the [web UI](web-ui.md) only: a box opens with the plan in it; change any step, send it, and choose again. The agent carries out *your* version |
| `r` **Revise** | stay in plan mode and type what to change: the agent gets your words and proposes again |
| `k` **Keep planning** (or Enter) | stay in plan mode: nothing changed |

## How a plan is built
After a yes the model gets **the whole plan in one request** and works through it itself, as Claude Code does: the plan's numbered points are put in its todo list (`todo_write`), and for each point it
writes the code (`write_function` for Python), runs it with `run_shell`, fixes what fails, ticks the item and goes on (up to 80 steps for the request). The harness does not split the plan, send
steps one at a time, or run proofs of its own.

A model forgets what it can do while it thinks, so it can always ask the harness: the tool `harness_help` answers with the tools that fit what went wrong, one line each, and the one for the
situation first. Three ways in: the model calls `harness_help`; its reply says "harness help" or "I'm stuck" in words (the playbook is sent back to it, at most once in 3 replies); or the same
failure comes back (the playbook is added to that result, again after 4 more failures). It names four more tools, which `harness_help` also makes visible:

| Tool | What it does |
|---|---|
| `search_error(error)` | looks the error up on the web; the harness builds the query, so only the error's own words leave the computer; the results are untrusted. Asks like `web_search` |
| `undo_file(path)` | puts a file back as it was before the model's last change to it (not a file it created, and not one that changed since). Asks like a write |
| `start_over(what_went_wrong)` | cuts the chat back to the build request and adds a note with what was tried and what went wrong; files and the todo list stay. At most 2 per request |
| `check_command(command, expect)` | runs `python FILE.py ARGS` in a clean copy of the folder (like a harness proof, no shell) and says passed or failed. Asks like a command |

Setting `plan_steps: true` brings back the old step-by-step build described below.

Before it asks, with `plan_steps` on the harness has the model split the plan into small steps, and shows them **with the plan**, each with the command that proves it and what that command
must show. Your one answer covers the plan and those commands. After a yes it sends the steps **one at a time** (ADR 0068), as your messages. Refuse a call or press Esc,
Ctrl+C or the page's Stop to end the plan (accept-edits ends with it); `/plan show` still has the plan.

### The harness runs the proofs itself (ADR 0073)
In a Python project each step is a line `file | what to add | command | expected`. After the model's turn the harness runs the step's command itself, in a fresh
temporary folder that holds the plan's `.py` files and the files `a.txt`, `b.txt`, `file.txt` and an empty folder `remote` (your `.env` and other protected files are
never copied; `HOME` and the temp folders point inside it). The model's word that it worked isn't asked.

| The step expects | It is proved when |
|---|---|
| `prints TEXT` | the output has TEXT (any case), and TEXT is not already in the command |
| `prints an id` | the output has a 40-character hex id |
| `creates PATH` | the command made that file (a folder doesn't count: name a file in it) |
| `page shows TEXT` | the server the command starts answers on `http://127.0.0.1:<port>/` with TEXT. The harness picks a free port and puts it where the model wrote `{port}` |
| anything else | it is "not checkable" |

Whatever it expects, a run **fails** on a non-zero exit, after 15 seconds, on a Traceback, or when the output says *not found*, *usage:*, *unknown command*,
*invalid* or *error* (unless the expected text says so itself). A program that prints "File file.txt not found" and exits 0 has failed.

Each check first runs the earlier steps' commands that worked, so `commit` finds the repository that `init` made. Then:

- **proved**: the next step comes;
- **failed**, or **broke step N** (a step that was proved fails now): the step goes back to the model up to twice, with the command, what was expected and the real output
  (1,500 characters, secrets hidden);
- in a retry, a reply that is **cut off by the output limit and calls no tool** is not continued: it gets one note ("call one tool now, don't explain"), and a second cut-off ends the request;
- when a try fails **the same way as the try before** (the same message, line numbers ignored), the next try is **fresh**: the step's earlier tries are cut out of the
  conversation, its files are put back as they were before the step (a file the step itself made stays, and the model is told to write it
  again from scratch), and the request is the step again with what was tried, the failure and "use a different approach".
  When the failure names an error (a Python traceback, say), the **harness searches the web for it** (not the model; setting `web_search`, and not if a rule denies the tool):
  only a cleaned query goes out to the [search service](web.md#searching): the error's class and the plain words of its message, never a path, quoted value, number, address, or your user,
  folder or file names, and nothing is searched if fewer than two such words are left. The results arrive as a `web_search` result in the chat, **untrusted** like any web
  page (fenced; the plan's proofs ask you again afterwards). A search that fails (offline, refused) is one info line and the fresh start goes on without it.
  A small model copies what it sees; a fresh start leaves nothing to copy. `/rewind` to a request that was cut out says it can't go back that far;
- after its last try, a step that broke a proved step, or left a `.py` file that no longer parses, is **undone**: its files are put back as they were (`/undo` still
  works), and the model is told;
- when every step is done, every command that worked runs once more (ADR 0076). If each step was proved and still is, the plan
  ends there with the table: the model isn't asked to check again, whatever the model. A part of your request that no step built is named under the table
  ("not built by any step: ... Ask for it next."). Otherwise the model gets the last check, told which steps fail now or have no proof, and the
  table comes after it.

While a plan is built, the status line says where it is and how much the model has written in this reply: *step 3 of 10 · writing · 412 tokens* (in the terminal under the
streaming answer, on the web page in the status line; at most once a second).

**What the yes covers.** Only commands of one plain form are run: `python FILE.py ARG ...`, several joined with `&&`, where `FILE.py` is a file of the plan and the
arguments are plain words (no `/` or `\` at the start, no `..`, `~`, `$`, `:`, pipes, redirections or comments). No shell is started. Your yes covers exactly the
commands it showed, and only where the permission check would have asked the plain "it can change things" question: an ask or deny rule, a hook or a protected path
still asks or refuses, and after the chat reads a web page or other outside content (or any file, in a folder you haven't trusted) the next proof asks again. A no stops the plan.

A step whose command has another form, and every step of a project that isn't Python, keeps the model's own check: a command that succeeded after the last change.

### A thinking model for the plan (ADR 0076, setting `plan_model`)
A thinking model writes a better plan, but on a small GPU it spends hundreds of tokens thinking before every answer: on "create hello.py that prints hi",
`qwen3:4b-thinking` used all 1,500 tokens it was allowed. Set `"plan_model": "qwen3:4b-thinking"` and keep `model` an instruct one: plan mode writes the plan with the thinking model, and your yes switches back, so the steps are built without the thinking.
The split of the plan into steps runs on `model`, not the thinking model: it is a formatting job, and a thinking model took about 8 minutes on it (1-2 on an instruct one).
If you ask for a revision, the thinking model plans again.

A thinking model can use its whole output limit (8,192 tokens by default, about 6 minutes on a small GPU) thinking and be cut off before it answers. The reasoning is not kept in the chat, so the model would start thinking again from nothing. Instead the harness asks another model to summarise that reasoning in a few lines and puts the summary in front of the model, which then goes on from it (setting `summary_model`, default `model` when it differs from the model in use). The reasoning (up to its last 24,000 characters) is sent to that model, which must use the same provider as the main model. If the summary fails, the last 2,000 characters of the reasoning are used as they are.

### Specialists build the steps (ADR 0074, setting `specialists`, off by default)
With `"specialists": true`, a step that names a Python file and has a harness proof isn't sent to the main agent. Two small helpers, each in a **clean chat**,
build it:

- the **Builder** sees only the step (file, what to add, command, expected) and the file as it is, never your request or the conversation, and answers with the
  whole functions to add or change;
- if the harness's proof then fails, the **Fixer** sees what the check found (command, why, expected, output), what the step had to add, and the code that matters:
  the whole file when it is short, else `main()` and the functions the error names. It gets two tries.

Neither has tools. The harness merges their code into the file the way `write_function` does and writes it through the usual permission question (in
"accept file edits", without asking). A no, a deny rule or nobody to ask stops the plan. Each helper has at most 4 model calls: a reply with no code block,
code that doesn't parse, a merge the harness refuses, a reply that repeats itself or is cut off, or a model error each use one. What the helpers read is
redacted like any read, and their text never enters the conversation: the main agent gets a note per step and re-reads the file before it edits it. Steps with
no harness proof, or in another language, still go to the main agent, and so does the last check. `/undo` undoes one specialist step at a time.

**Stuck.** The harness also watches for the same error coming back, even when the model rewrites its code each time (a failed tool, a syntax error in a write, a failed command). The second time in a row it adds a note telling the model to change its approach; the fourth time it ends the request as stuck. Reading a file between tries doesn't
start the count again; only a write or a command that works does. The note escalates: the third time with the same result it says the next identical call ends the request. Some errors that give no advice (a missing file, an unknown tool, bad arguments, a command not found) get a deterministic "Next: ..." line from the harness. When a step's proof fails the same way as the step's last try, the audit log marks that proof `stuck`.

Because a helper sees only its step, the split is told to copy into each step the commands, file formats and names of your request that it needs. The harness
checks: a command line or a quoted text of your request that is in no step makes it ask for the split once more, naming them (ADR 0075). What is still missing
is shown with the plan as "From your request, in no step: ...". With `specialists` on, a Python step whose proof the harness can't run or judge gets one from
the **Tester**, a third clean chat that sees only the step; it is shown with the plan, and your one yes covers it.

A small model can still fail at this: with `qwen3:4b-instruct`, building a mini Git from a detailed request passed at most 1 of 10 checks (`scripts/minigit_eval.py`).
Look at the output of the proofs, not at "done".

An approved plan is **saved** in your user folder (not in your project): `projects/<project>/plans/<time>-<title>.md`. The steps become the [todo list](todo.md), which the
harness keeps while the plan is carried out.

## Planning something new
Start the harness in an **empty folder**. In a project that is already there the agent looks at files that have nothing to do with the new one, and
takes ideas from their names. Say what it must do, not only what it is called:

```text
> /plan build a tiny Git in Python, minigit.py: init, hash-object, add, commit, log, branch, checkout. Store objects the way Git does
```

A plan is at least two numbered steps. If the agent answers with a statement instead ("I'll propose an idea ..."), the harness asks it once for the plan.

## What makes it safe
- **The block is the permission layer's, not a request in a prompt.** In plan mode every tool that changes something is refused, however the model was talked into trying: file edits, commands that aren't clearly read-only, anything.
  The refusal says "plan mode is on" so the model describes the change instead.
- **Only your answer changes the mode.** `exit_plan_mode` only shows the plan and asks you, and a plan written as an answer is offered by
  the harness; either way the harness switches the mode when you say yes. The model has no tool that leaves plan mode by itself. And the
  tool is only offered while plan mode is on.
- **It may look things up, and asks first.** `web_search` and `web_fetch` change nothing here, so plan mode asks you about them as the default mode does.
- **If the chat has read content you may not trust** (a web page, a file from a stranger), the question comes with a warning to read each step: a plan is a good place for a hostile page to hide a step.
- Your answer, and the size of the plan, go in the [audit log](audit-and-limits.md); the plan's text doesn't.

## What it measured
With `qwen3:4b-instruct` and a request with six parts (`scripts/plan_lab.py`, 5 runs, accepted with file edits):

| | v0.8.0 | v0.9 |
|---|---|---|
| plan given with `exit_plan_mode` | 0/5 | 3/5 |
| plan written as the answer, offered by the harness | (not offered) | 2/5 |
| **ended with your choices** | **0/5** | **5/5** |
| files changed before an approval | **0** | **0** |
| parts done (of 6, mean) | 0.0 | 3.8 |
| all six | 0/5 | 2/5 |

Plan mode held every time: **no file changed** before an approval, and the changes the model tried anyway were refused. Since v0.9
every run ends with the choices, whichever way the model gave its plan, and accepting carries it out. A small model may still offer a
statement of intent ("I'll now proceed with ...") instead of a plan; read what you accept, and choose **Revise** or **Keep planning** when it
isn't a plan.

## Limits
- A plan is only as good as what the agent read before writing it, and nothing checks that the agent then follows it (the todo list and your approvals for each change are the checks).
- The proofs are only as good as the expected parts the model wrote: `prints done` proves little. Read them in the question before you say yes.
- A proof run is tidy, not a sandbox: the plan's program can still reach the rest of your disk and the network. Only the `.py` files the steps name are copied, so a helper module the model added
  on its own fails with an ImportError. The words that mean failure match anywhere in the output, so a commit message "fix error" fails its step. Esc and Stop take effect when the running command
  ends (up to 15 seconds). An undo leaves a new file the step made.
- Plan mode doesn't make a read-only command safe to run from a page's instruction: the usual rules still apply to everything the agent reads. See [untrusted content](untrusted-content.md).
