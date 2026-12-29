# Architecture decision records

An ADR records one significant decision: the context, the options, what we chose and what it
costs. ADRs are never edited after they are accepted; a later ADR can *supersede* one.

Copy [the template](template.md) to `NNNN-short-title.md` with the next number.

| # | Decision | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-no-agent-frameworks.md) | No agent frameworks; minimal core dependencies | Accepted |
| [0003](0003-provider-neutral-message-model.md) | One provider-neutral message model | Accepted |
| [0004](0004-tool-schemas-from-type-hints.md) | Generate tool schemas from type hints and docstrings | Accepted |
| [0005](0005-approve-every-non-read-only-call.md) | Ask before every tool call that isn't read-only | Accepted |
| [0006](0006-paged-numbered-file-reads.md) | Read files in numbered, bounded pages | Accepted |
| [0007](0007-pure-python-search.md) | Implement search in pure Python | Accepted |
| [0008](0008-exact-string-edits.md) | Edit files by exact string replacement, only after reading them | Accepted |
| [0009](0009-shell-tool.md) | A single shell tool, PowerShell on Windows | Superseded by 0011 |
| [0010](0010-parallel-safe-tool-calls.md) | Run consecutive concurrency-safe calls on threads | Accepted |
| [0011](0011-prefer-bash-no-cwd.md) | Prefer bash on Windows too, and drop the `cwd` argument | Accepted |
| [0012](0012-record-replay-tests.md) | Test agent behaviour with recorded model runs | Accepted |
| [0013](0013-streaming-generators.md) | Stream with a generator per model call, reported through events | Accepted |
| [0014](0014-openai-compatible-adapter.md) | One OpenAI-compatible adapter for cloud models; keys only from the environment | Accepted |
| [0015](0015-anthropic-adapter-and-caching.md) | A native Anthropic adapter that adds prompt-cache markers | Accepted |
| [0016](0016-retry-policy.md) | Retry temporary provider failures in a wrapper, never mid-text | Accepted |
| [0017](0017-layered-json-settings.md) | Layered JSON settings; secrets only in the environment | Accepted |
| [0018](0018-cost-tracking.md) | Track cost from token counts with a small, dated price table | Accepted |
| [0019](0019-rich-terminal-ui.md) | Render the terminal with rich, keep a plain fallback | Accepted |
| [0020](0020-key-watcher-thread.md) | Watch the keyboard on a thread during agent turns | Accepted |
| [0021](0021-markdown-prompt-commands.md) | Slash commands: local code, or Markdown prompt templates | Accepted |
| [0022](0022-output-styles-and-status-line.md) | Output styles as system-prompt additions; status line computed per prompt | Accepted |
| [0023](0023-latex-math-and-export.md) | Our own LaTeX-to-Unicode converter for the terminal; pandoc and Tectonic for documents | Accepted |
| [0024](0024-deterministic-security-decisions.md) | Make security decisions in deterministic code; treat tool calls as untrusted input | Accepted |
| [0025](0025-path-jail.md) | Confine file tools by resolving paths, then checking containment | Accepted |
| [0026](0026-permission-modes-and-rules.md) | Decide every tool call with modes and allow/ask/deny rules, strictest first | Accepted |
| [0027](0027-read-commands-and-scrub-secrets.md) | Read shell commands before applying rules, and run them without secrets | Accepted |
| [0028](0028-fence-and-taint-untrusted-content.md) | Fence untrusted content, and stop blanket approvals once it has been read | Accepted |
| [0029](0029-web-fetch-with-an-address-guard.md) | Fetch web pages through an address guard that connects to the address it checked | Accepted |
| [0030](0030-hooks-tighten-never-loosen.md) | Hooks are user scripts that can tighten decisions, and never loosen the protected ones | Accepted |
| [0031](0031-redact-audit-and-limit.md) | Redact secrets by shape, keep a hash-chained audit log, and limit a session | Accepted |
| [0032](0032-optional-os-sandbox-for-commands.md) | Run commands in an OS sandbox where the system offers one | Accepted |
| [0033](0033-estimate-context-and-refuse-overflow.md) | Estimate the conversation's size ourselves, and refuse to send what won't fit | Accepted |
| [0034](0034-system-prompt-from-ordered-sections.md) | Build the system prompt from sections ordered by how often they change, within a budget | Accepted |
| [0035](0035-clear-old-tool-results-before-anything-else.md) | Clear old results of re-runnable tools when the window fills, before anything else | Accepted |
| [0036](0036-summarise-when-clearing-is-not-enough.md) | Summarise the older conversation when clearing is not enough, and clear only what the model has used | Accepted |
| [0037](0037-chats-as-append-only-logs-of-messages-and-operations.md) | Save each chat as an append-only log of messages and operations, and rebuild it by replaying | Accepted |
| [0038](0038-memory-files-are-instructions-only-from-folders-you-trust.md) | Read HARNESS.md files into the prompt, but as instructions only when they are the user's | Accepted |
| [0039](0039-agent-notes-record-whether-untrusted-content-was-read.md) | Let the agent save notes for itself, and record in each whether untrusted content had been read | Accepted |
| [0040](0040-a-project-journal-written-at-checkpoints.md) | Keep a fixed-section project journal, written at checkpoints and checked before it is saved | Accepted |
| [0041](0041-keep-a-copy-before-the-edit-tools-write.md) | Keep a copy of a file just before an edit tool writes it, and put it back only if nobody has touched it since | Accepted |
| [0042](0042-a-todo-list-the-harness-can-see.md) | Give the agent a todo list the harness can see, and send it back when it tries to finish early | Accepted |
| [0043](0043-plan-mode-ends-with-the-users-yes.md) | Plan mode ends only with the user's yes, through a tool that exists only in plan mode | Accepted; choices amended by [0056](0056-the-harness-offers-a-plan-the-model-wrote-as-its-answer.md) |
| [0044](0044-let-the-agent-ask-with-limits.md) | Let the agent ask the user a question, with a counter, a label and a warning | Accepted |
| [0045](0045-sub-agents-share-permissions-not-conversations.md) | Sub-agents share the parent's permissions, taint and limits, and not its conversation | Accepted |
| [0046](0046-background-commands-are-the-same-tool.md) | Run a command in the background with a parameter of `run_shell`, not with a second tool | Accepted |
| [0047](0047-skills-load-on-demand-and-are-text-only.md) | Skills are loaded on demand, started by name, and are text only | Accepted |
| [0048](0048-hold-back-tool-definitions-until-the-model-asks.md) | Hold back the definitions of rarely used tools until the model asks for them | Accepted |
| [0049](0049-mcp-servers-are-yours-their-words-are-not.md) | Connect MCP servers over stdio, from your user settings only, with tools that ask and results that are untrusted | Accepted |
| [0050](0050-a-worktree-per-session-removed-only-if-nothing-is-lost.md) | A git worktree per session on request, removed at the end only if nothing in it would be lost | Accepted |
| [0051](0051-a-standard-library-web-server-with-server-sent-events.md) | The web interface is a standard-library HTTP server that streams events with Server-Sent Events | Accepted |
| [0052](0052-the-page-is-plain-html-css-and-javascript.md) | The page is plain HTML, CSS and JavaScript, and model text becomes HTML only through an escape-first renderer | Accepted |
| [0053](0053-the-agents-questions-wait-in-the-page.md) | The agent's questions wait in the page: one at a time, the first answer counts, Stop answers no | Accepted |
| [0054](0054-the-page-switches-by-rebuilding-the-session.md) | The page opens other chats with slash commands, and other projects and models by rebuilding the session; it never takes a key, nor a folder you haven't used | Accepted |
| [0055](0055-web-ui-security-headers-origin-and-a-private-opener.md) | Web UI security: an attack lab, then an origin check, JSON-only requests, security headers and a private opener | Accepted |
| [0056](0056-the-harness-offers-a-plan-the-model-wrote-as-its-answer.md) | The harness offers a plan the model wrote as its answer, and accepting it carries the plan out | Accepted |
| [0057](0057-the-agent-takes-any-task-in-any-language.md) | The agent takes any task in any language: the role says so first, and the prompt's last line hands over to the request | Accepted |
| [0058](0058-the-context-window-fits-your-gpu-unless-you-say.md) | The context window is sized for your GPU unless you set it, and can change while you work | Accepted |
| [0059](0059-the-run-graph-places-each-node-once.md) | The run graph places each node once, on rings around its request, and never moves it | Accepted |
| [0060](0060-plugins-are-text-with-options-installed-for-you.md) | Plugins are text with options, installed for you, and yours win every clash | Accepted |
| [0061](0061-a-code-graph-in-sqlite-answers-where-things-are.md) | A code graph in SQLite answers "where is it" before the model reads whole files | Accepted |
| [0062](0062-the-window-is-measured-against-a-speed-floor-you-choose.md) | The window is measured against a speed floor you choose, and `harness setup` asks the questions | Accepted |
| [0063](0063-locks-the-system-drops-let-several-terminals-share-one-folder.md) | Locks the operating system drops let several terminals share one folder | Accepted |
| [0064](0064-web-search-reads-duckduckgos-html-page.md) | Search the web by reading DuckDuckGo's HTML results page, and say so when it can't be read | Superseded by 0083 |
| [0065](0065-the-summary-is-written-a-digest-at-a-time-while-you-are-idle.md) | The summary is written a digest at a time while you are idle, and the conversation starts over from it | Accepted |
| [0066](0066-the-direct-engine-keeps-feed-forward-weights-in-ram.md) | A direct engine that keeps feed-forward weights, not whole layers, in RAM | Accepted |
| [0067](0067-plan-mode-may-look-things-up-and-ends-in-a-plan.md) | Plan mode may look things up on the web, and ends in a plan | Accepted |
| [0068](0068-an-approved-plan-is-built-in-small-steps-that-are-proved.md) | An approved plan is built in small steps, and a step counts when a command has proved it | Accepted; the target is not reached yet |
| [0069](0069-a-projects-env-file-sets-only-api-keys-and-unclear-commands-ask.md) | A project's `.env` sets only API keys, and a command we can't read in full asks | Accepted |
| [0070](0070-plan-mode-refuses-what-changes-the-project-and-nothing-else.md) | Plan mode refuses what changes the project, and nothing else | Accepted |
| [0071](0071-whole-functions-are-merged-by-name-and-the-result-is-proved.md) | Whole functions are merged by name, and the result is proved | Accepted; not yet measured with a model |
| [0072](0072-nothing-of-a-project-runs-before-you-trust-it.md) | Nothing of a project runs before you trust it, and a path is judged before it is touched | Accepted |
| [0073](0073-the-harness-runs-the-proofs-itself.md) | The harness runs each step's proof itself, and undoes a step that breaks what worked | Accepted |
| [0074](0074-specialists-build-the-plan-steps.md) | A Builder and a Fixer, each in a clean chat, build the plan steps that have a harness proof | Accepted |
| [0075](0075-the-split-carries-the-whole-request-and-a-tester-fills-missing-proofs.md) | The split must carry what the request names, and a Tester writes the proofs the split couldn't | Accepted |
| [0076](0076-think-to-plan-build-without-and-no-last-check-when-every-step-is-proved.md) | Think to plan, build without it, and no last check when every step is proved | Accepted |
| [0077](0077-a-small-model-gets-a-smaller-prompt-not-fewer-tools.md) | A small model gets a smaller prompt, not fewer tools | Accepted |
| [0078](0078-an-advisor-reads-the-conversation-and-says-one-thing-or-nothing.md) | An advisor reads the conversation and says one thing, or nothing | Accepted |
| [0079](0079-other-programs-drive-the-harness-over-stdio-and-change-none-of-its-rules.md) | Other programs drive the harness over stdio, and change none of its rules | Accepted |
| [0080](0080-a-batch-of-sub-agent-jobs-runs-in-turn-and-each-answer-is-checked.md) | A batch of sub-agent jobs runs in turn, and each answer is checked against its schema | Accepted |
| [0081](0081-the-harness-proves-a-fix-with-the-test-that-failed.md) | The harness proves a fix with the test that failed | Accepted |
| [0082](0082-the-interface-is-drawn-as-a-game-of-go.md) | The interface is drawn as a game of Go | Accepted |
| [0083](0083-web-search-asks-several-services-in-turn.md) | Web search asks several services in turn | Accepted |
| [0084](0084-sub-agents-work-side-by-side-on-a-cloud-model.md) | Sub-agents work side by side on a cloud model, and only their waiting overlaps | Accepted |
| [0085](0085-some-commands-never-run-and-a-no-ends-the-asking.md) | Some commands never run, a question says what a command reaches, and a no ends the asking | Accepted |
