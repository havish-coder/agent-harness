![OpenGo. One bug fix as stones on a Go board: you ask, the tests fail, it reads and edits the file, the tests pass, and the fix is proved.](https://raw.githubusercontent.com/havish-coder/agent-harness/v0.11.0/docs/images/hero.svg)

OpenGo is a coding agent for your terminal and your browser. Tell it what to build or fix. It reads your code, makes the change, runs it, and
repairs what breaks. It works with a free model on your own computer or with any cloud model.

```bash
pip install opengo
opengo setup        # pick a model
opengo              # start it in your project's folder
```

You need Python 3.10 or newer, and either [Ollama](https://ollama.com/download) with a model (`ollama pull qwen3:4b-instruct`, free and private) or a
key for Gemini, Claude, GPT, OpenRouter, Groq or NVIDIA.

## It proves its fixes

An agent can say "fixed" and be wrong. OpenGo runs the test itself: it has to fail without the change, pass with it, and be the same test. The
verdict stands under the answer, and the model can't write it.

```text
✓ Proved: `pytest -q`: before the fix: assert 2.0 == 6.0; it passes now and the tests are unchanged
```

## It asks before it changes anything

You see every change before it is made. Say no, and tell it what to do instead. `/undo` puts files back.

## Every step is a stone

`opengo --web` opens it in your browser, where you play black, the agent plays white, and every step has a number.

![OpenGo in the browser, with the conversation, the plan and the run as stones on a Go board](https://raw.githubusercontent.com/havish-coder/agent-harness/v0.11.0/docs/images/web.png)

## Before you rely on it

This is a pre-release. With a cloud model, the files it reads are sent to that provider. Commands run on your real computer; there is a sandbox on
Linux and macOS, but not on Windows. The [known limits](https://havish-coder.github.io/agent-harness/limits.html) page has the full list.

- [Getting started](https://github.com/havish-coder/agent-harness/blob/main/docs/getting-started.md)
- [User guide](https://github.com/havish-coder/agent-harness/blob/main/docs/user-guide/README.md)
- [Source code](https://github.com/havish-coder/agent-harness), under the MIT license
