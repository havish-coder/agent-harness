# 0079. Other programs drive the harness over stdio, and change none of its rules

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Two requests from the openclaw study (`OPENCLAW-RESEARCH.md`, a local file) let other programs use the harness:
- **H4**, an MCP server, so another agent can hand a task to ours;
- **H3**, an Agent Client Protocol (ACP) agent, so an editor such as Zed can use the harness as its agent.

The user chose a "run a task" tool for MCP and the server side only for ACP (2026-12-20). Both protocols are JSON-RPC 2.0 over stdio, one
message per line, and we already speak the client side of MCP (`harness/mcp.py`). ADR 0002 rules out frameworks and SDKs.

The risk is new: something other than the user now sends requests. An editor's `session/new` names a folder and a list of MCP servers. An
MCP client's tool call carries arbitrary text. Stage I made `provider` and `base_url` user-only, ADR 0049 keeps MCP servers in your own
settings, and ADR 0072 runs nothing of a project before you trust it. A wire protocol must not become a way around those three rules.

## Options
1. **The official SDKs.** Less protocol code, but two dependencies, against ADR 0002.
2. **One small stdio JSON-RPC transport of our own, and two thin servers on it.** Everything is in our code.
3. **Let the client configure the session**: mode, trust, servers. That's convenient, but it hands our rules to whatever starts us.

## Decision
Option 2, with the client allowed to change nothing about the rules.
- **`harness/stdio_rpc.py`:**
  - **Output:** the harness keeps the real stdout for frames and points `sys.stdout` at stderr, so a stray print or an engine message
    can't corrupt the protocol. Frames are UTF-8 lines written under one lock.
  - **Input:** a reader thread routes the client's answers back to our own requests (ACP's permission questions). Every program the
    harness starts now passes `stdin=DEVNULL`, so no child can swallow the client's next message. That fixed 13 calls.
- **`harness mcp-serve`:** `run_task(prompt, chat_id?)` and `list_chats()`. Nobody can be asked, so approval works as in headless mode.
  The prompt goes straight to the agent, never through the slash-command handler, so a prompt can't run `/mode` or `/trust`.
- **`harness acp`:**
  - Events become `session/update` notifications. A question becomes `session/request_permission`, and "always" is offered only where
    the terminal would offer it. Cancel uses the web page's stop mechanism.
  - The editor's `mcpServers` are ignored, and its `cwd` is not trusted. `harness acp` has no `--trust`, because the folder comes from the
    editor, so a flag in the editor's config would trust every repository it opens. A home folder or a drive root is refused as a cwd.
  - `loadSession` is false and all prompt capabilities are false in v1.
- **What only the command line and the user's own settings decide:** the workspace, the mode, trust, the provider and the model.

## Consequences
- Another agent or an editor gets the same permissions, path jail, taint and audit as the terminal. For changes it needs
  `--mode accept-edits` or allow rules that you chose.
- One task at a time per server, or per ACP session. That's simple, and it means a client that pipelines prompts gets an error.
- Long tasks can outlive an MCP client's tool-call timeout. The docs say so.
- Neither server has met a real client yet (Claude Code, Cursor, Zed). The ACP field names were checked against the specification on
  2026-12-20, not against Zed itself.
- A new harness feature that starts a program must pass `stdin=DEVNULL` too, and `tests/test_stdio_rpc.py` checks this for `run_shell`.
