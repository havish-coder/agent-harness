# OpenGo

[![Website](https://img.shields.io/badge/website-online-blue)](https://havish-coder.github.io/agent-harness/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](docs/getting-started.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Tests: about 3,000](https://img.shields.io/badge/tests-~3%2C000-brightgreen)

[Website](https://havish-coder.github.io/agent-harness/) ·
[Tutorial](https://havish-coder.github.io/agent-harness/tutorial.html) ·
[Features](https://havish-coder.github.io/agent-harness/features.html) ·
[Known limitations](https://havish-coder.github.io/agent-harness/limits.html) ·
[User guide](docs/user-guide/) ·
[Decision records](docs/adr/)

**A coding agent you run on your own machine, and can read end to end.**

You say what to build or fix, in plain words. OpenGo plans the work, reads your code, writes and edits files, runs
the program to check it, and fixes what fails. It asks before it changes anything. It runs on a free model on your own
GPU (through [Ollama](https://ollama.com)) or on a cloud model such as Gemini, Claude or GPT, in your terminal or in your
browser.

It is written from scratch in Python, with no agent frameworks: the core is the standard library plus
[`httpx`](https://www.python-httpx.org/), and every design decision is written down as an
[architecture decision record](docs/adr/). If you want to know how a coding agent like Claude Code works inside, this is
one you can read.

> **Status: v0.11, pre-release.** Used and tested every day (about 3,000 tests), but not 1.0 yet. See the
> [changelog](CHANGELOG.md) for what changed.

![The agent fixing a bug: it reads the file, proposes a diff and asks before it changes anything](docs/images/demo.svg)

*A real recorded run of `qwen3:4b-instruct` fixing the sample project's bug, replayed by `scripts/render_demo.py`.*

## How it works

A coding agent is a language model in a loop with tools. The model decides the next step ("read this file", "run the
tests", "replace this function"); the **harness** runs it, shows you, and hands the model the result.

| | Step | What happens |
|:-:|---|---|
| 1 | **You ask** | *"Build a to-do app with add, done and list commands, saved to todo.json."* |
| 2 | **It plans** | In plan mode it looks around and writes a plan. You accept it, edit it or send it back. |
| 3 | **It builds** | It keeps its own to-do list, writes the code, runs it, reads the errors and fixes them, one item at a time. |
| 4 | **You stay in control** | Every change and every command asks first, with a diff, unless you allow it. `/undo` puts it back, Esc stops it, the audit log shows everything. |
| 5 | **When it is stuck** | It can ask the harness for help: look the error up, put a file back, start over, or test a command in a clean folder. |

## Getting started

**1. Install.** You need Python 3.10 or newer. For a local model, also
[Ollama](https://ollama.com/download) and about 3 GB of disk; for a cloud model, an API key instead.

```bash
pip install opengo                # or: pipx install opengo
ollama pull qwen3:4b-instruct     # a small local model (skip this if you use a cloud model)
```

To read or change the code, clone the repository and run `pip install -e ".[dev]"` in it ([getting started](docs/getting-started.md)).

**2. Configure and check.** `opengo setup` picks a provider and a model and, for a local model, measures the
biggest window your GPU runs fast enough. `opengo doctor` checks the install, and `opengo --check-model` tells you in
under a minute whether a model can use the tools at all.

```bash
opengo setup
opengo doctor
opengo --check-model qwen3:4b-instruct
```

**3. Start.** Go to the folder you want to work on and start it there. The agent works only in the
folder you start it in, and can't reach files outside it.

```bash
cd my-project
opengo                # in the terminal
opengo --web          # or in your browser
```

The full walkthrough is in [Getting started](docs/getting-started.md) and in the
[tutorial on the website](https://havish-coder.github.io/agent-harness/tutorial.html).

## Permission modes

Four permission modes decide how often the agent has to ask you. Switch with `/mode`, or start with `--mode`.

| Mode | What runs without asking |
|---|---|
| `plan` | Reading only: it reads and plans, and changes nothing until you accept the plan |
| `default` | Reading. Every file change and every command asks first, with a diff |
| `accept-edits` | Reading and file edits. Commands still ask |
| `bypass` | Everything except deny rules and protected paths. Only for throwaway folders |

Some things always ask, in every mode, such as writes to `.git/` or a command that names a protected place. Code
written into a command (`python -c`, `node -e`, `powershell -Command`) is named as a risk and never gets an "always". See
[permissions](docs/user-guide/permissions.md).

## Usage

Just type what you want: *"explain this project"*, *"fix the failing test"*, *"add a --verbose flag"*. The ones you
will use most:

| Key or command | What it does |
|---|---|
| `/plan` | Plan mode: it looks around and writes a plan; nothing changes until you accept it |
| `/undo`, `/rewind` | Put back what the agent changed |
| `/provider`, `/key gemini` | See every provider and its key; switch provider; enter a key, hidden as you type |
| `/model`, `/models`, `/window` | Switch model, list a provider's models, see or change the context window |
| `/context`, `/compact` | See what fills the window; summarise the chat to make room |
| `/btw QUESTION` | A side question that never enters the chat |
| `/why` | The last calls that didn't run, who said no, and what to change |
| `/resume`, `-c`, `/continue` | Carry on with an earlier chat, or a request a crash cut off |
| `@file.py` | Put a file into your message |
| Esc | Stop the model; your next message carries on from there |

All of them are in the [command list](docs/user-guide/commands.md).

**In your browser** (`opengo --web`) you get the same agent: the conversation, a live graph of what it is doing,
approvals with diffs, your chats and projects, and a settings drawer for provider, model and API key
([web UI](docs/user-guide/web-ui.md)).

**From a script**, `-p` runs one request and exits ([headless mode](docs/user-guide/headless.md)):

```bash
opengo -p "How many TODOs are in my notes?"
opengo -p "Fix the failing test" --mode accept-edits --output-format json --max-cost 0.50
```

**From another program:** `opengo mcp-serve` lets another agent (Claude Code, Cursor) hand it a task, and `opengo acp`
lets an editor such as Zed use it as its agent ([serving](docs/user-guide/serving.md)).

## Choosing a model

| Model | Good for |
|---|---|
| A small local model (`qwen3:4b-instruct`, free, private) | Explaining code, small fixes, short scripts |
| A bigger or cloud model (Gemini, Claude, GPT, OpenRouter, Groq, NVIDIA) | Whole projects: several files, a real design, long debugging |

We measure this on one fixed task, a mini Git clone with ten checks ([`scripts/minigit_eval.py`](scripts/minigit_eval.py)),
on one laptop with an RTX 3050 (4 GB):

```text
qwen3:4b-instruct (local)        █░░░░░░░░░   1 / 10
gemini-3.5-flash-lite (cloud)    ███████░░░   7 / 10   same harness, under a minute, before the free quota ran out
```

The harness works with both: the bigger the model, the more you can ask of it. See
[choosing a model](docs/user-guide/models.md), [providers and API keys](docs/user-guide/providers.md), and the
[known limitations](https://havish-coder.github.io/agent-harness/limits.html) page for what doesn't work yet.

## Features

<details open>
<summary><b>Works with any model</b></summary>

- **Local models** through Ollama, or through its own direct engine that keeps part of the model in RAM so long chats
  fit a small GPU (`engine: direct`). A **small-model profile** gives the prompt less of the window on models of 8B
  parameters or fewer.
- **Cloud models:** Anthropic (with prompt caching), Gemini, OpenAI, OpenRouter, Groq, NVIDIA, LM Studio, or any
  OpenAI-compatible server. Switch at any time with `/provider`; the chat carries on.
- **A thinking model for planning** and a fast one for building (`plan_model`).
- **Retries that wait as long as the server asks**, a fallback model, and token and cost tracking per turn.
</details>

<details open>
<summary><b>Plans and builds</b></summary>

- **Plan mode** that ends only with your choice: accept and build, edit the plan, ask for changes, or keep planning.
- **A to-do list** made from the plan; the agent works through it and is sent back if it stops with items open.
- **Help when it is stuck:** `harness_help`, `search_error`, `undo_file`, `start_over` and `check_command`. Repeating
  the same failing call, the same error, or the same text over and over is noticed and stopped.
- **Sub-agents** with their own conversations, one at a time or several in one `delegate_batch` with checked JSON
  answers; **background commands**; **skills**; and a **code map** of your project.
- **An optional advisor** that reads the conversation every few tool calls and sends one short correction, or nothing.
</details>

<details>
<summary><b>Edits code carefully</b></summary>

- `read_file`, `grep`, `glob`, `edit_file`, `write_file`, and `write_function`, which puts a whole function into a
  Python file and leaves everything else untouched.
- An edit is never made to a file the agent hasn't read, or that changed since; an edit that would break a Python
  file's syntax is refused; an edit that removes a function says so.
- A large file is edited, not rewritten: rewriting it whole for a small change is refused, with the exact edits to make
  instead.
- Every change is saved first, so `/undo` and `/rewind` can put it back, and never over your own later edits.
</details>

<details>
<summary><b>Keeps you in control</b></summary>

- **Permission modes** (above) and your own allow / ask / deny rules.
- **A workspace boundary:** file tools reach only the folder you started in, however a path is written.
- **Commands are read before they run;** the risks are named in the question, and your secrets are kept out of their
  environment. An OS sandbox on Linux and macOS.
- **Untrusted content** (web pages, files from a folder you don't trust) is fenced off, and after reading it the agent
  asks again before acting. **API keys** go only to their own provider's server and are hidden everywhere.
- **Hooks**, a **hash-chained audit log** of everything the agent did, and per-chat **limits** on steps, tokens and cost.
</details>

<details>
<summary><b>Remembers</b></summary>

- Every chat is saved: `-c` and `/resume` carry on, `/fork` branches off, and a request cut off by a crash is noticed.
- Project notes in `HARNESS.md`, notes the agent keeps for itself, and a **project journal** so a new chat starts where
  the last one stopped.
- The chat always fits the model's window: old results are cleared, then the conversation is summarised under fixed
  headings, with your own requests quoted word for word.
</details>

<details>
<summary><b>Terminal and browser</b></summary>

- **Terminal:** Markdown while it streams, highlighted diffs, line editing and history, slash commands and your own
  commands as Markdown files, output styles, a status line, and math shown with Unicode symbols.
- **Web UI:** the conversation streamed as Markdown, a live run graph, files, terminal output, the to-do list,
  approvals with diffs, chats, projects, models and settings. It listens on 127.0.0.1 only, with a key per start.
- **Extensible:** MCP servers (as a client, and `opengo mcp-serve` as a server), an ACP agent for editors, plugins
  (commands, skills, agents and styles in one step), git worktrees per session.
</details>

## Documentation

| | |
|---|---|
| [Website](https://havish-coder.github.io/agent-harness/) | tutorial, features, known limitations, architecture, FAQ |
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
| v0.10 ✅ | Cloud providers in both UIs, help when stuck, `--check-model`, `doctor`, the small-model profile, the advisor, `delegate_batch`, `mcp-serve`, `acp`, fewer tokens per call |
| v0.11 ✅ | The package `opengo`, NVIDIA as a provider, fixes proved by the harness, scenario evals, whole windows for API models |
| v1.0 | Evals, tracing, packaging, CI |

## Development

```bash
pip install -e ".[dev]"
pytest            # about 3,000 tests, no network needed
ruff check .      # lint
```

See [CONTRIBUTING.md](CONTRIBUTING.md). The project started as a course; lessons 00-07 are in
[`course/`](course/README.md).

## License

[MIT](LICENSE)
