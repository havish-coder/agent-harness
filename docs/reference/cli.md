# CLI reference

```text
opengo [--provider NAME] [--model MODEL] [--base-url URL] [--fallback-model MODEL] [--workspace PATH] [--max-steps N] [--context-window TOKENS|auto] [--mode MODE] [--yes] [--trust] [--no-stream] [--think] [--plain] [--show-config] [--check-model [MODEL]] [-c] [-r [CHAT]] [--no-save] [--fresh] [--worktree NAME] [--web [PORT]] [--no-browser] [-p PROMPT] [--output-format FORMAT] [--max-cost USD]
```

| Flag | Default | Description |
|---|---|---|
| `--provider` | `ollama` | Where the model runs: `ollama`, `anthropic`, `ollama-openai`, `lmstudio`, `openai`, `groq`, `openrouter`, `gemini`, `nvidia`. See [models](../user-guide/models.md). |
| `--model` | `qwen3:4b-instruct` for Ollama | Model name. Must support tool calling. Required for cloud providers. |
| `--base-url` | the provider's | Another server address, e.g. any OpenAI-compatible server. |
| `--fallback-model` | none | A second model on the same provider, used when the main one keeps failing with temporary errors. |
| `--workspace` | the current folder | Folder the agent works in. Must exist. The home folder or a drive root is allowed, with a warning, and the code graph won't index it. |
| `--max-steps` | `20` | Maximum model calls per request before the agent stops. |
| `--context-window` | `auto` | The model's window in tokens: what the harness plans for, and Ollama's `num_ctx`. `auto`: the largest that keeps a local Ollama model on your GPU (8,192 when it can't tell), a cloud model's own window. A number (at least 4,096) is used as it is. `/window` changes it while you work ([a bigger window](../user-guide/context.md#a-bigger-window)). |
| `--mode` | `default` | Permission mode: `default`, `accept-edits`, `plan` or `bypass`. See [permissions](../user-guide/permissions.md). |
| `--yes` | off | Same as `--mode bypass`: tool calls run without asking, except deny rules and protected paths. Only for throwaway folders. |
| `--trust` | off | Treat this folder as your own project for this run only, nothing saved (`/trust` saves it). Files and command output stop counting as untrusted content, so a headless `-p` run isn't refused after its first `read_file` ([untrusted content](../user-guide/untrusted-content.md)). |
| `--version` | | Print the version and exit. |
| `--no-stream` | off | Wait for each complete reply instead of showing text as it is generated. |
| `--plain` | off | Plain text: no colours, Markdown rendering or spinner. Automatic when output isn't a terminal, or when `NO_COLOR` is set. |
| `--show-config` | | Print the effective settings and which layer each came from, then exit. |
| `--check-model [MODEL]` | | Run three small tasks to see whether a model can use the harness's tools, then exit: `pong` (one reply, no tools), `two-step` (a value it can only get by reading one file and then the file that one names) and `edit` (a one-line change). One line each, and exit code 1 if any fails. Runs in throwaway folders and saves nothing. With no `MODEL`, checks the configured one. See [models](../user-guide/models.md#checking-a-model). |
| `-c`, `--continue` | off | Carry on with the most recent chat in this folder that isn't open in another terminal ([chats](../user-guide/chats.md)). |
| `-r`, `--resume [CHAT]` | | Carry on with a saved chat: its number in `/chats`, a word from its title, or the start of its id. With no value, choose from a list. |
| `--fresh` | off | Don't read the project's progress journal this time ([journal](../user-guide/journal.md)). |
| `--no-save` | off | Don't save this conversation (the `save_chats` setting, for one run). |
| `--worktree NAME` | | Work in a git worktree of your own: `<repository>/.harness/worktrees/NAME` on branch `harness/NAME`, made from the commit checked out now, or resumed. Removed when you leave if nothing in it changed; otherwise kept, with the commands to carry on, merge or remove it ([worktrees](../user-guide/worktrees.md)). |
| `--web [PORT]` | | Open the agent in your browser instead of the terminal: a server on `127.0.0.1`, port 8765, or a free one when another terminal has it (`--web 8765` is the same as `--web`); any other port you give must be free, or it is an error (`0` picks a free one). Prints the address with its key and opens it ([web UI](../user-guide/web-ui.md)). |
| `--no-browser` | off | With `--web`: print the address, don't open a browser. |
| `-p`, `--print PROMPT` | | Headless: run one request, print the answer, exit. `-` reads the prompt from stdin. No one can be asked, so a call that needs approval is refused; allow changes with `--mode accept-edits` or `--yes` ([headless mode](../user-guide/headless.md)). |
| `--output-format` | `text` | With `-p`: `text`, `json` or `stream-json`. An error without `-p`. |
| `--max-cost USD` | the `limits.cost` setting | Stop when this chat has cost this much (the [cost limit](../user-guide/audit-and-limits.md), for this run). |
| `--think` | off | For thinking models (e.g. `qwen3:4b`): ask for reasoning in a separate field and show it dimmed. |

## `opengo setup`

```text
opengo setup
```

Asks a few questions and writes `~/.harness/settings.json` (other keys kept): the provider and the model, and for Ollama the slowest
speed you accept (`min_speed`, default 25 tokens a second), an offer to switch Ollama to a quantized KV cache (on Windows it runs `setx`
for `OLLAMA_FLASH_ATTENTION` and `OLLAMA_KV_CACHE_TYPE`, restarts the Ollama app and waits for it; elsewhere it prints the commands), then a
benchmark that saves `context_window` and `min_speed`. A cloud model the harness has no window for gets a question for its window and
reply limit. No agent runs. See [measured windows](../user-guide/context.md#measured-the-biggest-window-that-is-still-fast-enough).

## `opengo doctor`

```text
opengo doctor [--fix]
```

Checks the installation and says what is wrong and what to do, one line per check (`ok`, `warn` or `error`), then a summary line. It
checks:
- that every settings layer loads, and any warnings;
- damaged files (`trusted-folders.json`, `plugins.json`) and damaged caches;
- for a cloud provider, whether its key is present. Only the variable name is shown, never the key, and no cloud server is called;
- for Ollama or the direct engine, that Ollama answers on this computer, that the model is installed and that it reports tool support;
- that `git` is on the PATH;
- whether the folder is the harness's own repository;
- how many lock files there are. A lock file nobody holds is normal: the system releases a lock when its program exits.

Exit code 1 if any check is an `error`. `--fix` does only the safe thing: it moves a damaged cache aside so it is rebuilt. It never
changes settings, notes, the journal, chats, keys or plugin state; for those it says what to do. `/doctor` runs the same checks inside
a chat, without `--fix`. To test whether a model can use the tools, use `--check-model`.

```text
ok     settings  every settings layer loads
ok     files  trusted-folders.json and plugins.json are readable
ok     caches  no damaged caches
ok     provider  provider ollama needs no key
ok     ollama  Ollama answers and qwen3:4b-instruct is installed
ok     git  git is on PATH
warn   workspace  C:\Desktop\OpenGo is the harness's own repository
       what to do: start in a project folder: test builds keep landing here
0 error(s), 1 warning(s), 6 ok
```

## `opengo mcp-serve` and `opengo acp`

```text
opengo mcp-serve [--workspace PATH] [--mode MODE] [--trust] [--provider NAME] [--model MODEL] [--base-url URL]
opengo acp [--mode MODE] [--provider NAME] [--model MODEL] [--base-url URL]
```

Started by another program, not by you: `mcp-serve` by an MCP client (another agent), `acp` by an editor that speaks the Agent Client Protocol. Both talk JSON-RPC over standard input and output, and print their own messages on standard error. The workspace, mode, trust and model come only from these arguments and your settings. `acp` has no `--trust`, since its folder is chosen by the editor: trust a project once with `/trust` in a terminal. See [serving](../user-guide/serving.md).

## `opengo graph`

```text
opengo graph build [--workspace PATH]
opengo graph query "TEXT" [-n N] [--workspace PATH]
opengo graph view [--no-open] [--workspace PATH]
opengo graph serve [--workspace PATH]
```

The [code graph](../user-guide/code-graph.md) without the agent. `--workspace` defaults to the current folder, like `opengo` itself, and goes after the action. In the home folder or a drive root it refuses (too big to index). If another terminal is refreshing the index at that moment, the command says so and uses the index as it is.

| Action | Description |
|---|---|
| `build` | Create or update the index in `<workspace>/.harness/graph/index.sqlite`, and print the number of files and symbols, how many files were read again, and the time. Incremental: a second run reads only what changed. |
| `query "TEXT"` | Print what `context_for` would answer: the `-n` (default 8) files most relevant to `TEXT`, each with its line ranges. |
| `view` | Refresh the index, write an offline HTML map of the files to `<workspace>/.harness/graph/map.html`, print its path and open it in the browser (`--no-open`: don't open). The chat command `/graph` does the same. |
| `serve` | Answer the five graph questions as an MCP server on stdin and stdout (logs go to stderr), for another agent or an editor. |

Flags override settings files and `HARNESS_*` environment variables; see
[configuration](configuration.md).

Exit: `/bye`, Ctrl+D, or Ctrl+C at the prompt. With `--web`: Ctrl+C in the server's terminal.
