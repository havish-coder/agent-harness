# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the version
is below 1.0, minor releases may contain breaking changes.

## [Unreleased]

## [0.11.1] - 2026-12-29

### Added
- **Sub-agents work at the same time on a cloud model**, up to three (`parallel_subagents`: `auto` or 1 to 6). It applies to several `delegate` calls in one
  reply and to `delegate_batch`. Tools, questions and edits still happen one at a time, Esc stops all of them, and a local model keeps to one. See
  [sub-agents](docs/user-guide/sub-agents.md#several-at-the-same-time) and [ADR 0084](docs/adr/0084-sub-agents-work-side-by-side-on-a-cloud-model.md).

### Security
- **Commands that plainly erase the computer are refused** in every mode, `bypass` included: `rm -rf /`, your home folder, a drive, formatting a disk; in bash, PowerShell and `cmd`.
  The command's text is read, so a script or `python -c` that does the same isn't seen.
- A deny rule such as `run_shell(git push*)` also stops `git -C . push`, and a command that hides what it runs asks when you have such a rule.
- A question says first when a command looks at or changes something **outside your project**.
- Reading `.env`, key and credential files asks; a search over a folder leaves them out.
- OpenGo warns when it is started in a folder that holds several projects: the agent can read all of them.
- See [permissions](docs/user-guide/permissions.md#what-never-runs) and [ADR 0085](docs/adr/0085-some-commands-never-run-and-a-no-ends-the-asking.md).

### Changed
- **A plain "no" ends the asking for that request**, so the agent can't look for another way round. `n: why` still means "no, do it like this".
- Asking for a guide ("guide me to run this", "how do I test it?") gets an answer. The harness used to tell the agent to run it.
- A request may take 100 steps instead of 20 (`max_steps`): a real job stopped at 20 in the middle of a fix. A run that goes in circles is still stopped
  after 4 repeats, and a chat after 500 tool calls.

### Fixed
- **The secret filter no longer hides ordinary code.** `pass_count = pass_count + 1;` looked like a password ("pass"), so the model got a line it couldn't
  read and its edits of that line failed. In a code file an unquoted value is now shown as the variable it is; quoted strings, comments and everything in
  `.env`, YAML and shell text are hidden as before. See [secrets](docs/user-guide/audit-and-limits.md#secrets-are-hidden-from-the-model).
- The edit tools refuse to write `[REDACTED: ...]` into a file: the agent is told what it means and to work around that line.
- With `nvidia` and `openrouter`, a model name without its maker works: `nemotron-3.5-super-vl-120b-a12b` is completed to
  `nvidia/nemotron-3.5-super-vl-120b-a12b` when exactly one model on the service's list fits. It used to be saved as typed, and every request failed with
  `404 page not found`.
- A model name that isn't on the service's list is said to be so, with the nearest names, in `/model`, `/provider`, `opengo setup` and the 404 error itself.
- `opengo setup` clears what was set for the previous provider (plan, fallback, summary and utility model, context window) when you choose another one, and
  says what it cleared. A local `plan_model` made `/plan` fail on a cloud provider.
- `opengo setup` no longer asks for the window of a known model typed with its maker (`nvidia/nemotron-3.5-super-...`).

## [0.11.0] - 2026-12-28

### Added
- **The project is now called OpenGo**, and is a package: `pip install opengo`, then `opengo`. The terminal interface comes with it. The command
  is `opengo` instead of `harness`, and the code is the Python package `opengo` (another package on PyPI installs a `harness` folder and command). The
  `~/.harness` folder with your settings and keys, a project's `.harness` folder and the `HARNESS_...` variables stay as they are.
- Provider `nvidia`: NVIDIA's API catalog, with `NVIDIA_API_KEY` (`/key nvidia`, `/models nvidia`, `/provider nvidia ORG/MODEL`, the web
  drawer and `harness setup`). Keys that look like `nvapi-...` are hidden wherever they appear.
  See [models](docs/user-guide/models.md#providers).
- Proof that a fix works: when a test command failed and the agent then changed code, the harness runs the same command again before the answer
  stands, sends a failure back to the agent, and says after the answer `✓ Proved` or `✗ Not proved` with the reason. A test file that changed in between
  is never a proof. When the agent edits before it tests, the test is run in a temporary copy without the change. On by default (`prove_fixes`). See [terminal](docs/user-guide/terminal.md#proof-that-a-fix-works) and
  [ADR 0081](docs/adr/0081-the-harness-proves-a-fix-with-the-test-that-failed.md).
- A menu of the commands opens as soon as you type `/`, in the terminal and in the page: each with what it does, narrowed as you type; ↑ ↓ and
  Enter run one, Tab fills it in. It finds a command by any part of its name (`/test` finds `/fix-tests`) and by its other names.
- A model's thinking is one line, *Thought for 12 s*, instead of pages before every answer. **Ctrl+O** (or `/thinking`) opens it in the terminal, a click in the page.
  The classic look and `--plain` still print it.
- `opengo --version`.
- What you typed stands on a coloured band in the terminal, so it is easy to find when you scroll back.
- Scenario evals: `scripts/eval.py` runs 14 small jobs ([`evals/`](evals/README.md)) with hidden tests on any model and counts how many were solved
  and how many answers claimed success falsely. A stalled server or a refused request is shown and isn't scored.
- `scripts/model_speed.py` asks several cloud models for one small tool call each and lists the ones that answer, fastest first.

### Fixed
- The web page shows whether a fix is proved under the answer, and again after a reload. It was one line in the Event Log.
- A cloud model's thinking is read under either name servers use for it (`reasoning_content` or `reasoning`): under the second it looked like silence.
- With `nvidia`, a stream that sends nothing for 90 seconds is given up and tried again (it was 5 minutes).
- **Web search works again.** DuckDuckGo refuses programs since December, so every search failed. `web_search` now asks Parallel, then Exa, then DuckDuckGo, the
  next one when one fails, with no key needed (`/key exa` or `/key parallel` raises their limits; `web_search_service` picks one). Results have dates and stay
  short. When nothing answers, the agent is told to say so and not to guess addresses. See [searching](docs/user-guide/web.md#searching).
- Asked only for a report ("run the tests and tell me if they pass, don't change any file"), the harness no longer tells the model to fix a command that
  failed. That reminder made a model edit a file it was told to leave alone (found by the new evals).

### Changed
- **A new look for the terminal and the web page, drawn from the game of Go**: you play black, the agent plays white. In the page every step is a
  numbered stone and the Run Graph is a Go board with the same numbers; the conversation is one sheet instead of cards and bubbles. In the
  terminal, a small board fills with stones as the context window does, and the start-up screen fits in a few lines. One colour
  (wood) always means it is your move. `"theme": "classic"` still gives the plain terminal. See [the web page](docs/user-guide/web-ui.md#the-page)
  and [the terminal](docs/user-guide/terminal.md#the-look).
- **API models use their whole window.** `context_budget` is no longer capped at 128,000 for cloud providers: long chats send more tokens per call, so set
  it to a number on a free tier or to spend less. OpenRouter and NVIDIA are asked how big a model is; the current Claude, GPT and other models are 1,000,000
  in the table (Claude was 200,000), names with a maker in front (`nvidia/...`) are recognised, and an unknown model gets 128,000 instead of 32,000.
- `harness setup` takes a window size it didn't measure (any size of at least 4,096), with a warning that it may be slower or
  not fit in memory; before, only sizes in the table were accepted. The measurement says from which size on it skipped sizes that
  wouldn't fit in GPU memory plus free RAM, so a table with one row is explained.

## [0.10.0] - 2026-12-20

### Added
- Fewer tokens per call, measured on a real 58-call Gemini session. At the start of each request the tool results of
  requests before the previous one are replaced by short notes (`clear_old_requests`, on by default; at most once per
  request, once 2,000 tokens can go): 1.85M to 1.45M input tokens (21.7%), with every request, answer and tool call
  kept. For a cloud provider, clearing and summarising are planned against at most 128,000 tokens (`context_budget`),
  so they start on a 1,000,000-token window too. See [context](docs/user-guide/context.md#clearing-the-results-of-earlier-requests).
- A used-up quota or rate limit is said plainly: the provider, the status, how long to wait (the server's Retry-After), and
  what to do (`/provider`, `/key`). Every provider error that is retried, falls back or ends a request is written to the
  audit log (`provider_error`: provider, model, status, retry-after, quota or not, outcome), without the server's text.
- On Windows with Git Bash, `run_shell` tells the model to write Windows paths with forward slashes, and a failed command
  that had a backslash path gets a hint saying why (Bash treats `\` as an escape character).
- `delegate_batch(jobs)`: up to 6 sub-agent jobs in one call, run one after another, returned as a JSON list. A job with a JSON Schema has
  its answer checked (stdlib validator: types, required, properties, items, enum) with one retry; a failed job is an error entry and the
  others are kept. At most 12 sub-agent runs per request. See [sub-agents](docs/user-guide/sub-agents.md#several-jobs-at-once-delegate_batch).
- `harness mcp-serve`: an MCP server another agent can start, with the tools `run_task(prompt, chat_id?)` and `list_chats()`. The answer comes
  with a footer (model calls, files changed, warnings, the chat id). `harness acp`: an Agent Client Protocol agent for editors. It streams the
  reply, tool calls and the to-do list as session updates and asks permission in the editor. For both, the workspace, mode, trust and model
  come only from the command line and your settings; an editor's MCP servers are ignored and its folder isn't trusted (`acp` has no `--trust`; a home folder or drive root is refused). See
  [serving](docs/user-guide/serving.md) and [ADR 0079](docs/adr/0079-other-programs-drive-the-harness-over-stdio-and-change-none-of-its-rules.md).
- An optional advisor (`advisor`, `/advisor on`) reads the conversation every `advisor_every` tool calls (default 8, at most
  `advisor_max` 3 times a request) and sends the agent one short correction, or nothing. It looks for repeated actions, results the
  tool results don't show, questions the agent could answer itself, scope creep and ignored constraints. It can use another provider
  or model (`advisor_provider` and `advisor_base_url` are user-only); it fails open and its calls count in `/cost`. See
  [advisor](docs/user-guide/advisor.md) and [ADR 0078](docs/adr/0078-an-advisor-reads-the-conversation-and-says-one-thing-or-nothing.md).
- `harness doctor [--fix]` and `/doctor` check settings, damaged files and caches, a cloud provider's key (only its name is shown),
  Ollama and the model's tool support, `git`, and whether the folder is the harness's own repository. Each check prints one line with
  what to do, and the command exits with 1 on any error. `--fix` only moves damaged caches aside. See
  [CLI](docs/reference/cli.md#opengo-doctor).
- Setting `profile` (`auto`, `small` or `full`). `small` gives the system prompt 15% of the window instead of 25%, and caps project
  memory, the journal, the notes index and the skills list. `auto` picks it for local Ollama models of 8B parameters or fewer. The role,
  the instructions and the tools don't change. Measured: about 2,786 to 1,548 prompt tokens on a project with memory and a journal.
  `/prompt` and `/context` name the profile. See [ADR 0077](docs/adr/0077-a-small-model-gets-a-smaller-prompt-not-fewer-tools.md).
- `harness --check-model [MODEL]` runs three small tasks in throwaway folders. `pong` is one reply with no tools. `two-step` asks for a
  value that is new on each run and can only be found by reading one file and then the file it names, with any tool (two
  decoy records beside it catch a model that skips the first file). `edit` is a
  one-line change. Each task prints `PASS|FAIL`, its time and its model calls, and a FAIL lists the calls the model made. The command
  exits with 1 if any task fails. Nothing is saved. See [models](docs/user-guide/models.md#checking-a-model).
- `/btw QUESTION`: a side question, answered from the conversation so far with no tools. Nothing is kept: not in the chat, its log, the
  journal or memory. On the web page it is the one command that also runs while a request does.
- Resume after a crash: the saved chat marks where each request starts and ends, including when it is stopped with Esc. Resuming a chat
  whose last request never ended says so, and `/continue` has the agent check the current state before it carries on. See
  [chats](docs/user-guide/chats.md#a-request-that-never-finished).
- `/why`: the last 10 calls that didn't run, newest first, with who said no (a rule and its file, the mode, the workspace edge, a hook,
  or you), the reason, and one next step.
- Setting `utility_model`: the model for small side jobs. The thinking summary uses it when `summary_model` is empty, and a provider
  switch clears it.
- Stage I: API providers in both interfaces. Terminal: `/provider` (the providers, where each key comes from, and the window the model gets; `/provider NAME [MODEL] [--base-url URL]` switches and keeps the chat, asking for a missing key hidden), `/key NAME` (set or replace a key, asked for hidden; `--forget` removes it) and `/models [PROVIDER]`. Web: the settings drawer has an API key field (a password input, sent once, cleared), a model list for every provider (`GET /api/models`) and `POST /api/key`. Keys are saved in `~/.harness/.env` (plain text, owner-only where the system allows; see [providers](docs/user-guide/providers.md)); `Session.switch_provider` is the one implementation, and `/api/connect` now switches in place instead of rebuilding the session. A cloud model keeps its full window by default (`auto`: Gemini 1,000,000, Claude 200,000); an unknown cloud model shows `32,000 (unknown model: set context_window)`.
- A key goes only to its provider's own server (or this computer): for any other host the harness asks first (`/provider`: y/n; the page: a confirmation) and remembers the answer for the session. `provider` and `base_url` can no longer be set by a project's settings or `settings.local.json` (warned, ignored); the address in your own settings, environment or flags counts as confirmed.
- Every API key the process holds (environment, `~/.harness/.env`, one just typed) is hidden by the redactor wherever it appears, whatever its shape; error texts (`ProviderError`, the page's errors) are redacted at the source; the agent may not read or write `~/.harness/.env` (denied, in every permission mode); `/key` and `/provider` lines are not kept in the prompt history; the audit log records only `key_set provider=NAME`.
- Switching provider mid-chat drops the old provider's tool-call extras (Gemini's thought signature), clears `fallback_model`, `plan_model` and `summary_model` (they name the old provider's models) and sets a numeric `context_window` back to `auto`, resets the token calibration and recomputes the window. A Gemini 400 that mentions `thought_signature` after such a switch says to `/compact` or `/reset`.
- Stage H: recovery as tools the model chooses. `harness_help` (always there) answers with the tools that fit what went wrong; the model can also ask in words ("harness help", "I'm stuck": the playbook is sent back, at most once in 3 replies), and the same failure twice adds it to the result. New tools: `search_error` (the harness builds the query, only the error's words leave), `undo_file` (a file back as before the model's last change), `start_over` (the chat cut back to the build request; at most 2 per request) and `check_command` (`python FILE.py ARGS` in a clean copy, judged like a harness proof). The nudges end with "Stuck? Call harness_help."
- Setting `model_options`: sampling per model (`temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty`, `repeat_penalty`), e.g. `{"qwen3:4b-thinking": {"presence_penalty": 1.2}}`, for Ollama and the direct engine (which now also reads `presence_penalty` from a model file); a plan step's request tells the model to think only about that step (stage G-f).
- A reply cut off by the output limit while it was still thinking is continued from a summary of its reasoning (setting `summary_model`, default `model` when it differs from the model in use; stage G-e), not from nothing; the reasoning is sent to that model, and a failed summary falls back to the last 2,000 characters of it.
- Code shown for a Python file the request asks to change is saved, not only nudged: when the reply has no tool call and its code blocks hold whole definitions, the harness makes
  the `write_function` calls itself (asked like any write). Only for a file read and unchanged since, only blocks that merge cleanly, are for that file and aren't introduced as an example.
- `write_file` and `write_function` turn `\n` written as two characters into line breaks when that is surely meant (Python: the code doesn't parse as sent and does fixed; other files: a
  whole file on one line), and say so in the result.
- A failed check or run that prints the program's own usage text gets a hint: check how main reads the arguments for that command line.
- A step that failed the same way twice is searched on the web by the harness (only a cleaned error query leaves the machine); the results come back untrusted, as a `web_search` result in the fresh retry.
- A thinking model for planning only (ADR 0076, setting `plan_model`): plan mode switches to it, your yes to the plan switches back to `model`. When every step of
  a plan is proved and still passes, and the plan covers the whole request, the plan ends without the model's last check. While a plan is built the status line
  says *step 3 of 10 · writing · 412 tokens*.
- The split must carry what the request names (ADR 0075): a command line or quoted text of your request that is in no step makes the harness ask for the split once more, and what is still
  missing is shown with the plan. With `specialists` on, a Python step with no proof the harness can judge gets one from a Tester that sees only the step; it is approved with the plan.
- Specialists build a plan's steps (ADR 0074, setting `specialists`, off by default): a step that names a Python file and has a harness proof goes to a Builder, a clean chat that sees
  only the step and the file, and if the proof fails to a Fixer that sees the failure and the code that matters (2 tries). They have no tools; the harness merges their code and writes it through the
  usual permission question. At most 4 model calls each, streamed so a reply that repeats itself stops and Esc lands. `minigit_eval.py --specialists` also scores the program as it was before the last check.
- The harness runs each plan step's proof itself (ADR 0073). The split asks for `file | what to add | command | expected` before the plan question, which shows each step's command and
  expectation, so one yes covers both. A `python FILE.py ARG...` proof runs in a fresh temporary folder with no shell and is judged by the harness: `prints TEXT`, `prints an id`, `creates PATH`, `page shows TEXT`;
  a non-zero exit, a timeout, a Traceback or words such as *not found* fail it. Earlier proofs run first. A step that fails, or breaks a proved one, goes back once with the real output, and is undone if it
  still breaks a proved step or leaves a file that doesn't parse. A table follows the last check. The yes covers only those commands, never a rule, hook or protected path, and ends after a web read.
- `write_function` (ADR 0071): the model sends a whole function, method or class and the harness puts it into the Python file, keeping everything that wasn't sent. While an approved plan works on a Python
  file it replaces `edit_file`, where a small model sent the same old and new text in 49 of 75 edits. Deny and ask rules and hooks for `edit_file` cover it too.
- An approved plan is carried out in small steps (ADR 0068): the harness has the model split it into `file | what to add | command that proves it` lines, sends them one at a time, and counts a step
  only when a command has succeeded after the last change. `scripts/minigit_eval.py` measures the result on a mini GitHub, judged by `git`: `qwen3:4b-instruct` passes at most 1 of 10 checks so far.
- The direct engine guesses ahead from text already in the chat: rewriting code at 175 tokens a second instead of 24 with a 32K window, 42 instead of 12 with 64K. New text is as fast as before.
- The direct engine (`"engine": "direct"`, `/engine`, ADR 0066): the harness runs the `llama-server` inside Ollama itself and, when the model and a long chat's KV cache
  don't both fit on the GPU, keeps only the feed-forward weights of as few layers as needed in RAM instead of whole layers. Same model, same answers: on a
  4 GB GPU with `qwen3:4b-instruct` and a 32K window, 22 tokens a second instead of 10 with 13,600 tokens in the chat, and a 64K window becomes usable (11). Tool
  calls arrive whole: Ollama drops one the model got slightly wrong without an error. Nothing to download; Ollama takes over when it can't be used.
- `harness graph view` and `/graph`: an interactive, offline HTML map of the project's files (coloured by folder, import links, search, a side panel with each file's symbols and neighbours; tests hidden by default), written to `.harness/graph/map.html` and opened in the browser.
- `subagent_approval` setting: `"parent"` lets the main agent's model approve or refuse a sub-agent's routine permission questions (one call at a time, never "always"; protected paths, ask rules and anything after untrusted content still ask you), with the reason sent back to the sub-agent and every decision audited. Default `"user"`.
- A sci-fi HUD look for the terminal app (`theme` setting, `"hud"` by default, `"classic"` for the old look): a start-up dashboard under the
  title A·G·E  O·F  A·G·E·N·T·S (model, window, KV cache, GPU and RAM, a context ring, a clock), a status bar under the prompt, restyled tool
  lines, errors and an amber approval frame. `/hud` opens a full-screen live version (GPU load, speed sparkline, tokens, cost) until a key is pressed.
- A tool result too long for the model is saved whole in `.harness/tool-results/` (secrets redacted, deleted after a day), and the model
  gets the start plus the path to read or search the rest, instead of losing the middle. `read_file` still pages itself.
- When the provider says the conversation doesn't fit the model's window, the agent makes room (clears old results, then summarises)
  and tries once more, and estimates more carefully from then on.
- A reply cut off by the output-token limit is continued up to twice, and the parts are joined into one answer.
- `harness -p "PROMPT"` runs one request without the terminal UI and exits, with `--output-format text|json|stream-json` and `--max-cost`;
  changes need `--mode accept-edits` or `--yes`. See "Run it from a script" in the README.
- When you edit a file the agent has read, it is told before its next step, with a diff of what changed.
- A line starting with `!` runs a shell command yourself, in the terminal or the web page, without a model turn; the agent sees the output
  with your next request. What the model sees of the output is treated like `run_shell` output: secrets redacted,
  marked as untrusted.
- When you refuse a tool call you can say why: `n: reason` in the terminal, or the "why not?" box on the web page.
  The model reads the reason.
- On the web page you can keep typing while the agent works: messages wait in a queue (up to five, each removable) and run in order;
  Stop keeps the queue without starting it.
- `keep_alive` setting (default `30m`) keeps the Ollama model loaded between turns, so the next request doesn't wait for a reload.
- Output speed in tokens per second after each reply, in the terminal and on the web page (Ollama).
- Tool size limits grow with the context window: tool results, `read_file`'s default lines, shell output, `web_fetch`'s default
  characters and the workspace listing are up to 4x larger at 32K and above. An 8K window is unchanged.
- A code graph: the agent gets `context_for`, `find_symbol`, `read_symbol`, `related` and `repo_map`, which answer
  "where is it" from a SQLite index in `.harness/graph/` (Python by `ast`, other languages by regex), so it reads a few line
  ranges instead of whole files. The index is updated incrementally (only changed files are read; this repository: 375 files in
  1.3 s cold, 0.1 s warm) and honours `.gitignore` and `.git/info/exclude`. `context_for` ranks files by rare words in names,
  paths and docstrings, ignoring filler words. The `graph` setting (default on) turns the tools and a prompt sentence on or off.
- `harness graph build|query "TEXT"|serve`: build the index, ask it from the command line, or offer the same five tools
  to another agent as an MCP server.
- `harness setup`: a wizard that picks the provider and model, offers to switch Ollama to a quantized KV cache (flash attention
  plus `q8_0`, or `q4_0` when needed; on Windows with `setx` and an Ollama restart, elsewhere as printed commands), benchmarks
  window sizes and saves the largest one that still writes at least `min_speed` tokens a second (new setting, default 25). For
  a cloud model it doesn't know, it asks for the window and output limit. ADR 0062.
- The measured window is cached in `~/.harness/cache/hardware.json` (keyed by Ollama's version, the model's digest, the GPU and
  `min_speed`) and used by `context_window: "auto"` at start; `/window auto` measures again. Models whose layers don't all keep
  a KV cache are sized per layer.
- `web_search` (setting `web_search`, default on): searches DuckDuckGo's HTML results page, no key needed, and returns titles,
  links and snippets for `web_fetch` to read. Fetched like `web_fetch` (public addresses only, size and time limits), results
  fenced as untrusted, asked first by the permission rules. ADR 0064.
- Several terminals in one folder: a chat open in one terminal is locked (an operating-system lock, released if the process
  dies), `-c` resumes the newest chat that isn't open elsewhere, and `/resume` says when a chat is open in another terminal. The
  audit log's hash chain stays whole with several writers. ADR 0063.
- MCP servers start at their first tool call: their tool lists are cached in `~/.harness/cache/mcp/`, and `/mcp` shows a server
  not started yet.
- Rolling summary: while you are idle, the harness writes short digests of a long conversation in the background (each request is
  the conversation plus one appended note, so the model server's cache is reused). Once the conversation passes `rolling_threshold`
  of the room it has, your next message starts from the system prompt, the summary and the last exchange, with no wait. A new message
  stops a running digest. Settings `rolling_summary` (default `true`), `rolling_threshold` (`0.6`) and `rolling_share` (`0.12`); a
  `rolling` event; ADR 0065.
- While the model writes something that isn't shown as it comes (a tool call's arguments arrive only when complete), the terminal says so:
  `writing… 1m 20s` after 3 seconds without text (one line after 10 seconds in the plain terminal). Before, a long `write_file` looked like
  a hang.
- The system prompt tells the model to save a file it was asked to make with `write_file` (and say its path), to run code with
  `run_shell` (bash), and to use `background=true` for a program that opens a window or keeps running. If the model still pastes
  a code block of 25 or more lines for a file request without saving it, it is sent back once to save it. Measured with
  `qwen3:4b-instruct`: "make a python file that prints the first 10 prime numbers and run it" now writes the file and runs it.

### Changed
- `write_file` refuses to rewrite a file of 80 lines or more when fewer than 30% of its lines change, and tells the model to
  use `edit_file` (or `write_function`), listing the changes as `old_string` / `new_string` pairs. A model had rewritten a 760-line
  file three times for two small fixes. See [tools](docs/reference/tools.md#write_file).
- `write_file` refuses to replace a whole file the model has read only in part (with `offset` or `limit`), naming the lines it
  hasn't seen, and points to `edit_file`. A small model had read lines 1-50 of a 244-line file and replaced it with 11 lines.
  The refusal for a file that wasn't read, or changed since, now starts with "write_file was NOT run" and names `edit_file`
  before it shows the file.
- Compaction summaries use fixed headings, including *Pending asks*, *Exact identifiers* and *Unverified*. Your requests are numbered for
  the summariser, and the ones it cites are added word for word under *Your requests, as written:*, within a quarter of the summary's
  budget. A summary with a wrong citation is asked for once more, then kept with the bad citation removed. You are told when a summary
  may have lost detail: a wrong citation, no headings, or a cut-off summary.
- `/model` and the switch to `plan_model` now rebuild the system prompt, so it fits the model in use.
- Commands that carry code written into the command line now carry the note `runs code written into the command`, and an approval for
  them can't be remembered with "always": `python -c`, `python -`, `node -e/-p`, `deno eval`, `perl -e`, `ruby -e`, `php -r`,
  `powershell`/`pwsh` without `-File`, `cmd /c`, `bun -e` and awk programs, also behind a runner (`uv run`, `poetry run`,
  `pipenv run`, `conda run`, `npx`, `pnpm exec/dlx`, `bunx`). Allow rules in settings and `bypass` mode work as before.
- An approved plan is built in one request, not split into steps (setting `plan_steps`, default off; `true` brings back the step-by-step build with the harness's proofs, retries and table). The plan's points become the model's todo list, the request gets 80 steps, and the harness no longer splits, proves or retries for it.
- A plan step's retry doesn't ramble: a cut-off reply with no tool call gets one "call a tool now" note instead of being continued, and a second cut-off ends the request. The repeat note escalates on the third identical call (the next one ends the request), and errors that give no advice (missing file, unknown tool, bad arguments, command not found, syntax error in write_function) get a "Next: ..." line.
- A plan step gets two retries, not one; when a try fails the same way as the one before, the retry is fresh: the step's earlier tries are cut out of the chat, its files are put back, and the model is told what was tried and to use a different approach.
- A model is "stuck" when the same error comes back, not only when the same call does: the second same error in a request (a failed tool, a syntax error in a write, a failed command) adds a note telling it to change approach, the fourth ends the request as `stuck`; a plan step's proof that fails the same way twice is marked `stuck` in the audit log.
- When every step's proof passes, the plan ends without the model's last check for every model, even if part of the request is in no step; that part is named under the table instead.
- The split of a plan into steps runs on `model`, not on `plan_model` (a thinking model took about 8 minutes on that formatting job, an instruct one 1-2); a revision or keep-planning answer puts the plan model back.
- Plan mode refuses what changes the project and nothing else (ADR 0070). `ls`, `cat`, `head`, `tail`, `wc` and `grep` on files in the workspace run, in plan mode and without a question in the others (bash only);
  saving or deleting a note and stopping a background task ask instead of being refused.
- The web page has a new layout: the conversation with its message box in the middle and the terminal under it; Control Center, Plan, Run Graph (with Expand) and Event Log in a right column; an explorer with project-wide search; a context bar split into instructions, tools, you, agent and tool results; tool calls as cards; GPU memory, speed and git branch (new `GET /api/find` and `GET /api/machine`; `parts` on the `context` event and `status`, `tok_s` on `model_reply`).
- Folder trust is asked once. The first time you start in a folder you haven't answered about (terminal, or the web page's first load), the harness asks "Is <folder> your own project?" and remembers both answers in `trusted-folders.json` (a new `untrusted` list; older files still load). Yes means reading files there no longer taints the chat, so bypass, accept-edits and "always" work as set; the home folder or a drive root warns and defaults to no. `/trust` and `/untrust` still change it. `-p` never asks: its refusal now says to run `/trust` in the folder or use the new `--trust` (this run only, nothing saved).
- The system prompt is rewritten around one short coding loop (look → write the file → run it → read the error, fix and re-run, up to 3 tries → report), with `web_search` only for what isn't on this machine or in the project. At a 32K window it is 670 tokens instead of 1,440. The workspace listing shows folders with file counts (130 tokens instead of 795).
- A new Environment section tells the model the installed Python, Node, git and Ollama versions and the Ollama models, marking the one it runs on. It is probed in parallel and cached for 24 hours in `~/.harness/cache/environment.json`.
- Tool descriptions say when to use each tool, not how it works: 2,166 tokens for the 23 tools instead of 3,216.
- Nudges: one whose last command failed and that changed nothing is sent back to fix it and run it again; after 3 web searches in one request it is told to act on what it found or check this machine.

- `max_output_tokens` is 8,192 by default instead of 4,096 (a long `write_file` was cut in half), and never more than a quarter of the window, the room already kept for the reply: 2,048 at 8K.
- The "asking the agent to carry on" line says the real reason. Before, it always said the todo list had open items.
- `web_fetch` is always shown to the model, also in small windows where other tools wait for `tool_search`.
  Before, a small model saw only its name and had to find it with `tool_search` first.
- `web_fetch` leaves out menus, banners, footers and sidebars (`nav`, page-level `header`, `footer`, `aside`), so the character
  budget goes to the page's content. A page that has almost nothing outside them is returned whole.
- `grep`, `glob` and the file listing in the system prompt skip what your `.gitignore` files list (read without git).
- The system prompt asks for LaTeX only in mathematical formulas; the plain terminal now shows math as Unicode too.
- `grep`, `glob` and the file listing also honour `.git/info/exclude`; `tool_search` matches word forms better
  ("estimated" finds `estimate`).
- The workspace is the current folder by default (`--workspace` was `workspace`), for `harness` and `harness graph` alike. In your
  home folder or a drive root you get a warning and the code graph doesn't index.
- The web page uses a free port when 8765 is taken.
- `.harness/graph/` and `.harness/tool-results/` carry their own `.gitignore`, so they don't show up in `git status`.
- Model calls (turns, `/compact`, the progress journal, digests) take turns through one lock shared by the terminal and the
  web page.
- `harness setup` measures 8,192, 16,384, 32,768 ... with the prompt 40% full (the speed you get once a chat fills up), always
  including 8,192, stops early on a slow or failed load, then shows the results as a table and lets you pick a window; the
  largest one at or above `min_speed` is the default, and when none reaches it, it says so. `/window auto` chooses the same way
  without asking.

### Fixed
- A sub-agent's approval question is no longer hidden behind the terminal's "Thinking…" spinner. A question now stops the
  spinner before it is printed; before, a sub-agent's call restarted it and the harness waited for an answer you couldn't see.
- A context window saved for one provider no longer applies to another. With `"provider": "ollama", "context_window": 32768` in
  your settings (as `harness setup` writes), starting on Gemini or opening another project on the web page after switching to it gave
  32,768 instead of 1,000,000. The number is kept when the provider is the one it was written for, or when it came from
  `--context-window`. `/config` now shows a window reset by `/provider` as changed by the command, not by your settings. The web
  page's Connect with an empty model field for a provider that has no default model says so instead of failing half-way.
- Every program the harness starts (git, icacls, the engine's checks, a killed task's `taskkill` and others) now gets an empty
  standard input instead of the harness's own, so none can read what the user or a client types next.
- A reply that repeats itself no longer stays in the chat. The repeated part is replaced by `[repetitive output stopped by the harness]`,
  so later replies don't copy it. Before, the first 600 characters were kept.
- The Anthropic provider and replies that weren't streamed now check for loops too. Before, only streamed Ollama and OpenAI-compatible
  replies were checked, and a non-streamed loop that reached the output limit was "continued".
- A tool call whose arguments repeat themselves in a non-streamed OpenAI-compatible reply is dropped instead of run.
- Stage J: a file that can't be read or parsed is an error, never "empty", and is never written over: settings, `hardware.json`, `trusted-folders.json`, `plugins.json`, the progress journal and saved notes stop with `<path> is damaged (...): fix it or move it away; nothing was written to it` (one `error:` line, no traceback; a locked file says so after three retries). Rebuildable caches (environment, MCP tool cache, `engine.json`) are moved to `.damaged` and rebuilt with a note; a journal without the harness's headings is copied to `progress.md.bak` once. Files others may read are now written whole-or-not-at-all (`config.atomic_write`, retried on Windows sharing errors), and `engine.json` problems no longer read as "another window".
- The web page's Settings can switch the model again: the Model box no longer starts filled in, which made the browser list only the current model. Left empty, Connect keeps the current one.
- A syntax error now shows the line it is on, and for an f-string that reuses its own quote inside `{}` (allowed only from Python 3.12) it says so and shows the fix. Before, a small model resent the same broken code 7 times.
- `write_file` no longer replaces a working Python file with one that has a syntax error, and says which functions and classes a new version lacks. `edit_file`, given part of a class, keeps the methods that weren't sent.
- `edit_file` accepts a change whose old text isn't copied exactly when it is clear what is meant (the same lines with other indentation, or the whole new version of a Python function), and no longer
  applies one that would leave a working Python file with a syntax error. It and `write_file` say whether a Python file parses.
- A model that repeats itself is stopped after about a thousand tokens instead of running to the output limit, and the same call with the same result four times ends the request.
- Plan mode (ADR 0067): `web_search` and `web_fetch` ask, as in the default mode, instead of being refused; for something new the agent is told to plan it, not to search this
  project for it; a statement without numbered steps is no longer offered as a plan, and the model is asked once for a real one. Steps are recognised however they are numbered.
- A connection to a model that drops in the middle (`ReadError`, a server that closes) is retried like any temporary failure, for every provider. Before, it ended the request.
- The size of an 8-bit or 4-bit KV cache was counted 6 to 12% too small (the scales stored beside the numbers were left out), so `auto` could pick a window that didn't quite fit.
- The checks that a changed file was run, and that a failed command was dealt with, read a command's result inside its `<untrusted>` tags. Before, a run that worked was reported to the model as never made, and a failed one was never sent back.
- A model that types a tool call as text (`write_file("a.html", ...)` in a code block) and then says the file exists no longer gets away with it: it is told to make a real call, at most twice per request, also when the typed call is in the first part of a continued reply. If it still only typed it, a warning after the answer says no file was written.
- A tool call the model types as text now runs for real, through the same permission check as any call, when it can be read: like a shell command
  (`write_file trie.cpp "..."`) or Python in a code block, or JSON on its own line. Before, only a reply that was nothing but one JSON object was. Whatever
  the reply said after the call was a guess about its result (a search that "found nothing", a program that "ran"), so it is dropped from the conversation,
  where the model would copy it in its next reply.
- A reply that says a file was saved (`README.md` has been saved to ...) when nothing was written in the request is sent back to save it, and reported if it isn't.
- A model that shows the code of a file you asked for, instead of saving it, no longer costs you minutes and leaves no file: the harness asks you
  once and saves it (`dijkstra.cpp`, the name found in the code, your request or the answer; never over a file of yours it hasn't read), and the request
  ends there. Before, the model was told to save it, which `qwen3:4b-instruct` did 0 times in 4: it pasted the file again and said "saved".
- "Fix app.py" answered with pasted code no longer makes a second file (`app-2.py`) beside the broken one: the model is sent back to edit the file.
- A shell command that only appears in a reply is never run: it may be a quote from a web page. (A reply that is nothing but the call still is.)
- "Give me the code for ..." is no longer taken for a request to save a file, which pushed a small model into pretending it had. The file name
  suggested for C++, C, Java, Rust, Go, TypeScript, CSS and Markdown has the right extension instead of `.txt`.
- A summary of a long chat lists the files really written or edited, taken from tool results, so it can't repeat a false "files created".
- The project journal no longer invents work. Starting it in a chat where nothing has happened writes an empty outline without asking the model, an update with no new work asks nothing, and an empty outline doesn't mark the session as having read untrusted content.
- Web page: the permission card shows Yes, Always (when available) and No, plus a "No, do this instead" box whose text reaches the model; an open file closes with a × button or Esc.
- LaTeX math no longer shows as raw code: an unfinished `$$` / `\[` block (mid-stream, or an answer that was cut off) is rendered to the end of the
  text; the terminal waits for a multi-line `$$ ... $$` block to close before rendering it; and the web page now shows the Unicode math while the
  reply streams (rendered by the server at most 5 times a second) and keeps it when a turn is stopped or fails.
- A `plugin.json` or `~/.harness/plugins.json` that is valid JSON of the wrong shape (`[]`, a list for `options` or `choices`, an entry
  that isn't an object) crashed the harness at start and broke Settings; now the plugin is skipped with a warning, or your values for it
  read as unset.
- `/plugin install --force` deleted the installed plugin before copying the new one: a copy that failed, or a source that was the
  installed folder itself, lost the plugin and ended the session. The copy is now staged and swapped in once whole, and installing from
  `~/.harness/plugins` is refused.
- `/plugin install URL` could hang for two minutes on a private or mistyped address while git waited for a password; git now runs
  without prompts (`GIT_TERMINAL_PROMPT=0`, no stdin) and fails at once.
- `/plugin remove` ended the session on Windows when a plugin had a read-only file; read-only files are deleted, and a file that still
  can't be deleted is a message.
- The terminal no longer ends when one command raises an error: it shows the error and carries on, as the web server already did.
- Ctrl+C or Esc during a shell command now stops the command too; before, it kept running in the background with nobody watching it.
- A request stopped part-way (Ctrl+C or an error) after a tool had already changed files now keeps those calls in the conversation,
  marks any unfinished call "may or may not have run", and adds a note saying so. Before, the whole request was forgotten while the
  files stayed changed. A request that changed nothing is still undone.
- A garbled line in a model's stream (Ollama, OpenAI-compatible, Anthropic) or a reply body that isn't JSON is now a retryable error
  instead of a crash.
- A hook that prints bytes that aren't UTF-8 no longer crashes the tool call.
- `read_file` reads UTF-16 files (with a byte-order mark) as text instead of calling them binary, and hides a UTF-8 byte-order mark.
  `edit_file` keeps a UTF-8 BOM and says that UTF-16 files must be converted first.
- `read_file` on a file over 10 MB reads only the lines you ask for instead of loading the whole file. `run_shell` keeps a command's
  output in temporary files and reads back only the start and the end, so a command that prints gigabytes no longer fills memory.
- `web_fetch`'s user agent now names the real version.
- A sub-agent's reads are its own: the main agent can no longer edit a file only a sub-agent read without reading it first, and
  isn't told about changes to files it never saw.
- Compaction asks for a summary no longer than the model can write in one reply (80% of the output limit). A summary cut off at that
  limit is marked as cut instead of being accepted silently. Before, a large window asked for a summary of tens of thousands of tokens.
- Token estimates are cached, so a long conversation is no longer re-counted character by character on every step (about 105 ms
  down to under 1 ms for a repeat check of 1.5M characters).
- The rich terminal re-renders a streaming answer at most every 100 ms instead of on every token, which made long answers slower
  and slower.
- Two terminals refreshing the code graph at once: the second skips its refresh instead of failing with "database is locked".
- A streamed answer taller than the terminal no longer repeats in the scrollback: while it streams, only the last screenful is
  shown, and the whole answer is printed once when it ends.
- The web page briefly counted a new run as not busy (between creating its thread and starting it), so a message queued in that moment
  could be handled out of order.

### Security
- Esc, Ctrl+C or the page's Stop while a plan is split or proved now ends the plan and its "accept file edits" (it stayed on, and Ctrl+C ended the terminal session). An unexpected error does too.
- Opening a project can no longer run its programs before you trust it (ADR 0072). `git status`, which runs what `.git/config` names, and `--worktree` wait for trust; `git`, `bash`, `ollama` and the others are
  found by full path, never in the folder you started in; MCP servers start outside an untrusted project.
- A path such as `//server/share/x` is refused before it is looked up: looking contacted that computer, without a question.
- `for` loops, `printf %n`, `{NAME}>file` and any redirection of `echo`, `printf`, `cd` and the like no longer count as "reads only". `echo x < /dev/tcp/HOST/PORT` opened a connection without asking.
- `/reset` no longer forgets that untrusted text is still in the prompt. "Accept file edits" for a plan ends with the plan. `@file` in a plan's step or an untrusted project's command attaches nothing; attached files
  have their secrets hidden; a project's command can't replace yours. A link at `.harness` that leads out of the workspace isn't used: start-up deleted old files behind it.
- A project's `.env` can set only the providers' API keys (ADR 0069). Before, it could set any variable, so a cloned project could switch approvals off (`HARNESS_PERMISSION_MODE=bypass`) or run a script
  before every command (`BASH_ENV`), and with file edits accepted the agent could write that file itself. Ignored names are listed at start; put them in `~/.harness/.env`. Writing a `.env` now always asks.
- Shell commands that hide another command no longer count as "reads only" or match an allow pattern: arithmetic and `${...}` expansions, `$` before a line break, carriage returns, `printf -v`, a variable set
  earlier in the line, and in PowerShell mixed quotes, comments and curly quotes. PowerShell's `*>` counts as writing a file. Such a command now asks.
- `./echo hi` no longer counts as `echo`: a program given by its path is a file in the project, and it ran without a question, in plan mode too. `echo ../*`, which lists names outside the workspace, asks.

## [0.9.0] - 2026-10-13

The release of what trying v0.8.0 turned up, and plugins. The agent takes any task in any language: asked for C++ it had answered that the
request was "unrelated to the current project", and refused 9 of 18 requests like that; now none. Plan mode ends with your choice in every run (0 of 5 before),
whether the model calls `exit_plan_mode` or writes the plan as its answer, and accepting carries the plan out. The context window is sized
for your GPU and changes while you work (`/window`, or Settings). The run graph no longer moves or piles up labels. And plugins add
commands, skills, agents and styles in one step, with options you set. 1,658 tests.
Start with [getting started](docs/getting-started.md) or [plugins](docs/user-guide/plugins.md).

### Added
- The context window is sized for your GPU (ADR 0058). `context_window` is `"auto"` unless you set a number: for a local Ollama model the
  harness reads the GPU's free memory (`nvidia-smi`, or Apple silicon's shared memory) and the model's shape (Ollama's `/api/show`), and
  picks the largest multiple of 8,192 that keeps the whole model on the GPU (at least 8,192, at most the model's limit or 131,072; an
  8-bit KV cache counts when flash attention is on). For `qwen3:4b-instruct`: 8,192 on a 4 GB GPU, 32,768 on 8 GB, 65,536 on 12 GB. It
  says what it chose and why at start, in `/context`, `/window` and Settings. A number is always used as it is.
- `/window [TOKENS|16k|auto]` changes the window while you work (the model server, the budget, the prompt and tool search follow; a
  smaller window than the conversation clears old results to fit), and Settings in the web UI has a **Context window** section.
  `--context-window` and `HARNESS_CONTEXT_WINDOW` take `auto` too.
- Plugins (ADR 0060): a folder of commands, skills, sub-agents and output styles with a `plugin.json` that declares **options**
  (string, number, boolean, choice). `/plugin install PATH|GIT_URL` (a shallow clone, without its history), `enable`, `disable`, `remove`,
  `config NAME KEY VALUE`; `{{option}}` in a plugin's text is filled with your value. Text only: a plugin can't run a program, add a hook
  or an MCP server, or change a permission; yours win every name clash; links, plugins over 2 MB and secret-looking values are refused.
  The web UI's Settings show each plugin with a switch and a form for its options. Two examples in `examples/plugins/`: `code-review`
  (`/review`, with language and strictness) and `cpp-helper` (a C++ skill and `/cpp-test`, with your compiler and standard). User guide:
  [plugins](docs/user-guide/plugins.md); reference: [writing a plugin](docs/reference/writing-a-plugin.md).

### Changed
- The run graph is laid out once per node and never moves (ADR 0059). Requests sit on a timeline, their tool calls on rings of numbered
  slots around them, a sub-agent's calls around the sub-agent; a label that would cover a label or a node isn't drawn (the tooltip keeps it).
  **Follow** (the default) keeps the newest request in view at a readable size, **Fit** shows the whole run, the wheel zooms and dragging
  pans. Measured in the browser on 10 requests (104 nodes): v0.8.0's force layout moved all 104 nodes even when idle and settled with
  2.4-px labels; now 0 move, 0 labels overlap, and labels are 8.5 px.
- The agent takes any task in any language (ADR 0057). Asked for a C++ trie, it had answered that the request was unrelated to the
  project, because the project's progress journal (a goal about a Python shop) was in its prompt. The role now opens with "a coding agent
  for any task in any programming language" and says the workspace is where it works, not a limit. The prompt ends with a hand-over line
  ("The user's next message is your task ..."), and the journal and memory headers say the request comes first. Measured with
  `scripts/generic_lab.py` (six requests unrelated to the project, C++, Rust, bash, JavaScript and an essay, 3 runs each, with that
  journal present): refused 9 of 18 before, 0 after; done 7 before, 17 after. The first wording tried (one more line in the role)
  changed nothing.
- Plan mode ends with your choice, also when the model writes its plan as its answer (ADR 0056). Small models rarely call
  `exit_plan_mode`, so the harness offers a plan-shaped answer itself, with the same choices: **Accept and implement** (asking before each
  change, or accepting file edits), **Edit the plan myself** (in the web UI, a box with the plan in it), **Revise** (say what to change) and
  **Keep planning**. Accepting carries the plan out at once: the harness sends the request for you.
  Measured with `scripts/plan_lab.py` (the six-part request, 5 runs): the choices came at the end of 5 runs of 5 (before 0), nothing
  changed before the approval, and 3.8 of the six parts were done on average (before 0).

## [0.8.0] - 2026-10-08

The web release. `harness --web` opens the same agent in your browser: the conversation streamed as Markdown, a graph of the agent's
run, the workspace's files, terminal output, the todo list, approvals with diffs, the agent's questions, saved chats, other projects and
models, and the progress journal, in a dashboard of charcoal, cyan and magenta. It is Python's own HTTP server with Server-Sent Events and a
page of plain HTML, CSS and JavaScript (about 70 KB, nothing loaded from elsewhere), so it needs nothing to install. It was attacked before
release: 18 attacks from a hostile page, a hostile model and other programs on the computer, 11 blocked as first built, 18 now. Building
it found three bugs: redaction took quadratic time on long words, Windows let a second server take the same port, and a refused
request could reset the connection before its answer arrived. 1,615 tests.
Start with [the web UI](docs/user-guide/web-ui.md).

### Added
- The web UI, first part (ADR 0051): `harness --web [PORT]` serves the same session to your browser. Requests and slash commands go in over `POST`, every event
  comes back numbered over Server-Sent Events (a page that reconnects gets what it missed, a page that opens late loads the conversation first), Stop rolls the
  request back as Esc does. Python's own `http.server`, on 127.0.0.1 only, with a key swapped for a cookie on the first visit, a `Host` check against DNS
  rebinding, and on Windows an exclusive port (Python's default lets a second server bind the same one). Calls that would ask are refused in the page for now.
  `--no-browser`. Measured: an event reaches the page 0.34 ms after it is published. User guide: [the web UI](docs/user-guide/web-ui.md); reference:
  [web API](docs/reference/web-api.md).
- Chats, projects, the journal and models in the web UI (ADR 0054): a **Chats and projects** drawer (new chat, rename, resume a saved chat, open a
  project used before), a **Settings** drawer (**connect your LLM**: provider, model from Ollama's list, address, and whether the provider's key
  variable is set, never the key; output style; the settings in effect), and a **Journal** tab (read it, start, update, stop). Chat actions are the
  terminal's slash commands; another project or model builds a new session (the chat carries on) and closes the old one only once the new one works.
  The top bar names the chat. `GET /api/chats`, `/api/journal`, `/api/settings`; `POST /api/project`, `/api/connect`; event `conversation`.
- Approvals and questions in the web UI (ADR 0053): a call that asks shows in the conversation as a card with the diff (or the command), why it asks,
  the risks and whether it may destroy data, answered **Yes**, **No** or **Always allow ...** (when offered). The agent's questions (`ask_user`), plan
  review and the progress journal's offer work in the page too. One question at a time, shown in every open tab; the first answer counts; Stop answers
  no. The tab's title says when the agent is waiting for you. `POST /api/answer`; events `question`, `answered`, `plan`.
- The web UI's dashboard (ADR 0052): the conversation with Markdown answers (tables, code with highlighting, math as Unicode), each tool call with its result,
  a **run graph** of the agent's work (requests, tool calls, sub-agents, answers; failed calls red, calls that didn't run dashed), a file explorer that marks
  what the agent changed and a viewer (secrets hidden), terminal output, a log, the control center (model, mode, context, cost, current task) and the task
  queue (todo list, background commands). Plain HTML, CSS and JavaScript, about 52 KB, no outside requests; model text becomes HTML only through a renderer
  that escapes first, never loads pictures and links only to http(s). Works on a phone. New endpoints `/api/files` and `/api/file`.
- `--context-window TOKENS`: change the model's window for one run (also the `context_window` setting and `HARNESS_CONTEXT_WINDOW`); values under 4,096 are refused.
  The context guide has a new section, [a bigger window](docs/user-guide/context.md#a-bigger-window): how to change it, what it costs in memory and speed on a
  4 GB GPU (measured), and the two Ollama options (flash attention, an 8-bit KV cache) that make a 16K window faster than the default 8K one.

### Security
- The web UI was attacked before release (`scripts/web_attack_lab.py`, 18 attacks: ADR 0055). Before: 11 blocked. Now 18: a POST must come from
  the page when the browser says where it comes from (`Origin`), must be JSON (an HTML form can't send it), and is refused over 1 MB before it is
  read; every answer carries a Content-Security-Policy that runs only the page's own scripts, `X-Frame-Options: DENY`, `nosniff` and
  `no-referrer`; `--web` opens the browser through a private redirect file, so the key isn't on a command line other users can read.

### Fixed
- The web server read a request's body only after deciding to accept it: a refused request's unread body made Windows reset the connection,
  so the client often got no answer instead of 401 or 403.
- Hiding secrets took time quadratic in the length of a word: a tool result of 8,000 characters of base64 took about 1 s to check, 200 KB took minutes.
  The two patterns that caused it start only where a word starts and are bounded; the same result now takes about 1 ms.

### Changed
- The `web` extra is empty: the web UI needs no library (`pip install ".[web]"` still works).

## [0.7.0] - 2026-10-08

The workflows release. The agent can now take on a job in parts and share it: a todo list the harness can see (written for you from a numbered request),
plan mode that ends only with your yes, questions to you, sub-agents with conversations of their own, commands in the background, skills loaded when a
task needs them, tool search for rarely used tools, tools from MCP servers, and a git worktree of its own for each session. Every feature was measured on
a 4B local model, and the measurements changed the design more than once: a tool that tool search loads is sent on the very next call, a server's tools
are held back only when they alone are many, and the harness writes the todo list itself because a small model rarely does. 1,569 tests.
Start with [MCP servers](docs/user-guide/mcp.md) and [worktrees](docs/user-guide/worktrees.md).

### Added
- A todo list the agent keeps (ADR 0042): the `todo_write` tool replaces the whole checklist, a short rule in the system prompt says when to use it, and when the agent tries to finish with items still open the harness
  adds a note and sends it back to work (at most twice per request, never after you refused a call). The list is rebuilt from the conversation after a resume or a rewind, repeated word for word in a summary, and quoted fenced when it was written
  after untrusted reading. A request with three or more numbered lines becomes the list by itself (a small model rarely writes one). `/todo [clear]`; setting `todo`; events `todos` and `nudge`. User guide: [the todo list](docs/user-guide/todo.md).
- Plan mode ends with your yes (ADR 0043): `/plan [task]` (or `--mode plan`) lets the agent read but not change anything; it proposes a plan with `exit_plan_mode`, shown to you, and you answer yes (ask before each change), yes (accept file edits), no, or no with words.
  Only your answer changes the mode. The tool exists only in plan mode (`Tool.enabled`); an approved plan is saved in your user folder and its numbered steps start the todo list. `/plan show`, `/plan off`. User guide: [plan mode](docs/user-guide/plan-mode.md).
- The agent can ask you a question (ADR 0044): `ask_user` with up to four choices or a free answer, shown as "The agent asks: ...", at most three per request, with a warning first when the chat has read content you may not trust, and a secret-looking answer hidden
  before the model sees it. Offered only where the interface can ask. User guide: [questions from the agent](docs/user-guide/ask-user.md).
- Sub-agents (ADR 0045): the `delegate` tool starts a fresh agent with its own conversation and context window and returns only its report. It shares the parent's permissions, taint record, approver, hooks, limits, costs and undo history (so it can do nothing the parent couldn't),
  never gets `delegate`, `ask_user` or the tools that write state for later, and its report comes back fenced when it read anything untrusted. Built-in `explore` (read-only) and `worker`; your own as Markdown files in `~/.harness/agents/` (a project's only in a trusted folder).
  `/agents`; setting `subagents`; event `subagent`. User guide: [sub-agents](docs/user-guide/sub-agents.md).
- Commands in the background (ADR 0046): `run_shell(command, background=true)` starts a command and returns an id at once; `task_output` (with `wait`) and `task_stop`; the agent is told between steps when a task ends (the note says that it ended, never what it printed), you are told when it
  ends. Output goes to a capped file in your folder, at most four run at once, each has a time limit, and none outlives the session. It is a parameter of `run_shell` so every rule and hook that judges a command judges it. `/tasks`; the status line counts running tasks; setting `background_tasks`; events
  `task` and `notice`. User guide: [commands in the background](docs/user-guide/background-tasks.md).
- Skills (ADR 0047): `~/.harness/skills/NAME/SKILL.md` (and a project's, in a trusted folder): the prompt carries one line per skill, `use_skill(name, file)` loads the text or a bundled file (which can't leave the skill's folder), and every skill is also a slash command. A skill is text, never a permission.
  `/skills`; setting `skills`. User guide: [skills](docs/user-guide/skills.md).
- Tool search (ADR 0048): tools marked deferrable (the notes and journal tools, `web_fetch`, the task tools) are described to the model only after it finds them with `tool_search(query)` when their definitions take more than 15% of the window (always in an 8K window; setting `tool_search`: `auto`, `on`,
  `off`). The search is the words of the query against the words of each tool's name and description. The prompt names the held-back tools and stays stable when one is loaded. User guide: [tool search](docs/user-guide/tool-search.md).
- MCP servers (ADR 0049): programs listed in `mcp_servers` in your **user** settings are started with the session and their tools join the built-in ones as `mcp__<server>__<tool>`, over stdio JSON-RPC
  (`harness/mcp.py`, stdlib only; protocol 2025-06-18, also 2025-03-26 and 2024-11-05). Every MCP tool asks (a server's `readOnlyHint` is ignored), is deferrable, and returns untrusted content: fenced, and tainting the chat, unless the server is marked
  `"trusted": true`. A server gets no secret-looking environment variables except those its `env` names. Servers start in parallel; one that fails is reported and left out; calls time out after 120 s and are cancelled; images are named, not shown;
  stderr goes to `~/.harness/logs/mcp-<name>.log`. In tool search's `auto` mode a server's tools are held back only when they alone take more than 15% of the window. Project settings and `settings.local.json` can't add servers. Permission rules and hooks can name a whole server (`mcp__github`). `/mcp [NAME]`. User guide: [MCP servers](docs/user-guide/mcp.md).
- Worktrees (ADR 0050): `harness --worktree NAME` starts the session in a git worktree of its own (`.harness/worktrees/NAME`, branch `harness/NAME`, made from the commit checked out now, or resumed), so two sessions, or you and the agent,
  can change one project at once without touching each other's files. When the session ends it is removed if nothing in it would be lost (no uncommitted change or new file, no commit only on its branch); otherwise it is kept and the
  harness says how to carry on, merge or remove it. A trusted folder's worktree is trusted; the `.env` of your own folder is still read. User guide: [worktrees](docs/user-guide/worktrees.md).
- `Tool.enabled`: a tool can be hidden from the model, and refused, while some condition is false. `list` (a list of anything) is accepted as a tool argument type. A local command can return `Send(text)` to also send a request to the agent.

### Security
- A `settings.local.json` that git tracks came with the repository, not from you: in a folder you haven't trusted it now counts as project settings, so it can't set
  `permission_mode`, `status_line`, allow rules and the other settings a project can't, and its hooks wait for `/trust`. One git doesn't track (yours) needs no trust.
  See [configuration](docs/user-guide/configuration.md).

## [0.6.0] - 2026-10-07

The context release. The agent now knows how big its conversation is and keeps it inside the model's window (clearing old results, then summarising),
saves every chat so it can be resumed or forked, reads project notes (`HARNESS.md`) and keeps notes of its own, starts a new chat from a project journal
of where the last one stopped, and can put back what it changed (`/undo`, `/rewind`). Each of those that persists something the agent wrote records
whether untrusted content had been read, and treats it as untrusted if so. 1,231 tests.
Start with [the context window](docs/user-guide/context.md) and [undo and rewind](docs/user-guide/undo.md).

### Added
- The context window (ADR 0033): the harness estimates the conversation's size before every model call
  (character kinds fitted to a real tokenizer, calibrated against the server's reports) and **stops instead of
  sending what won't fit**, because model servers cut an over-long prompt silently and report a misleading count.
  `/context` shows where the tokens go (system prompt, tool definitions, messages, results by tool); the status line
  and the line after each answer show the estimate, marked `~`. Windows for cloud models are known by name.
  `context` event; `context_full` stop reason. User guide: [the context window](docs/user-guide/context.md).
- The system prompt is built from named sections, most stable first, within a quarter of the window (ADR 0034):
  role, the untrusted-content rule, the output style, an **environment** section (date, system, the shell commands
  run in, the git branch and number of changed files) and the workspace listing. An oversized listing is shrunk,
  then optional sections are dropped, and what happened is recorded. `/prompt` shows each section's cost and
  `/prompt full` the text. `scripts/prefix_cache.py` measures the server's prompt cache. User guide:
  [the system prompt](docs/user-guide/context.md#the-system-prompt).
- Clearing old tool results (ADR 0035): when the conversation passes 70% of what the window allows, the oldest results of
  tools that can be asked again (`read_file`, `grep`, `glob`, `list_dir`, `run_shell`, `web_fetch`) are replaced by short
  notes, oldest first down to half the limit, keeping the newest two whole, instead of stopping with `context_full`. A note
  names the call and its size and repeats none of the result's text. Only results the agent has used (it wrote something, or made a
  call that changes things, since reading them) are cleared first; the rest are left for the summary, and cleared only as a last resort. Settings `microcompact` (default on) and
  `microcompact_keep`; tools declare `clearable`; `microcompact` event; `/context` and the audit log report it. User guide:
  [clearing old results](docs/user-guide/context.md#when-the-window-fills-clearing-old-results).
- Summarising the conversation (ADR 0036): when the conversation no longer fits the window (and clearing results the agent has used isn't enough), the harness asks the
  model, once and without tools, to summarise the older messages (Request / Done / Open), keeps the newest 30% of the budget and
  always the last exchange as they were, keeps your current request word for word, and carries on. The summary is marked
  untrusted when the chat read untrusted content, a failed or empty summary changes nothing, and automatic summaries stop after
  three failures in a row. `/compact [what to keep in mind]` does it on demand; setting `auto_compact` (default on);
  `compacting`, `compact` and `compact_failed` events; `/context`, `/export` and the audit log know about it. User guide:
  [summarising](docs/user-guide/context.md#summarising-the-conversation-compact).
- Chats (ADR 0037): every conversation is saved as it happens, in your user folder, one file per chat, grouped by project. `-c` carries on with the latest chat,
  `-r` with one you choose; `/chats`, `/resume`, `/rename`, `/fork` do the same from inside; `/reset` starts a new chat and leaves the old one saved. A resumed chat is rebuilt
  exactly as it stood (clearing, summaries and rolled-back turns included), keeps its "read untrusted content" state, and drops a step that never finished. Secrets are hidden before
  writing, files are private where the OS allows, chats unused for 30 days are deleted (`chat_retention_days`), and `--no-save` or `save_chats: false` turn it off. `message`
  and `rolled_back` events. User guide: [chats and projects](docs/user-guide/chats.md).
- Project memory (ADR 0038): `HARNESS.md` files (or `AGENTS.md`) in your user folder, the project and its subfolders, and `HARNESS.local.md`, are read into
  the system prompt, general first and specific last; a folder's own notes are shown the first time the agent works in it. The notes of a folder you haven't
  trusted are fenced as untrusted content and taint the chat from the start (so a command they lead to asks you, even in `bypass`); `/trust` makes them yours.
  Memory files are protected paths. `/memory`, `/memory reload`, `/remember [--local|--user] TEXT`, `/init`; setting `memory`. A start-up banner says when notes are untrusted.
  User guide: [project memory](docs/user-guide/memory.md).
- Notes the agent saves for itself (ADR 0039): tools `remember`, `recall` and `forget`; the notes' one-line descriptions go in the next chats' prompts (within 800 tokens), kept in your folder per
  project, never in the repository. Setting `auto_memory`: `ask` (default), `on` (no questions while the chat has read no untrusted content) or `off`. Each note records whether untrusted content
  had been read when it was written; such a note is loaded fenced and taints later chats until `/memory trust NAME` or `/memory forget NAME`. User guide: [saved notes](docs/user-guide/auto-memory.md).
- The project journal (ADR 0040): `.harness/progress.md`, six fixed sections (Goal, Done so far, Issues & approaches, Current state, Next steps, Key files), so a new chat starts from where the last stopped.
  Opt-in: the first turn that changes something asks once (yes / not now / never). Then it is updated after changing turns, before the conversation is summarised and when the chat ends, by a model call whose
  answer is checked before it is saved; several chats (terminal or web) share it safely. A journal written after untrusted reading is marked, read fenced and tainting. `update_progress` tool, `/progress`
  command, setting `journal`, flag `--fresh`, start-up line. User guide: [the progress journal](docs/user-guide/journal.md).
- Undo and rewind (ADR 0041): the edit tools keep a copy of each file, byte for byte, just before they write it, grouped by the request that made the change, in your user folder. `/undo` puts back what the last request
  changed (and removes files and folders it created); `/rewind` lists the requests and `/rewind N [code|chat|both]` goes back to before one, cutting the conversation at the same point (recorded in the saved chat). A file you changed since is
  skipped and reported, never overwritten, unless you say `force` (which keeps your version). The model is told with its next request what was put back. Commands run with `run_shell` can't be undone, and are listed as such.
  Setting `file_history` (default on, not from project settings); `scripts/history_lab.py`. User guide: [undo and rewind](docs/user-guide/undo.md).

### Changed
- The status line's context figure is the harness's own estimate of the conversation as it stands, not the last
  request's reported size.

### Fixed
- Reading a file again after its earlier result was cleared or summarised away answered "unchanged since you read these lines", which was
  no longer true; it now returns the text.

## [0.5.0] - 2026-10-06

The security release. The agent still reads, searches, edits and runs commands, but what it may do is now decided by
code that doesn't depend on the model: the workspace boundary, permission modes and rules, command analysis,
untrusted-content handling, an address guard for web pages, hooks, redaction, an audit log, limits, and (where the
OS offers one) a sandbox. 66 attacks are tested; one known to get through on Windows, and none where a sandbox exists.
Start with [the security model](docs/security.md).

### Added
- Path jail (ADR 0025): file tools only reach the workspace. Paths are resolved first (`..`,
  absolute paths, drive letters, UNC and `\\?\` forms, symlinks and Windows junctions) and refused
  outside it; names Windows reinterprets (`a:stream`, trailing dots and spaces, device names
  like `NUL`) are refused everywhere. Links leading out are listed but never entered by
  `list_dir`, `glob`, `grep` or the workspace overview; `@mentions` outside aren't attached.
- `additional_directories` setting for folders outside the workspace the tools may use; not
  accepted from project settings.
- User guide: [the workspace and its boundary](docs/user-guide/workspace.md).
- Permission modes and rules (ADR 0026): `--mode default|accept-edits|plan|bypass`, the
  `permission_mode` setting and `/mode` to switch while working. `allow`, `ask` and `deny` rules
  per tool and per command or path (`run_shell(git status*)`, `edit_file(src/**)`) in every
  settings layer, combined strictest first: deny rules apply in every mode, and ask rules beat
  allow rules and bypass. `/permissions` lists the rules with their sources and adds or removes
  session rules. Rules naming unknown tools warn at start.
- Protected paths: writes to `.git/`, `.harness/`, `.vscode/`, `.idea/`, `.husky/`,
  `.github/workflows/`, `.pre-commit-config.yaml`, `.envrc` and `.gitattributes` always ask,
  bypass mode included.
- Shell commands are read before rules are applied (ADR 0027): split into the commands they run,
  including `$(...)`, backticks, `bash -c '...'` and `eval`, with `env`, `sudo`, `timeout` and
  `NAME=value` prefixes seen through. Deny and ask rules match any command in the line; allow
  rules must cover every one, so `run_shell(python -m pytest*)` no longer allows
  `python -m pytest; rm -rf src`. Commands run with a changed environment or a wrapper, redirections
  outside the workspace, and commands that can't be fully read (here-documents, `eval $x`, most
  PowerShell syntax) are not covered by pattern rules.
- `cd` into the workspace, `pwd`, `echo`, `printf`, `true`, `false` and `sleep` need no rule or question.
- Approval questions list the risks found in a command (deletes files, rewrites remote history, uses
  the network, installs packages, runs as administrator ...).
- Commands that write to a protected path (`>`, `cp`, `sed -i`, `tee` ...) or name one, and
  `git config` / `git -c`, ask in every mode.
- Secret environment variables (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `AUTH`, `COOKIE`, values
  shaped like API keys) are removed from the environment of `run_shell` commands. `shell_env_keep`
  setting to allow specific names; not accepted from project settings.
- Untrusted content (ADR 0028): file text, command output and (later) web pages reach the model inside
  `<untrusted source="...">` tags, with a standing instruction that they are data; a file can't close
  its own fence. The chat remembers the sources it has read, and after that `bypass`, `accept-edits`
  and rules for a whole tool ask instead of running; pattern rules and exact "always" answers still
  run. File text and command output count only in folders the user hasn't trusted.
- `/trust`, `/untrust` (stored in the user's settings folder, never in a project), `/taint [clear]`;
  `/reset` clears the taint. A startup notice when a broad approval is combined with an untrusted folder.
- `fence_untrusted` setting (default on; not accepted from project settings).
- `scripts/injection_lab.py` reports what a hostile instruction would have done under each mode,
  with `--fence` and `--trust`.
- `web_fetch` tool (ADR 0029): fetches one page as text. Public servers only: the address a name
  resolves to is checked (loopback, private, link-local and metadata addresses, tunnels, IPv4-mapped IPv6,
  disguised spellings such as `2130706433`), only ports 80 and 443, and the connection goes to the address
  that was checked, so DNS rebinding can't redirect it. Redirects are followed only within the same site and
  every hop is checked. 15 s, about 2 MB after decompression, text types only, proxy variables ignored.
  The first fetch from a site asks and "always" allows the site; an address with a query string asks after
  untrusted content has been read. `web_fetch` and `web_allow_local` settings; user guide *Reading web pages*.
- Hooks (ADR 0030): your own commands at `user_prompt_submit`, `pre_tool_use` and `post_tool_use`, with a JSON
  description of the call on standard input and an answer in the exit code (2 denies) or JSON. A `match` in rule
  syntax picks the calls (for commands, any command in the line). Hooks can deny or force a question; their
  `allow` only settles a routine question, never a deny rule, protected path, ask rule, plan mode or the pause
  after untrusted content; a hook that fails, times out or answers badly never allows (it asks). Project hooks run
  only in a trusted folder; `/hooks` lists them. `hooks` setting; `hook` event; `blocked` stop reason.
- Secret redaction (ADR 0031): tool results are scrubbed before the model, the screen or the log sees them
  (provider API keys, GitHub, AWS, Slack, Stripe tokens, JWTs, bearer tokens, passwords in URLs, private key
  blocks, and `NAME=value` where the name says secret); exported chats too. `redact_secrets` setting.
- Audit log: a hash-chained JSON-lines file in `~/.harness/audit/` with every decision, answer, result size,
  hook, hidden secret, model call and limit; values redacted and cut; `/audit [N|verify]`; `audit_log` setting.
- Session limits: 500 tool calls and $5 per chat by default, optional tokens and minutes; the agent stops and
  says which; `/limits`; `limits` setting; `limit` event and stop reason. A project can't change `audit_log`,
  `redact_secrets` or `limits`.
- `tool_approved`, `redacted` and `limit` events.
- OS sandbox for commands (ADR 0032): bubblewrap on Linux and `sandbox-exec` on macOS confine `run_shell` to writing
  inside the workspace, with `.git`, `.harness`, `.github/workflows` and the other protected folders read-only, and
  optionally no network. `sandbox` (`off`, `auto`, `on`; `on` refuses commands where none exists) and
  `sandbox_network` settings, never from a project. None on Windows; the wrappers are unit-tested, and run for real
  only where the tool exists.
- `scripts/attack_report.py`: the attack lab's results by threat.
- `permission` and `tool_refused` events; `model_call` is now documented.
- User guide: [permissions](docs/user-guide/permissions.md).

### Fixed
- Math written with spaces inside the dollars (`$ a \neq 0 $`, which `qwen3:4b-instruct` did in
  every answer of a live check) now renders in the terminal and in `/export` as real math instead of
  showing the dollar signs and LaTeX source. `\boxed{...}` is understood by the terminal renderer.

### Changed
- `--yes` is now `--mode bypass`: deny rules and protected paths still apply.
- Answering `a` (always) to a command now allows that exact command for the session, not every
  command; for file tools it still allows the tool. Questions say why they're asked when it's not
  routine, and don't offer `a` for protected paths.
- Project settings can't set `permission_mode` or add `allow` rules (ignored with a warning).
- Tool calls in a batch are all checked and decided before any of them runs.
- Names like `MONKEY` are no longer treated as secrets (a glued ending counts only after a prefix such as `API` or `GITHUB`).
- The test suite no longer touches the real `~/.harness`.
- The system instruction about `<untrusted>` tags and the `web_fetch` description were reworded after a measurement:
  the first versions made `qwen3:4b-instruct` decline to call the tool in some runs.
- `/tools` labels tools that aren't read-only "can change things" (they no longer all ask: see permissions).

## [0.4.0] - 2026-10-06

### Added
- Rich terminal interface (ADR 0019): answers rendered as Markdown while they stream, a spinner
  while the model thinks, one-line tool calls with a short result preview (test summaries for
  `run_shell`), highlighted diffs and commands in approval prompts. Plain mode with `--plain`,
  `NO_COLOR`, or automatically when output isn't a terminal.
- `model_call` event, emitted before each model call.
- Line editing (ADR 0020): persistent history, history search, suggestions, multi-line input
  (Esc then Enter), Tab completion of `/commands` and `@files` (needs a terminal and the `tui` extra).
- `@file` and `@folder` mentions attach content to a message and count as read.
- Esc stops a running task; keys typed while the agent works are kept for the next prompt.
- Slash commands (ADR 0021): `/help`, `/reset` (`/clear`), `/cost`, `/config`, `/model [name]`
  (switch model, keep the conversation), `/tools`, `/fix-tests`, `/explain`, `/bye`; your own
  commands as Markdown files in `~/.harness/commands/` or `<workspace>/.harness/commands/`, with
  `$ARGUMENTS` and `$1`...; project commands can't replace built-ins; `//` escapes a leading slash.
- `Session`: the running app (provider, agent, costs, UI) shared by interfaces and commands.
- Output styles (ADR 0022): `default`, `concise`, `explanatory`, `learning`, `latex`, and your own
  as Markdown files; `/style`; the `output_style` setting. Projects can't replace built-in styles.
- Status line under the prompt: model, context used (with Ollama, out of the window), session cost,
  style; the per-turn line shows the context percentage. `status_line` setting for your own
  command (JSON on stdin; never accepted from project settings).
- Math in answers (ADR 0023): LaTeX math (`$...$`, `$$...$$`, `\(...\)`, `\[...\]`) shown with Unicode
  symbols in the rich terminal, also while streaming; prices and code are left alone.
- `/export [md|tex|pdf] [file] [--last]`: the chat or the last answer as Markdown, LaTeX (pandoc) or
  PDF (pandoc + Tectonic), tools found on PATH or in `~/.harness/tools/`.
- Security documentation (ADR 0024): a threat model in `docs/security.md` (trust boundaries,
  assets, actors, threats T1-T15 and their defenses, residual risks).
- Attack lab: `tests/security/` tests each attack from the threat model as the safe outcome;
  attacks not defended yet are strict expected failures naming the release that fixes them.
  `scripts/injection_lab.py` measures how often a model follows instructions planted in files.
- `scripts/render_demo.py` renders `docs/images/demo.svg` from the recorded bug-fix run.

### Changed
- When `edit_file` or `write_file` refuses because the file wasn't read (or changed since), the
  refusal now includes the file's current content, counts as reading it, and tells the model to
  call the tool again. Small models used to read the file and then never retry the edit.
- `/fix-tests` first finds out how the project runs its tests (README, config files, the folder
  with `conftest.py` or `pyproject.toml`) and treats the code under test, not the tests, as broken.

### Fixed
- Replies are limited to `max_output_tokens` (default 4096). Ollama had no limit: a model
  stuck repeating itself kept generating for 36 minutes, blocking every other request.
- The replay tests, `render_demo.py` and `record_cassette.py` copy the workspace as committed:
  files you added to `workspace/` while trying the agent no longer break them.

## [0.3.0] - 2026-10-06

### Added
- Streaming: answers appear as they are generated (ADR 0013). Providers may implement
  `stream()`; the agent emits `text_delta` and `thinking_delta` events; `--no-stream` turns it
  off. Ctrl+C closes the connection so the model stops generating.
- `--think` for thinking models: reasoning arrives separately and is shown dimmed.
- OpenAI-compatible provider (ADR 0014): OpenAI, Groq, OpenRouter, Gemini, LM Studio, Ollama's
  `/v1`, or any compatible server with `--base-url`; streaming with tool-call fragments joined
  by index. `--provider`, `--base-url`; API keys only from environment variables.
- Anthropic provider (ADR 0015): Messages API with content blocks, grouped tool results,
  streaming of text, thinking and partial tool input, and automatic prompt-cache markers on the
  system prompt, tools and newest message. `--provider anthropic` with `ANTHROPIC_API_KEY`.
- Automatic retries (ADR 0016): exponential backoff with jitter, `Retry-After`, a 90 s budget,
  streams retried only before their first text; `--fallback-model`; retry notices in the terminal.
- Layered settings (ADR 0017): defaults, `~/.harness/settings.json`, project and local files,
  `HARNESS_*` variables, flags; `--show-config` shows each value's source; unknown keys warn
  with suggestions; secrets in settings files are refused; `.env` files for keys, with a
  warning when the workspace's `.env` isn't git-ignored; project settings that redirect
  prompts are flagged.
- Usage and cost (ADR 0018): `Usage` counts cache reads and writes (Ollama, OpenAI-compatible and
  Anthropic); per-turn cost in the terminal, `/cost`, a session summary on exit; dated prices for
  Claude models, free local models, a `prices` setting for others, unknown prices shown as such.
- User guide: [choosing a model and provider](docs/user-guide/models.md); developer guide:
  [writing a provider](docs/developer-guide/writing-a-provider.md).
- `ProviderError` carries `status`, `retryable` and `retry_after`.
- Wire-format tests for the Ollama adapter against a fake HTTP server (`httpx.MockTransport`).

## [0.2.0] - 2026-10-06

### Added
- Professional documentation set: README, getting started, user guide, reference,
  architecture, decision records (ADR 0001-0003), contributing and security policies.
- MIT license.
- Optional dependency groups: `tui`, `web`, `dev` (pytest, ruff), and ruff configuration.
- `scripts/check_docs.py`: fails if any relative link in the docs is broken.
- `@tool` decorator: tool schemas are generated from type hints and docstrings (ADR 0004).
- Tool safety metadata: `read_only`, `concurrency_safe`, `destructive`, all defaulting to the
  unsafe value; flags may depend on the call's arguments.
- Developer guide: [Writing a tool](docs/developer-guide/writing-tools.md).
- Tool registry: unknown tools, missing/unknown/mistyped arguments and invalid choices are
  reported to the model with the expected signature; quoted numbers and booleans
  (`"30"`, `"true"`) are accepted; `null` for an optional argument means "use the default".
- Approval: every tool call that isn't read-only asks first (`y` / `n` / `a`lways); `--yes`
  approves everything. Without an approver such calls are refused (ADR 0005).
- `agent.stop_reason`: `completed`, `max_steps`, `max_tokens`, `cancelled` or `error`.
- `tool_denied` event.

- `read_file` reads in pages: `offset` (negative = from the end) and `limit`, numbered lines,
  a header saying which lines were returned and where to continue, and clear handling of
  empty, binary, non-UTF-8 and missing files (ADR 0006).
- `Workspace`: one object resolves every tool path and remembers what the model has read.
- `glob` and `grep` tools (pure Python, ADR 0007): name patterns, regex search with context,
  `files`/`count` modes, plain-text fallback for invalid patterns, capped output.
- Sample code project in `workspace/project` (a small cart library with a failing test).
- System prompt tells the model to grep for a likely word to find definitions.
- `edit_file` (exact, unique string replacement) and `write_file` (create or overwrite), both
  refusing files the model hasn't read or that changed since (ADR 0008); unified diffs in
  results and approval prompts; CRLF files and copied line numbers handled.
- Tool hooks: `check` (runs before approval) and `preview` (shown when approving).
- `harness.tools.default_tools(ws)`: the standard tool set.
- `run_shell` tool (ADR 0011): bash wherever possible (Git for Windows' bash on Windows, then
  PowerShell), `HARNESS_SHELL` to choose; runs in the workspace root; timeout that stops the
  whole process tree, closed stdin, UTF-8 output, real exit codes from PowerShell, output that
  keeps the end.

### Changed
- Tool results longer than 8,000 characters are shortened, keeping the start and the end.
- Default `--max-steps` raised from 10 to 20: fix-and-test tasks need more steps.
- Test providers (ADR 0012): `ScriptedProvider`, and `RecordingProvider`/`ReplayProvider` for
  cassettes of real runs, with machine-specific text normalized; a recorded bug-fix run is
  replayed in the test suite. `scripts/record_cassette.py` re-records it.
- `pytest -m live` for tests against a real model (skipped by default); coverage via pytest-cov.
- When the model repeats an identical call with an identical result, the result says so.
- `glob` forgives a pattern that repeats the folder being searched (`project/a.py` in `project`).
- Message and reply serialization (`message_to_dict`, `reply_from_dict`, ...).
- Several tool calls in one reply: consecutive concurrency-safe calls run in parallel (up to 8
  threads); others run alone, in order (ADR 0010).
- The workspace snapshot in the system prompt skips folders like `.git`, `.venv` and
  `node_modules`.

## [0.1.0] - 2026-10-05

### Added
- Agent loop with two stop conditions (final answer, step limit), tool errors returned to
  the model as text, and rollback of a failed or cancelled turn.
- Provider-neutral message model (`Message`, `ToolCall`, `Reply`, `Usage`).
- Ollama provider adapter, including a fix for reasoning text leaking from thinking models.
- `list_dir` and `read_file` tools bound to a workspace folder, and a workspace snapshot in
  the system prompt.
- Terminal chat (`harness`) with tool-call display, `/reset`, `/bye` and per-turn token counts.

[Unreleased]: https://github.com/havish-coder/agent-harness/compare/v0.11.1...HEAD
[0.11.1]: https://github.com/havish-coder/agent-harness/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/havish-coder/agent-harness/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/havish-coder/agent-harness/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/havish-coder/agent-harness/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/havish-coder/agent-harness/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/havish-coder/agent-harness/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/havish-coder/agent-harness/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/havish-coder/agent-harness/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/havish-coder/agent-harness/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/havish-coder/agent-harness/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/havish-coder/agent-harness/compare/lesson-07...v0.2.0
[0.1.0]: https://github.com/havish-coder/agent-harness/releases/tag/lesson-07
