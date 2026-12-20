# Using the harness from other programs: MCP and ACP

Two commands let other programs drive the harness. Both talk JSON-RPC over the program's standard input and output: one JSON message per
line, and the harness's own messages go to standard error.

| Command | For | What the other program gets |
|---|---|---|
| `harness mcp-serve` | another agent (Claude Code, Cursor, any MCP client) | two tools: `run_task` and `list_chats` |
| `harness acp` | an editor that speaks the Agent Client Protocol (Zed, and others) | the harness as the editor's agent: the reply streamed, tool calls, the to-do list as a plan, approvals in the editor |

**What the other program can't change.** The workspace, the permission mode, trust, the provider and the model come only from the
command line and your own settings, never from anything the other program sends. A prompt that says `/mode bypass` or `/trust` is text
for the model, not a command. MCP servers come only from your user settings ([MCP](mcp.md)), so an editor's list of MCP servers is
ignored. See [ADR 0079](../adr/0079-other-programs-drive-the-harness-over-stdio-and-change-none-of-its-rules.md).

## `harness mcp-serve`

```text
harness mcp-serve [--workspace PATH] [--mode MODE] [--trust] [--provider NAME] [--model MODEL] [--base-url URL]
```

The other agent starts this command and gets two tools:
- **`run_task(prompt, chat_id?)`** runs one request in the workspace. It returns the answer and a footer:
  - the model calls and the files changed;
  - why the request stopped, if it stopped early;
  - a `warning:` line if the agent only claimed a change it didn't make;
  - the chat id. Pass it as `chat_id` to continue that chat.
- **`list_chats()`** returns the workspace's saved chats: id, age, size and title.

Nobody can be asked, so a call that needs approval is refused, as with `harness -p` ([headless](headless.md)). For the other agent to
change files, start the server with `--mode accept-edits` or write allow rules in your settings. `--mode bypass` runs everything without
asking, so use it only in a throwaway folder. One task runs at a time; a second call while one runs is answered "busy". A task can take
minutes, and many MCP clients give up on a tool call after about a minute, so raise the client's timeout or keep tasks small.

For example, in a client's MCP settings. Give the full path to `harness`: the client starts it without your virtual environment.

```json
{"mcpServers": {"agent-harness": {"command": "C:/path/to/agent-harness/.venv/Scripts/harness.exe", "args": ["mcp-serve", "--workspace", "C:/code/my-project", "--mode", "accept-edits"]}}}
```

## `harness acp`

```text
harness acp [--mode MODE] [--provider NAME] [--model MODEL] [--base-url URL]
```

The editor starts this command, opens a session in its project folder and sends your prompts. What it gets back:

| From the harness | As ACP |
|---|---|
| the reply as it streams, and the model's reasoning | `agent_message_chunk`, `agent_thought_chunk` |
| a tool call, and its result | `tool_call` (read, search, edit, execute, fetch or other, with the file's path) and `tool_call_update` (completed or failed) |
| the to-do list | `plan` |
| a question about a call | `session/request_permission`: Allow once, Reject, and Allow always only where the terminal would offer "always" |
| a warning that a change was only claimed, or why the request stopped | a message chunk |

Stopping in the editor stops the request at the next event: within a fraction of a second while the model is writing, or after a
running command finishes. The editor's folder is **not trusted** just because the editor opened it. `harness acp` has no `--trust`: it would trust every folder
the editor ever opens, a freshly cloned repository included. To trust a project, run `/trust` once in a terminal in that folder
([untrusted content](untrusted-content.md)). A home folder or a drive root is refused as a session folder. Saved chats are not offered to the editor yet (`loadSession` is
false), and images in prompts aren't accepted.

For Zed, an entry like this in its `settings.json` should work. Check it against Zed's own documentation for external agents, because
it wasn't tested in Zed itself:

```json
{"agent_servers": {"Agent Harness": {"type": "custom", "command": "C:/path/to/agent-harness/.venv/Scripts/harness.exe", "args": ["acp"], "env": {}}}}
```

## What was tested
Both servers were tested with scripted clients: our own MCP client (`harness/mcp.py`) against `harness mcp-serve`, and a JSON-RPC script
against `harness acp`. On 2026-12-20, `harness acp` on qwen3:4b-instruct streamed its reply and tool calls and asked to write `calc.py`
and to run it. Answered "allow once", it fixed the file in 54 seconds; a second run on the same task made no tool call and left the file
as it was. A cancel was answered `cancelled` about 0.1 seconds after it was sent. Real clients (Claude Code, Cursor, Zed) were not tried.
