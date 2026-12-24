# OpenGo

**A coding agent for your terminal and browser, on your own GPU or any cloud model.**

Say what to build or fix, in plain words. OpenGo reads your code, makes the change, runs it, and fixes what fails. It asks before it changes
anything, and `/undo` puts it back.

```bash
pip install opengo
opengo setup        # pick a model: Ollama on your computer, or a cloud provider
cd my-project
opengo              # or: opengo --web
```

You need Python 3.10 or newer, and either [Ollama](https://ollama.com/download) with a model (`ollama pull qwen3:4b-instruct`, free and private) or an
API key: `/key gemini` asks for it without showing it.

- **Any model:** Ollama, Anthropic, OpenAI, Gemini, OpenRouter, Groq, NVIDIA, LM Studio, or any OpenAI-compatible server.
- **Proved fixes:** the test has to fail without the fix and pass with it. OpenGo runs it itself and tells you: `✓ Proved` or `✗ Not proved`.
- **You stay in control:** diffs before every change, permission modes and rules, undo, limits and an audit log.
- **Plans, sub-agents, memory, background tasks, skills, MCP servers**, and an agent for editors (`opengo acp`).
- **Readable:** plain Python without an agent framework, with every design decision written down.

It is a pre-release, used and tested every day. With a cloud model, the files it reads are sent to that provider.

[Website](https://havish-coder.github.io/agent-harness/) · [Getting started](https://github.com/havish-coder/agent-harness/blob/main/docs/getting-started.md) · [User guide](https://github.com/havish-coder/agent-harness/blob/main/docs/user-guide/README.md) ·
[Known limits](https://havish-coder.github.io/agent-harness/limits.html) · [Changelog](https://github.com/havish-coder/agent-harness/blob/main/CHANGELOG.md) · MIT license
