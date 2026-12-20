# Agent Harness

**A coding agent you can run on your own computer, and read end to end.**

You tell it what to build or fix, in plain words. Agent Harness plans the work, reads your code, writes and edits
files, runs the program to check it, and fixes what fails. It asks before it changes anything. It works with a
free model on your own GPU (through [Ollama](https://ollama.com)) or with a cloud model such as Gemini, Claude or
GPT, in your terminal or in your browser.

It is written from scratch in Python, without agent frameworks: the core is the standard library plus
[`httpx`](https://www.python-httpx.org/), and every design decision is written down as an
[architecture decision record](docs/adr/). If you want to know how a coding agent like Claude Code works inside,
you can read this one.

> **Status: v0.9, pre-release.** It is used and tested every day (about 3,000 tests), but it isn't 1.0 yet. See the
> [changelog](CHANGELOG.md) for what changed.

**Website: [havish-coder.github.io/agent-harness](https://havish-coder.github.io/agent-harness/)**, with a step-by-step
tutorial, every feature, the honest limits with measured numbers, and how it works inside.

![The agent fixing a bug: it reads the file, proposes a diff, runs the tests](docs/images/demo.svg)

*A real recorded run of `qwen3:4b-instruct` fixing the sample project's bug, replayed by `scripts/render_demo.py`.*

---

## What it does

A coding agent is a language model in a loop with tools. The model decides what to do next ("read this file",
"run the tests", "replace this function"); the **harness** runs it, shows you, and gives the model the result. Agent
Harness is that loop, plus everything that keeps it useful and safe:

1. **You ask.** *"Build a to-do app with add, done and list commands, saved to todo.json."*
2. **It plans** (in plan mode, if you want to see the plan first). You approve, edit or reject it.
3. **It builds.** It keeps its own to-do list, writes the code, runs it, reads the errors and fixes them, one item
   after the other.
4. **You stay in control.** Every file change and every command asks first, with a diff, unless you allow it. You can
   undo any change, stop the model with Esc, and see what it did in the audit log.
5. **When it is stuck,** it can ask the harness for help: look the error up on the web, put a file back, start the
   work over, or check a command in a clean folder.

## Getting started

You need Python 3.10 or newer. For a local model you also need [Ollama](https://ollama.com/download) and about 3 GB
of disk; for a cloud model, an API key instead.

```bash
git clone https://github.com/havish-coder/agent-harness.git
cd agent-harness
python -m venv .venv
.venv\Scripts\activate            # Windows; on macOS/Linux: source .venv/bin/activate
pip install -e ".[tui]"
ollama pull qwen3:4b-instruct     # a small local model (skip this if you use a cloud model)
```

Then go to the folder you want to work on and start it there. The agent works in the folder you start it in, and
can't reach files outside it.

```bash
cd my-project
harness                # in the terminal
harness --web          # or in your browser
```

`harness setup` asks which provider and model you want and, for a local model, measures the biggest window your GPU
runs fast enough; it saves the answers. The
full walkthrough is in [Getting started](docs/getting-started.md).

## Using it

Just type what you want: *"explain this project"*, *"fix the failing test"*, *"add a --verbose flag"*. These are
the things you will use most:

| | |
|---|---|
| `/plan` | plan mode: the agent looks around and writes a plan; nothing changes until you accept it |
| `/mode accept-edits` | file edits run without asking (commands still ask); `/mode default` to ask again |
| `/undo`, `/rewind` | put back what the agent changed |
| `/provider` | see every model provider and whether its key is set; `/provider gemini MODEL` to switch |
| `/key gemini` | enter a provider's API key (hidden as you type, saved in `~/.harness/.env`) |
| `/model`, `/models` | switch model, or list the models your provider offers |
| `/window` | see or change the context window (how much of the chat the model sees) |
| `/context`, `/compact` | see what fills the window; summarise the chat to make room |
| `/resume`, `-c` | carry on with an earlier chat |
| `@file.py` | put a file into your message |
| Esc | stop the model; your next message goes on from there |

All commands are in the [command list](docs/user-guide/commands.md).

**In your browser** (`harness --web`) you get the same agent: the conversation, a live graph of what it is doing,
approvals with diffs, your chats and projects, and a settings drawer to pick a provider, a model and an API key
([web UI](docs/user-guide/web-ui.md)).

**From a script**, `-p` runs one request and exits ([headless mode](docs/user-guide/headless.md)):

```bash
harness -p "How many TODOs are in my notes?"
harness -p "Fix the failing test" --mode accept-edits --output-format json --max-cost 0.50
```

### Which model to use

| | Good for |
|---|---|
| A small local model (`qwen3:4b-instruct`, free, private) | explaining code, small fixes, short scripts |
| A bigger or cloud model (Gemini, Claude, GPT, OpenRouter, Groq) | whole projects: several files, a real design, long debugging |

We measure this on one fixed task, a mini Git clone with ten checks ([`scripts/minigit_eval.py`](scripts/minigit_eval.py)).
A 4B local model stays at 1 of 10; the same harness with a small Gemini model passed 7 of 10 in under a minute,
before its free quota ran out. The
harness works with both: the bigger the model, the more you can ask of it. See
[choosing a model](docs/user-guide/models.md) and [providers and API keys](docs/user-guide/providers.md).

## Features

### Works with any model
- **Local models** through Ollama, or through its own direct engine that keeps part of the model in RAM so long chats
  fit a small GPU (`engine: direct`).
- **Cloud models:** Anthropic (with prompt caching), Gemini, OpenAI, OpenRouter, Groq, LM Studio, or any
  OpenAI-compatible server. Switch at any time with `/provider`, in the terminal or the web UI; the chat carries on.
- **A thinking model for planning** and a fast one for building (`plan_model`); a thinking reply that runs out of room
  is summarised so the model goes on instead of starting over.
- **Retries that wait as long as the server asks**, a fallback model, and token and cost tracking per turn.

### Plans and builds
- **Plan mode** that ends only with your choice: accept and build, edit the plan, ask for changes, or keep planning.
- **A to-do list** made from the plan; the agent works through it and is sent back if it stops with items open.
- **Help when it is stuck:** `harness_help` lists what fits the problem; `search_error`, `undo_file`, `start_over` and
  `check_command` are the ways out. Repeating the same failing call or the same error is noticed and stopped.
- **Sub-agents** with their own conversations, **background commands**, **skills** loaded when a task needs them,
  and a **code map** of your project.

### Edits code carefully
- `read_file`, `grep`, `glob`, `edit_file`, `write_file`, and `write_function`, which puts a whole function into a
  Python file and leaves everything else untouched.
- An edit is never made to a file the agent hasn't read, or that changed since; an edit that would break a Python
  file's syntax is refused; an edit that removes a function says so.
- Every change is saved first, so `/undo` and `/rewind` can put it back, and never over your own later edits.

### Keeps you in control
- **Permission modes** (`default`, `accept-edits`, `plan`, `bypass`) and your own allow / ask / deny rules.
- **A workspace boundary:** file tools reach only the folder you started in, however a path is written.
- **Commands are read before they run;** the risks are named in the question, and your secrets are kept out of their
  environment. An OS sandbox on Linux and macOS.
- **Untrusted content** (web pages, files from a folder you don't trust) is fenced off, and after reading it the agent
  asks again before acting. **API keys** go only to their own provider's server and are hidden everywhere.
- **Hooks**, a **hash-chained audit log** of everything the agent did, and per-chat **limits** on steps, tokens and cost.

### Remembers
- Every chat is saved: `-c` and `/resume` carry on, `/fork` branches off.
- Project notes in `HARNESS.md`, notes the agent keeps for itself, and a **project journal** so a new chat starts where
  the last one stopped.
- The chat always fits the model's window: old results are cleared, then the conversation is summarised.

### Terminal and browser
- **Terminal:** Markdown while it streams, highlighted diffs, line editing and history, slash commands and your own
  commands as Markdown files, output styles, a status line, and math shown with Unicode symbols.
- **Web UI:** the conversation streamed as Markdown, a live run graph, files, terminal output, the to-do list,
  approvals with diffs, chats, projects, models and settings. It listens on 127.0.0.1 only, with a key per start.
- **Extensible:** MCP servers, plugins (commands, skills, agents and styles in one step), git worktrees per session.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | install, first run, first task |
| [User guide](docs/user-guide/) | how to use each feature |
| [Providers and API keys](docs/user-guide/providers.md) | local and cloud models, keys, context windows |
| [Reference](docs/reference/) | CLI flags, settings, tools, events |
| [Architecture](docs/architecture.md) | how the agent works inside |
| [Decision records](docs/adr/) | why it is built this way |
| [Security](SECURITY.md) and [threat model](docs/security.md) | what is protected, and how to report issues |

## Roadmap

| Release | Theme |
|---|---|
| v0.5 ✅ | Security: path jail, permission modes and rules, shell hardening, hooks, audit log |
| v0.6 ✅ | Context: token budgets, compaction, sessions, project memory, journal, undo |
| v0.7 ✅ | Workflows: todo list, plan mode, sub-agents, background tasks, skills, tool search, MCP, worktrees |
| v0.8 ✅ | Web UI: streaming, a run graph, approvals with diffs, chats, projects, models |
| v0.9 ✅ | Any task in any language, plan choices, the window for your GPU, plugins |
| next | Building like Claude Code (one request, the model's own to-do list, help when stuck), cloud providers in both UIs |
| v1.0 | Evals, tracing, packaging, CI |

## Development

```bash
pip install -e ".[tui,dev]"
pytest            # about 2,700 tests, no network needed
ruff check .      # lint
```

See [CONTRIBUTING.md](CONTRIBUTING.md). The project started as a course; lessons 00-07 are in
[`course/`](course/README.md).

## License

[MIT](LICENSE)
