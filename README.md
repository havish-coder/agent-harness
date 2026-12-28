<img src="docs/images/hero.svg" alt="OpenGo. One bug fix as stones on a Go board: you ask, the tests fail, it reads and edits the file, the tests pass, and the fix is proved.">

OpenGo is a coding agent for your terminal and your browser. Tell it what to build or fix. It reads your code, makes the change, runs it, and
repairs what breaks. It works with a free model on your own computer or with any cloud model.

```bash
pip install opengo
opengo setup        # pick a model
opengo              # start it in your project's folder
```

You need Python 3.10 or newer, and one of these:

- **A model on your computer**, free and private: install [Ollama](https://ollama.com/download), then `ollama pull qwen3:4b-instruct` (about 3 GB).
- **A cloud model:** Gemini, Claude, GPT, OpenRouter, Groq or NVIDIA. `opengo setup` asks for the key and hides it as you type.

## It proves its fixes

An agent can say "fixed" and be wrong. So OpenGo doesn't take the model's word for it: it runs the test itself. The test has to fail without the
change, pass with it, and be the same test. You get the verdict under the answer, and the model can't write it.

```text
✓ Proved: `pytest -q`: before the fix: assert 2.0 == 6.0; it passes now and the tests are unchanged
```

If the test still fails, the agent is sent back to work. If a test was changed along the way, the verdict is *Not proved*. If no test was run, there
is no verdict, so ask for one: "write a test that shows the bug, then fix it". ([How it decides](docs/user-guide/terminal.md#proof-that-a-fix-works))

## It asks before it changes anything

You see the change first, and nothing happens until you say yes. Say no, and tell it what to do instead.

<img src="docs/images/demo.svg" alt="OpenGo in the terminal: it lists a folder, reads cart.py, shows a one-line change and asks 'Your move: allow edit_file?'">

*A recorded run of `qwen3:4b-instruct`, the small local model.*

How often it asks is up to you. `/mode` switches:

| Mode | Runs without asking |
|---|---|
| `plan` | Only reading. It writes a plan, and builds it when you accept |
| `default` | Only reading |
| `accept-edits` | Reading and changing files. Commands still ask |
| `bypass` | Everything your rules don't forbid. For throwaway folders |

`/undo` puts files back as they were. The file tools stop at the edge of the folder you start in, and your API keys are hidden from the model.
What this protects, and what it doesn't, is written down in the [threat model](docs/security.md).

## Every step is a stone

`opengo --web` opens the same agent in your browser. You play black, the agent plays white. Step 4 in the conversation is stone 4 on the board, so a
long run is easy to follow and easy to go back to.

<img src="docs/images/web.png" alt="OpenGo in the browser: the conversation with numbered steps and the word Proved under the answer, and beside it the plan and the run as stones on a Go board">

*An example job in the browser.*

## What to expect from a model

The model does the thinking, so it sets the limit. We gave two of them the same job, a small version of Git with ten checks, on a laptop with a 4 GB
graphics card:

| Model | Checks passed | Good for |
|---|---|---|
| `qwen3:4b-instruct`, on the laptop | 1 of 10 | Explaining code, small fixes, short scripts |
| `gemini-3.5-flash-lite`, in the cloud | 7 of 10 | Whole projects with several files |

`opengo --check-model NAME` tells you in about a minute whether a model can use the tools at all. More in
[choosing a model](docs/user-guide/models.md).

## Working with it

Type what you want in plain words. Type `/` to see every command. These are the ones you'll use most:

| | |
|---|---|
| `/plan` | Agree on a plan before anything changes |
| `/undo` | Put back what the last request changed |
| `/provider`, `/model` | Switch model in the middle of a chat |
| `/resume` | Go back to an earlier chat |
| `@file.py` | Put a file in your message |
| **Esc** | Stop it |
| **Ctrl+O** | Read what the model was thinking |

It can also [search the web](docs/user-guide/web.md), [hand jobs to sub-agents](docs/user-guide/sub-agents.md),
[keep notes about your project](docs/user-guide/memory.md), [run commands in the background](docs/user-guide/background-tasks.md) and
[use MCP servers](docs/user-guide/mcp.md). Scripts can [call it with one line](docs/user-guide/headless.md), and
[editors and other agents](docs/user-guide/serving.md) can use it too.

## Before you rely on it

This is version 0.11, a pre-release. It has about 3,100 tests, but few people have used it yet.

- With a cloud model, the files it reads are sent to that provider. With a local model, they stay on your computer.
- Commands run on your real computer. There is a sandbox on Linux and macOS, but not on Windows.
- Small local models make mistakes with confidence. Look for *Proved*.

The [known limits](https://havish-coder.github.io/agent-harness/limits.html) page has the full list.

## Read the code

OpenGo is plain Python, without an agent framework. It began as a course on how coding agents work, and it is still meant to be read: every design
decision has a [short record](docs/adr/) of what was tried and why.

- [Getting started](docs/getting-started.md) and the [tutorial](https://havish-coder.github.io/agent-harness/tutorial.html)
- [User guide](docs/user-guide/) and [reference](docs/reference/)
- [How it works inside](docs/architecture.md)
- [What changed](CHANGELOG.md)

To work on it:

```bash
git clone https://github.com/havish-coder/agent-harness
cd agent-harness
pip install -e ".[dev]"
pytest
```

[Contributing](CONTRIBUTING.md) says how to send a change, and [Security](SECURITY.md) how to report a problem privately.

[MIT license](LICENSE)
