# Configuration reference

All settings, their types and defaults. Every setting can also be given as an environment
variable `HARNESS_<NAME>` (upper case) and most as a flag. How the layers combine:
[Configuration](../user-guide/configuration.md).

| Setting | Type | Default | Flag | Description |
|---|---|---|---|---|
| `provider` | string | `"ollama"` | `--provider` | Where the model runs; see [models](../user-guide/models.md) and [providers](../user-guide/providers.md). `/provider` changes it for the chat in progress. Not accepted from project settings or `settings.local.json`: it decides where your prompts and your API key go. |
| `model` | string or null | provider's default | `--model` | Model name. |
| `plan_model` | string or null | null | | The model for plan mode, for example a thinking one (`qwen3:4b-thinking`): entering plan mode switches to it, and leaving plan mode (your yes to a plan, or `/plan` off) switches back to `model`. With the direct engine each switch restarts it (about 15 seconds). A `/model` while planning is kept. Starting the harness already in plan mode (`--mode plan`) doesn't switch ([plan mode](../user-guide/plan-mode.md)). |
| `utility_model` | string | "" | | A model for small side jobs on the same provider as `model`. Today that is the thinking summary below, used when `summary_model` is empty. `/provider` to another provider clears it. |
| `summary_model` | string | "" | | The model that summarises the reasoning of a reply cut off by the output limit while it was still thinking, so the continued reply goes on from the summary instead of thinking again. Empty: `utility_model`, then `model` when it differs from the model in use (no summary, only the last 2,000 characters of the reasoning, otherwise). The reasoning is sent to this model, which uses the same provider as `model` ([plan mode](../user-guide/plan-mode.md)). |
| `base_url` | string or null | provider's default | `--base-url` | Server address. An API key is sent only to the provider's own server or this computer; the address you set here counts as confirmed, one typed in `/provider` or the page is asked about first ([providers](../user-guide/providers.md#a-key-goes-only-where-it-belongs)). Not accepted from project settings or `settings.local.json`. |
| `fallback_model` | string or null | `null` | `--fallback-model` | Second model (same provider) used after retries run out. `/provider` to another provider clears it (and `plan_model`, `summary_model`, `utility_model`) for the session: they name the old provider's models. |
| `temperature` | number or null | `null` (model default) | | Sampling temperature. |
| `context_window` | integer or `"auto"` | `"auto"` | `HARNESS_CONTEXT_WINDOW` | The window the harness plans for, and the context size requested from Ollama (`num_ctx`). `"auto"`: for a local Ollama model, the largest multiple of 8,192 that fits beside the model in your GPU's memory (8,192 when it can't tell; at most the model's limit or 131,072); for a cloud model, its window by name. A number (at least 4,096) is used as it is, but only with the provider it was written for: a number in your user settings beside `"provider": "ollama"` is not used when you start on Gemini with `--provider gemini` (the window is then the model's own, and the reason says `your 32,768 is for ollama`). A number from `--context-window` or the environment is always used. `"auto"` uses a saved measurement when there is one (see `min_speed`). Also `--context-window`, and `/window` for the session ([a bigger window](../user-guide/context.md#a-bigger-window)). |
| `min_speed` | number | `25` | `HARNESS_MIN_SPEED` | The slowest writing speed, in tokens a second, you accept from a local Ollama model. `opengo setup` and `/window auto` measure the largest window that stays at or above it, letting the model spill into system RAM, and save the answer in `~/.harness/cache/hardware.json` (keyed by it, Ollama's version, the model and your GPU). Must be above 0 ([measured windows](../user-guide/context.md#measured-the-biggest-window-that-is-still-fast-enough)). |
| `microcompact` | boolean | `true` | | When the conversation fills the window, replace the oldest results of re-runnable tools (`read_file`, `grep`, `glob`, `list_dir`, `run_shell`, `web_fetch`) with short notes instead of stopping ([context](../user-guide/context.md#when-the-window-fills-clearing-old-results)). |
| `microcompact_keep` | integer | `2` | | The newest this many results of those tools that are big enough to be worth a note (about 150 tokens) are kept whole (at least 1). |
| `auto_compact` | boolean | `true` | | When clearing old results isn't enough and the conversation no longer fits the window, ask the model to summarise the older messages and carry on from the summary ([context](../user-guide/context.md#summarising-the-conversation-compact)). `/compact` works either way. |
| `rolling_summary` | boolean | `true` | | While you are idle, write short digests of a long conversation in the background, and when it passes `rolling_threshold` start the next request from them instead of the whole history ([context](../user-guide/context.md#summarising-in-the-background-the-rolling-summary)). Falls back to `auto_compact` when the digests aren't ready. |
| `rolling_threshold` | number | `0.6` | | The conversation (not the system prompt or tool definitions) uses this share of the room it has: rolling starts over from the digests. Digests begin at half of it. |
| `rolling_share` | number | `0.12` | | The summary may use this share of the context window (a single digest or chapter never more than 80% of the reply reserve). |
| `save_chats` | boolean | `true` | `--no-save` | Keep each conversation on disk so it can be resumed ([chats](../user-guide/chats.md)). Not accepted from project settings. |
| `chat_retention_days` | integer | `30` | | Delete this project's saved chats not used for this many days when a session starts; `0` keeps them. Not accepted from project settings. |
| `memory` | boolean | `true` | | Read `HARNESS.md` / `AGENTS.md` / `HARNESS.local.md` files into the system prompt ([memory](../user-guide/memory.md)). Not accepted from project settings. |
| `auto_memory` | string | `"ask"` | | Notes the agent saves for itself ([notes](../user-guide/auto-memory.md)): `ask` asks each time, `on` saves without asking while the chat has read no untrusted content, `off` removes the tools. Not accepted from project settings. |
| `journal` | string | `"ask"` | | The project's progress journal ([journal](../user-guide/journal.md)): `ask` offers one the first time a turn changes something, `on` keeps one without asking, `off` neither reads nor writes it. `"never"` in the question writes `off` to `.harness/settings.local.json`. Not accepted from project settings. |
| `subagents` | boolean | `true` | | Give the agent `delegate` and the sentence in the prompt that says when to use it ([sub-agents](../user-guide/sub-agents.md)). A project may set it. |
| `plan_steps` | boolean | `false` | | How an approved plan is built. Off: one request, the model keeps its own todo list and works through the plan itself, and asks the harness for help when it is stuck ([plan mode](../user-guide/plan-mode.md)). On: the old way, the plan is split into small steps that are sent one at a time and proved by the harness. |
| `specialists` | boolean | `false` | | In an approved plan, a step that names a Python file and has a harness proof is built by a Builder and, if its proof fails, a Fixer: two clean chats that see only the step and the file (at most 4 model calls each, 2 Fixer tries), not by the main agent. Their writes ask like any other. Off: the main agent does every step. |
| `parallel_subagents` | `"auto"` or 1 to 6 | `"auto"` | | How many [sub-agents](../user-guide/sub-agents.md#several-at-the-same-time) may work at the same time. `auto`: 3 when the model runs on the internet, 1 for a model on this computer or your network. The direct engine always takes one. A project may set it. |
| `subagent_approval` | string | `"user"` | | Who answers a sub-agent's routine permission questions ([sub-agents](../user-guide/sub-agents.md#letting-the-main-agent-approve)): `user` asks you (today's behaviour), `parent` lets the main agent's model review them. Protected paths, ask rules and anything after untrusted content still ask you. Not accepted from project settings. |
| `background_tasks` | boolean | `true` | | Let commands run in the background: the `background` parameter of `run_shell`, `task_output` and `task_stop` ([background tasks](../user-guide/background-tasks.md)). A project may set it. |
| `skills` | boolean | `true` | | Read skills: their list in the prompt, `use_skill`, and the commands ([skills](../user-guide/skills.md)). A project may set it. |
| `advisor` | boolean | `false` | | An optional reviewer reads the conversation every `advisor_every` tool calls and sends one correction or nothing ([advisor](../user-guide/advisor.md)). |
| `advisor_every` | integer | `8` | | Tool calls of the main agent between reviews. |
| `advisor_max` | integer | `3` | | Reviews per request at most. |
| `advisor_provider` | string | `""` | | The reviewer's provider; empty: the session's. Not accepted from project settings or `settings.local.json`. |
| `advisor_model` | string | `""` | | The reviewer's model; empty: the session's model on the same provider, else that provider's default. |
| `advisor_base_url` | string | `""` | | The reviewer's server address. Not accepted from project settings or `settings.local.json`. |
| `prove_fixes` | boolean | `true` | | Run a test command that failed again after the code was changed, and say after the answer whether the fix is proved ([terminal](../user-guide/terminal.md#proof-that-a-fix-works)). |
| `clear_old_requests` | boolean | `true` | | At the start of each request, replace the tool results of requests before the previous one with short notes, once at least 2,000 tokens can be cleared ([context](../user-guide/context.md#clearing-the-results-of-earlier-requests)). |
| `context_budget` | `"auto"` or integer | `"auto"` | `HARNESS_CONTEXT_BUDGET` | The size clearing and summarising are planned against. `"auto"`: the whole window. A number, for a free tier or to spend less, is capped at the window. The model is still told its full window. |
| `profile` | string | `"auto"` | | How much of the window the system prompt may use: `small` (15%, with optional sections capped), `full` (25%), or `auto` (`small` for a local Ollama model of 8B parameters or fewer, else `full`). See [context](../user-guide/context.md#the-system-prompt). |
| `tool_search` | string | `"auto"` | | Hold back the definitions of rarely used tools until the model finds them with `tool_search`: `auto` (when the definitions take more than 15% of the window; an MCP server's tools when they alone take more than 15%), `on`, `off` ([tool search](../user-guide/tool-search.md)). A project may set it. |
| `todo` | boolean | `true` | | Give the agent the `todo_write` tool, the prompt sentence that says when to use it, and the nudge when it tries to finish with items open ([todo](../user-guide/todo.md)). A project may set it. |
| `graph` | boolean | `true` | | Give the agent the code-graph tools (`context_for`, `find_symbol`, `read_symbol`, `related`, `repo_map`) and the prompt sentence that says to use them before reading whole files ([code graph](../user-guide/code-graph.md)). The index is kept in `.harness/graph/`. A project may set it. |
| `file_history` | boolean | `true` | | Keep a copy of each file before `edit_file`, `write_file` or `write_function` changes it, for `/undo` and `/rewind` ([undo](../user-guide/undo.md)). Not accepted from project settings. |
| `max_output_tokens` | integer | `8192` | | Longest reply the model may write, in tokens. Stops a model that keeps repeating itself; a reply cut off here ends with a note. |
| `max_steps` | integer | `100` | `--max-steps` | Maximum model calls per request. A run that repeats the same call or the same error 4 times ends sooner, and [`limits`](../user-guide/audit-and-limits.md) still apply. |
| `stream` | boolean | `true` | `--no-stream` | Show answers as they are generated. |
| `think` | boolean | `false` | `--think` | Ask thinking models for separate reasoning. |
| `engine` | `"ollama"`, `"direct"` | `"ollama"` | `HARNESS_ENGINE` | Who runs a local model. `"direct"`: the `llama-server` inside Ollama, started by the harness with part of the model in RAM so that a long chat stays fast on a small GPU ([the direct engine](../user-guide/context.md#the-direct-engine-a-long-chat-on-a-small-gpu)); Ollama takes over when it can't be used. `/engine` changes it for the session. Not accepted from project settings. |
| `keep_alive` | string | `"30m"` | | How long Ollama keeps the model loaded while idle (`"30m"`, `"2h"`, `"-1"` = forever). Ollama's own default, 5 minutes, makes a long pause cost a slow reload. Ollama only. |
| `shell` | string or null | `null` (auto) | | `bash`, `pwsh` or `powershell` for `run_shell`. |
| `max_retries` | integer | `4` | | Retries for temporary model-server failures. |
| `output_style` | string | `"default"` | | The [output style](../user-guide/styles-and-status.md) to start with. |
| `theme` | `"hud"` or `"classic"` | `"hud"` | `HARNESS_THEME` | The terminal look. `"hud"`: the [board look](../user-guide/terminal.md#the-look), with a start-up screen, a status bar under the prompt and stones for steps. `"classic"`: the plain banner and colours. The `--plain` flag and `NO_COLOR` always give the no-colour look. |
| `status_line` | string or null | `null` | | A command whose first output line replaces the status line. Not accepted from project settings. |
| `permission_mode` | string | `"default"` | `--mode`, `--yes` | `default`, `accept-edits`, `plan` or `bypass` ([permissions](../user-guide/permissions.md)). Not accepted from project settings. |
| `permissions` | object | `{}` | | `{"allow": [...], "ask": [...], "deny": [...]}`, rules like `run_shell(git status*)`. Rules from all layers add up. Project settings may not add `allow` rules. In the environment: JSON. |
| `sandbox` | string | `"auto"` | | `off`, `auto` or `on`: run commands in an OS sandbox ([the command sandbox](../user-guide/sandbox.md)). Not accepted from project settings. |
| `sandbox_network` | boolean | `true` | | May sandboxed commands use the network? Not accepted from project settings. |
| `audit_log` | boolean | `true` | | Keep the [audit log](../user-guide/audit-and-limits.md) in `~/.harness/audit/`. Not accepted from project settings. |
| `redact_secrets` | boolean | `true` | | Hide secrets in tool results and exported chats. Not accepted from project settings. |
| `limits` | object | `{"tool_calls": 500, "cost": 5.0, "tokens": null, "minutes": null}` | `HARNESS_LIMITS` (JSON) | Per-chat limits; `null` = none. Layers change only the keys they name. Not accepted from project settings. |
| `hooks` | object | `{}` | `HARNESS_HOOKS` (JSON) | `{"pre_tool_use": [{"command": "...", "match": "run_shell(git push*)", "timeout": 10}], "post_tool_use": [...], "user_prompt_submit": [...]}`. Hooks from all layers add up; a project's hooks run only in a trusted folder ([hooks](../user-guide/hooks.md)). |
| `web_fetch` | boolean | `true` | | Give the agent the `web_fetch` tool ([Reading web pages](../user-guide/web.md)). |
| `web_search` | boolean | `true` | | Give the agent the `web_search` tool, no key needed ([Searching](../user-guide/web.md#searching)). |
| `web_search_service` | string | `"auto"` | | Who searches: `"auto"` (Parallel, then Exa, then DuckDuckGo, as each fails; one you have a key for first), or only `"parallel"`, `"exa"` or `"duckduckgo"`. |
| `web_allow_local` | list of strings | `[]` | `HARNESS_WEB_ALLOW_LOCAL` (separated like `PATH`) | `host` or `host:port` entries `web_fetch` may reach on your own machine or network, such as `localhost:3000`. Not accepted from project settings. |
| `fence_untrusted` | boolean | `true` | | Wrap file text, command output and web pages in `<untrusted>` tags and tell the model they are data ([untrusted content](../user-guide/untrusted-content.md)). Not accepted from project settings. |
| `shell_env_keep` | list of strings | `[]` | `HARNESS_SHELL_ENV_KEEP` (separated like `PATH`) | Environment variables commands may see even though they look secret (for example `SSH_AUTH_SOCK` to let `git push` use your ssh agent). Names are compared without case. Not accepted from project settings. |
| `mcp_servers` | object | `{}` | `HARNESS_MCP_SERVERS` (JSON) | Programs that give the agent tools over MCP: `{"name": {"command": "npx", "args": [...], "env": ["VAR_NAME"], "trusted": false}}`. `env` lists names of variables to pass on even though they look secret; `trusted` means the results are yours, not untrusted content. Servers from all your layers add up; one of the same name replaces the earlier. **Only from your user settings**, the environment or a flag: not from project settings, nor from `settings.local.json` ([MCP servers](../user-guide/mcp.md)). |
| `additional_directories` | list of strings | `[]` | | Folders outside the workspace the file tools may also use ([workspace](../user-guide/workspace.md)). Relative to the workspace. Not accepted from project settings. |
| `model_options` | object | `{}` | `HARNESS_MODEL_OPTIONS` (JSON) | Sampling per model name, over the model file and `temperature`: keys `temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty`, `repeat_penalty` (numbers; others are dropped with a warning). Used by Ollama and the direct engine. Merged per model across layers. Example: `{"qwen3:4b-thinking": {"presence_penalty": 1.2}}`. Never set `temperature` to 0 for a thinking model: Qwen warns that greedy decoding makes it loop (use about 0.6). |
| `prices` | object | `{}` | | Extra prices: model-name prefix → `{"input", "output", "cache_read", "cache_write"}` in US dollars per million tokens. Merged across layers. |

Environment values are converted to the setting's type: booleans accept `1`, `true`, `yes`,
`on` (anything else is false); numbers must parse; lists are separated like `PATH` (`;` on Windows,
`:` elsewhere).

## Files
| Layer | Path |
|---|---|
| user | `~/.harness/settings.json` (or `$HARNESS_HOME/settings.json`) |
| project | `<workspace>/.harness/settings.json` |
| local | `<workspace>/.harness/settings.local.json` (keep it out of git: a tracked one counts as project settings until you `/trust` the folder) |
| secrets | `~/.harness/.env` (any variable; `/key NAME` and the page's settings drawer write the providers' API keys there, in plain text, and the agent may not read or change this file), `<workspace>/.env` (the providers' API keys only) |

## Validation
| Problem | Result |
|---|---|
| unknown setting | warning, with the closest known name |
| wrong type (e.g. `"max_steps": "ten"`, `"stream": 1`) | error |
| invalid JSON | error with the line number |
| a setting named like a secret (`api_key`, `token`, `secret`, `password`) | error |
| a value that looks like an API key (`sk-...`, `sk-ant-...`, `gsk_...`, `AIza...`) | error |
| project settings, or `settings.local.json`, that set `provider` or `base_url` (they decide where your prompts and your API key go) | warning; the value is ignored. Set them in your user settings, the environment or a flag ([providers](../user-guide/providers.md#a-key-goes-only-where-it-belongs)) |
| a workspace `.env` not ignored by git | warning |
| a workspace `.env` that sets anything but a provider's API key | warning naming the variables; they are ignored |
| project settings that set `status_line` (it runs a program), `additional_directories` (it widens access) `permission_mode` (it decides what runs without asking), `shell_env_keep` (it hands your secrets to commands) or `fence_untrusted` (it removes a protection) or `web_allow_local` (it lets web_fetch reach your own network) | warning; the value is ignored |
| project or `settings.local.json` settings that set `mcp_servers` (it starts programs, and a repository could ship either file) | warning; the value is ignored |
| an `mcp_servers` entry without a `command`, with an unknown key, a name that isn't 1-30 letters, digits, `-` or `_` (or contains `__`), `args` or `env` that aren't lists of strings, or `trusted` that isn't a boolean | error |
| project settings with `allow` rules | warning; the allow rules are ignored, `ask` and `deny` rules are kept |
| a `settings.local.json` that git tracks (so it came with the repository) in a folder you haven't trusted | warning; it counts as project settings, so the rows above apply to it and its hooks wait for `/trust`. After `/trust`, restart to use the rest. A `settings.local.json` git doesn't track (one you wrote, or the one `"journal": "off"` is saved to) is yours and needs no trust |
| a rule that can't be read (`run shell`, `run_shell()`), or an unknown key under `permissions` | error |
| a rule naming a tool that doesn't exist | warning at start |
