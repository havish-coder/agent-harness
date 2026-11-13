# CLI reference

```text
harness [--provider NAME] [--model MODEL] [--base-url URL] [--fallback-model MODEL] [--workspace PATH] [--max-steps N] [--context-window TOKENS|auto] [--mode MODE] [--yes] [--no-stream] [--think] [--plain] [--show-config] [-c] [-r [CHAT]] [--no-save] [--fresh] [--worktree NAME] [--web [PORT]] [--no-browser] [-p PROMPT] [--output-format FORMAT] [--max-cost USD]
```

| Flag | Default | Description |
|---|---|---|
| `--provider` | `ollama` | Where the model runs: `ollama`, `anthropic`, `ollama-openai`, `lmstudio`, `openai`, `groq`, `openrouter`, `gemini`. See [models](../user-guide/models.md). |
| `--model` | `qwen3:4b-instruct` for Ollama | Model name. Must support tool calling. Required for cloud providers. |
| `--base-url` | the provider's | Another server address, e.g. any OpenAI-compatible server. |
| `--fallback-model` | none | A second model on the same provider, used when the main one keeps failing with temporary errors. |
| `--workspace` | `workspace` | Folder the agent works in. Must exist. |
| `--max-steps` | `20` | Maximum model calls per request before the agent stops. |
| `--context-window` | `auto` | The model's window in tokens: what the harness plans for, and Ollama's `num_ctx`. `auto`: the largest that keeps a local Ollama model on your GPU (8,192 when it can't tell), a cloud model's own window. A number (at least 4,096) is used as it is. `/window` changes it while you work ([a bigger window](../user-guide/context.md#a-bigger-window)). |
| `--mode` | `default` | Permission mode: `default`, `accept-edits`, `plan` or `bypass`. See [permissions](../user-guide/permissions.md). |
| `--yes` | off | Same as `--mode bypass`: tool calls run without asking, except deny rules and protected paths. Only for throwaway folders. |
| `--no-stream` | off | Wait for each complete reply instead of showing text as it is generated. |
| `--plain` | off | Plain text: no colours, Markdown rendering or spinner. Automatic when output isn't a terminal, or when `NO_COLOR` is set. |
| `--show-config` | | Print the effective settings and which layer each came from, then exit. |
| `-c`, `--continue` | off | Carry on with the most recent chat in this folder ([chats](../user-guide/chats.md)). |
| `-r`, `--resume [CHAT]` | | Carry on with a saved chat: its number in `/chats`, a word from its title, or the start of its id. With no value, choose from a list. |
| `--fresh` | off | Don't read the project's progress journal this time ([journal](../user-guide/journal.md)). |
| `--no-save` | off | Don't save this conversation (the `save_chats` setting, for one run). |
| `--worktree NAME` | | Work in a git worktree of your own: `<repository>/.harness/worktrees/NAME` on branch `harness/NAME`, made from the commit checked out now, or resumed. Removed when you leave if nothing in it changed; otherwise kept, with the commands to carry on, merge or remove it ([worktrees](../user-guide/worktrees.md)). |
| `--web [PORT]` | | Open the agent in your browser instead of the terminal: a server on `127.0.0.1`, port 8765 unless you give one (`0` picks a free one). Prints the address with its key and opens it ([web UI](../user-guide/web-ui.md)). |
| `--no-browser` | off | With `--web`: print the address, don't open a browser. |
| `-p`, `--print PROMPT` | | Headless: run one request, print the answer, exit. `-` reads the prompt from stdin. No one can be asked, so a call that needs approval is refused; allow changes with `--mode accept-edits` or `--yes` ([headless mode](../user-guide/headless.md)). |
| `--output-format` | `text` | With `-p`: `text`, `json` or `stream-json`. An error without `-p`. |
| `--max-cost USD` | the `limits.cost` setting | Stop when this chat has cost this much (the [cost limit](../user-guide/audit-and-limits.md), for this run). |
| `--think` | off | For thinking models (e.g. `qwen3:4b`): ask for reasoning in a separate field and show it dimmed. |

## `harness graph`

```text
harness graph build [--workspace PATH]
harness graph query "TEXT" [-n N] [--workspace PATH]
harness graph serve [--workspace PATH]
```

The [code graph](../user-guide/code-graph.md) without the agent. `--workspace` defaults to `workspace`, like `harness` itself, and goes after the action.

| Action | Description |
|---|---|
| `build` | Create or update the index in `<workspace>/.harness/graph/index.sqlite`, and print the number of files and symbols, how many files were read again, and the time. Incremental: a second run reads only what changed. |
| `query "TEXT"` | Print what `context_for` would answer: the `-n` (default 8) files most relevant to `TEXT`, each with its line ranges. |
| `serve` | Answer the five graph questions as an MCP server on stdin and stdout (logs go to stderr), for another agent or an editor. |

Flags override settings files and `HARNESS_*` environment variables; see
[configuration](configuration.md).

Exit: `/bye`, Ctrl+D, or Ctrl+C at the prompt. With `--web`: Ctrl+C in the server's terminal.
