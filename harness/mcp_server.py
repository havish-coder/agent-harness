"""H4: `harness mcp-serve`, the harness as an MCP server another agent (Claude Code, Cursor, ...) can call.

harness/mcp.py is the client side of the protocol; this is the server side, on the transport of harness/stdio_rpc.py. The other program
starts `harness mcp-serve [--workspace PATH] [--mode MODE] [--trust] [--provider ...]` and asks for tools over stdio. Two tools:

    run_task(prompt, chat_id?)   run one request in this workspace and return the answer, a footer (model calls, files changed, any warning
                                 that something was only claimed) and the chat id to continue with `chat_id`
    list_chats()                 the saved chats of the workspace: id, title, age

What the server may do is decided by you, only through its command line and your settings, never by a tool argument: the workspace, the mode,
the trust and the model are fixed when it starts. Nobody can be asked, so a call that needs approval is refused (the same as `harness -p`):
start it with `--mode accept-edits`, or write allow rules in your settings, if the other agent should be able to change files; `--mode bypass`
(or `--yes`) runs everything unasked, so only in a throwaway folder. The prompt is a request for the agent, never a slash command, and no
@file in it is attached. One task runs at a time: a second call while one runs is answered "busy". A task can take minutes, and many MCP
clients give up on a tool call after a minute or so: raise the client's timeout, or keep the task small.
"""
import sys
import threading
from contextlib import nullcontext
from types import SimpleNamespace

from harness import __version__
from harness.chats import ChatLocked
from harness.commands import resume_text
from harness.config import ConfigError
from harness.fixproof import line as fix_line
from harness.headless import HeadlessUI
from harness.mcp import PROTOCOL, SUPPORTED
from harness.providers.base import ProviderError
from harness.stdio_rpc import INVALID_PARAMS, Rpc, RpcError, claim_stdio
from harness.tools.base import EDIT_TOOLS

TOOLS = [
    {"name": "run_task",
     "description": "Run one request with the Agent Harness coding agent in its workspace and return its answer. Changes to files are refused "
                    "unless the server was started with --mode accept-edits or with allow rules. May take minutes. chat_id: continue a saved chat.",
     "inputSchema": {"type": "object", "required": ["prompt"], "additionalProperties": False,
                     "properties": {"prompt": {"type": "string", "description": "what you want done"},
                                    "chat_id": {"type": "string", "description": "a chat id from an earlier run_task or list_chats, to continue it"}}}},
    {"name": "list_chats", "description": "The saved chats of the workspace: id, age, size and title.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]


class TaskUI(HeadlessUI):
    """HeadlessUI that also notes which files the task changed and what the harness warned about."""

    def __init__(self):
        super().__init__("text")
        self.changed: list[str] = []
        self.warnings: list[str] = []
        self.refused: set[str] = set()

    def __call__(self, kind, data):
        if kind in ("tool_denied", "tool_refused"):
            self.refused.add((data if kind == "tool_denied" else data[0]).id)
        elif kind == "tool_result":
            call, result = data
            path = call.arguments.get("path")
            if call.name in EDIT_TOOLS and call.id not in self.refused and not result.startswith("Error") and path and path not in self.changed:
                self.changed.append(path)
        elif kind == "not_run":
            self.warnings.append(data)
        elif kind == "fix_proof" and data[1] != "proved":
            self.warnings.append(fix_line(data))
        super().__call__(kind, data)

    def clear(self):
        self.answer_text, self.notes, self.errors, self.steps = None, [], [], 0
        self.changed, self.warnings, self.refused = [], [], set()


class Server:
    def __init__(self, session, ui: TaskUI):
        self.session, self.ui = session, ui
        self.busy = threading.Lock()                  # held while a task runs: a second run_task finds it taken

    # --- the tools ----------------------------------------------------------------------------
    def run_task(self, prompt, chat_id=None) -> tuple[str, bool]:
        from harness.cli import run_turn  # not at the top: cli dispatches here, lazily
        s, ui = self.session, self.ui
        if not isinstance(prompt, str) or not prompt.strip():
            return "the prompt is empty", True
        ui.clear()
        s.reset()                                     # a task starts a fresh conversation (this also lets go of the chat the last one wrote)
        if chat_id:
            if s.store is None:
                return "chats aren't being saved on this server (save_chats is off), so there is nothing to continue", True
            try:
                info = s.store.find(chat_id)
            except ChatLocked as e:
                return str(e), True
            if info is None:
                return f"no single chat matches '{chat_id}': list_chats shows them", True
            resume_text(s, info)
        try:
            run_turn(s, SimpleNamespace(watching=nullcontext), prompt.strip(), mentions=False)
        except Exception as e:                        # a bug in one task shouldn't end the server
            ui.error(f"{type(e).__name__}: {e}")
        stop = s.agent.stop_reason or ("error" if ui.errors else "completed")
        answer = ui.answer_text if ui.answer_text is not None else "\n".join(ui.notes)
        foot = [f"model calls: {ui.steps}", "files changed: " + (", ".join(ui.changed) or "none")]
        if stop != "completed":
            foot.append(f"stopped: {stop}")
        foot += [f"warning: {w}" for w in ui.warnings]
        foot += [f"error: {e}" for e in ui.errors]
        if s.chat is not None:
            foot.append(f"chat id: {s.chat.id} (pass it as chat_id to continue)")
        return answer + "\n\n---\n" + "\n".join(foot), stop in ("error", "cancelled") or bool(ui.errors)

    def list_chats(self) -> tuple[str, bool]:
        if self.session.store is None:
            return "chats aren't being saved on this server (save_chats is off)", False
        rows = [f"{i.id}  {i.age()}  {i.messages} msgs  {i.title or '(no title)'}" for i in self.session.chats()]
        return "\n".join(rows) or "no saved chats in this workspace yet", False

    # --- the protocol -------------------------------------------------------------------------
    def initialize(self, params: dict) -> dict:
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-harness", "version": __version__}}

    def tools_call(self, params: dict) -> dict:
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS} or not isinstance(args, dict):
            raise RpcError(INVALID_PARAMS, f"unknown tool or bad arguments: {name!r}")
        if name == "list_chats":
            text, error = self.list_chats()
        elif not self.busy.acquire(blocking=False):
            text, error = "busy: another task is running; try again when it has finished", True
        else:
            try:
                text, error = self.run_task(args.get("prompt"), args.get("chat_id"))
            finally:
                self.busy.release()
        return {"content": [{"type": "text", "text": text}], "isError": error}

    def handlers(self) -> dict:
        return {"initialize": self.initialize, "ping": lambda p: {}, "tools/list": lambda p: {"tools": TOOLS}, "tools/call": self.tools_call}


def main(argv: list[str]) -> int:
    inp, out = claim_stdio()                          # before anything can print: one stray line would corrupt the client's first read
    from harness.cli import open_session, parse_args
    ui = TaskUI()
    try:
        session = open_session(parse_args(argv), ui, None, "mcp")
    except (ProviderError, ConfigError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    server = Server(session, ui)
    Rpc(server.handlers(), inp, out, threaded=("tools/call",)).serve()
    session.close()
    return 0
