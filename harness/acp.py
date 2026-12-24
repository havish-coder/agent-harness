"""H3: `harness acp`, the harness as an Agent Client Protocol agent that an editor (Zed, ...) starts and talks to over stdio.

The transport is harness/stdio_rpc.py (newline-delimited JSON-RPC 2.0, we own stdout). The editor sends `initialize`, `session/new {cwd}`,
then `session/prompt` for each request; while it runs we send `session/update` notifications (the reply as it streams, thoughts, tool calls
and their results, the todo list as a plan) and, when the permissions say "ask", the request `session/request_permission`. `session/cancel`
stops the request. Everything else the protocol offers (loading sessions, images, the editor's own files and terminals) we don't claim.

What the agent may do is decided by you: `--mode` and the provider come from this command line and your settings, never from the
editor. Two choices follow from that:

  * the `mcpServers` of `session/new` are ignored: the MCP servers a session uses come only from your own settings (ADR 0049), because
    a server is a program that runs as you;
  * the editor's folder is never trusted by being opened (ADR 0072): it is trusted only if you already trusted it (`/trust` in a terminal there); `--trust` is refused, and a home folder or drive root is refused.

A request's text comes from its text blocks; a resource_link or embedded resource becomes a line that names it, and the agent reads the
file through its own tools, inside the workspace jail. No terminal pieces are used (no key watcher, no prompt_toolkit, no input()).
"""
import sys
import threading
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from harness import __version__
from harness.config import ConfigError
from harness.fixproof import line as fix_line
from harness.headless import HeadlessUI
from harness.providers.base import ProviderError
from harness.stdio_rpc import INVALID_PARAMS, INVALID_REQUEST, Closed, Rpc, RpcError, claim_stdio

VERSION = 1                       # the ACP protocol version we speak
NO_SESSION = -32002               # ACP's "resource not found"
RESULT_CHARS = 4000               # a tool result shown to the editor is cut here (as on the web page)
PREVIEW_CHARS = 4000              # the same for the preview of a change shown with a permission request
TITLE_CHARS = 80                  # the argument shown in a tool call's title
KINDS = {"read_file": "read", "list_dir": "read", "grep": "search", "glob": "search", "edit_file": "edit", "write_file": "edit",
         "write_function": "edit", "run_shell": "execute", "web_fetch": "fetch", "web_search": "fetch"}
STOPS = {"completed": "end_turn", "max_steps": "max_turn_requests", "max_tokens": "max_tokens", "cancelled": "cancelled"}
EXPLAINED = {"loop": "the model kept repeating itself", "stuck": "the model made the same call again and again",
             "limit": "a session limit was reached", "context_full": "the conversation no longer fits the model's window",
             "blocked": "a hook refused the request"}      # stopped for these: end_turn, after a line that says why
SHOWN = ("path", "command", "pattern", "url", "query")     # the argument a tool call's title shows, first one present


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def prompt_text(blocks) -> str:
    """The request from a prompt's content blocks: text as it is, a resource named by one line. Anything else (images, audio: not offered) is skipped."""
    parts = []
    for b in blocks if isinstance(blocks, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and isinstance(b.get("text"), str):
            parts.append(b["text"])
        elif b.get("type") == "resource_link" and isinstance(b.get("uri"), str):
            parts.append(f"(the user attached {b.get('name') or b['uri']}: {b['uri']})")
        elif b.get("type") == "resource" and isinstance(b.get("resource"), dict) and isinstance(b["resource"].get("uri"), str):
            parts.append(f"(the user attached {b['resource']['uri']})")
    return "\n\n".join(parts).strip()


class AcpUI(HeadlessUI):
    """The Session's ui for one ACP session: events become `session/update` notifications. No ask_choice/ask_text: the agent's ask_user
    tool isn't offered. The prompt's thread is the only one that runs the agent."""

    def __init__(self, rpc: Rpc, sid: str):
        super().__init__("text")
        self.rpc, self.sid = rpc, sid
        self.stop = threading.Event()          # session/cancel: the next event in the turn's thread raises KeyboardInterrupt (as the web page's Stop)
        self.turn: threading.Thread | None = None
        self.root: Path = Path()
        self.streamed = False                  # some of this request's reply went out as chunks: the final answer would repeat it
        self.refused: set[str] = set()
        self.cancelled = False

    def update(self, what: str, **fields) -> None:
        self.rpc.notify("session/update", {"sessionId": self.sid, "update": {"sessionUpdate": what, **fields}})

    def say(self, text: str, kind: str = "agent_message_chunk") -> None:
        self.update(kind, content=text_block(text))

    def locations(self, args: dict) -> list[dict]:
        path = args.get("path")
        return [{"path": str(Path(path) if Path(path).is_absolute() else self.root / path)}] if isinstance(path, str) and path else []

    def __call__(self, kind, data):
        if self.stop.is_set() and threading.current_thread() is self.turn:
            self.stop.clear()
            raise KeyboardInterrupt            # the agent's own cancel path rolls the turn back, as Esc does in the terminal
        if kind == "text_delta":
            self.streamed = True
            self.say(data)
        elif kind == "thinking_delta":
            self.say(data, "agent_thought_chunk")
        elif kind == "tool_call":
            self.update("tool_call", toolCallId=data.id, title=title(data), kind=KINDS.get(data.name, "other"), status="in_progress",
                        locations=self.locations(data.arguments))
        elif kind in ("tool_denied", "tool_refused"):
            self.refused.add((data if kind == "tool_denied" else data[0]).id)
        elif kind == "tool_result":
            call, result = data
            failed = result.startswith("Error") or call.id in self.refused
            self.update("tool_call_update", toolCallId=call.id, status="failed" if failed else "completed",
                        content=[{"type": "content", "content": text_block(result[:RESULT_CHARS])}])
        elif kind == "todos":
            self.update("plan", entries=[{"content": t["content"], "priority": "medium", "status": t["status"]} for t in data])
        elif kind == "not_run":
            self.say(data)                     # it matters most here: the editor may show nothing else about a claim that wasn't carried out
        elif kind == "fix_proof":
            self.say(fix_line(data))
        elif kind == "limit":
            self.say(f"stopped: {data}")

    def answer(self, text):
        if not self.streamed:
            self.say(text)

    def error(self, text):
        if not self.cancelled:                 # "cancelled" is not an error to show: the editor asked for it
            self.errors.append(text)
            print(f"error: {text}", file=sys.stderr)
            self.say(f"error: {text}")


def title(call) -> str:
    """A tool call's name and its main argument, short."""
    shown = next((str(call.arguments[k]) for k in SHOWN if call.arguments.get(k)), "")
    shown = " ".join(shown.split())
    return call.name + (" " + (shown if len(shown) <= TITLE_CHARS else shown[:TITLE_CHARS - 3] + "...") if shown else "")


class Acp:
    def __init__(self, args):
        self.args = args
        self.rpc: Rpc | None = None            # set by main, once the handlers exist
        self.sessions: dict[str, tuple] = {}   # id -> (Session, AcpUI, a lock held while a prompt runs)

    # --- the approver ---------------------------------------------------------------------------
    def approver(self, sid: str, ui: AcpUI):
        def approve(call, tool, decision=None):
            """session/request_permission. allow_always is offered only when the permissions can remember a rule for it (never for code in
            a command), and means "always"; anything but a chosen allow option, including a cancelled answer, is no."""
            options = [{"optionId": "allow_once", "name": "Allow", "kind": "allow_once"},
                       {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"}]
            if decision is not None and decision.remember is not None:
                options.insert(1, {"optionId": "allow_always", "name": "Always allow", "kind": "allow_always"})
            try:
                preview = tool.preview(**call.arguments) if tool.preview else ""
            except Exception as e:             # a preview that fails mustn't stop the question
                preview = f"(no preview: {e})"
            shown = "\n".join(x for x in (decision.reason if decision else "", preview[:PREVIEW_CHARS]) if x)
            try:        # ponytail: no timeout, as a person decides; a client that closes ends the wait (Closed), and cancel is answered by the client
                result = self.rpc.call("session/request_permission", {
                    "sessionId": sid, "options": options,
                    "toolCall": {"toolCallId": call.id, "title": title(call), "kind": KINDS.get(call.name, "other"), "status": "pending",
                                 "locations": ui.locations(call.arguments),
                                 **({"content": [{"type": "content", "content": text_block(shown)}]} if shown else {})}})
            except (RpcError, Closed):
                return False
            outcome = result.get("outcome") if isinstance(result, dict) else None
            chosen = outcome.get("optionId") if isinstance(outcome, dict) and outcome.get("outcome") == "selected" else None
            if chosen not in {o["optionId"] for o in options}:
                return False
            return {"allow_once": True, "allow_always": "always"}.get(chosen, False)
        return approve

    # --- the protocol -----------------------------------------------------------------------------
    def initialize(self, params: dict) -> dict:
        return {"protocolVersion": VERSION,
                "agentCapabilities": {"loadSession": False,
                                      "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                                      "mcpCapabilities": {"http": False, "sse": False}},
                "agentInfo": {"name": "agent-harness", "title": "Agent Harness", "version": __version__}, "authMethods": []}

    def new_session(self, params: dict) -> dict:
        from harness.cli import open_session, too_broad  # not at the top: cli dispatches here, lazily
        cwd = params.get("cwd")
        if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
            raise RpcError(INVALID_PARAMS, "cwd must be the absolute path of an existing folder")
        if too_broad(Path(cwd)):                # in the terminal this is a warning on stderr; here nobody would see it
            raise RpcError(INVALID_PARAMS, f"{cwd} is your home folder or a drive root: too much to hand an agent. Open a project folder.")
        # params["mcpServers"] is ignored on purpose: see the module docstring
        sid = "sess_" + uuid.uuid4().hex[:16]
        ui = AcpUI(self.rpc, sid)
        try:
            session = open_session(self.args, ui, self.approver(sid, ui), "acp", Path(cwd))
        except (ProviderError, ConfigError, OSError) as e:
            raise RpcError(-32603, str(e)) from None
        ui.root = session.ws.root
        self.sessions[sid] = (session, ui, threading.Lock())
        return {"sessionId": sid}

    def find(self, params: dict) -> tuple:
        found = self.sessions.get(params.get("sessionId"))
        if found is None:
            raise RpcError(NO_SESSION, "unknown session")
        return found

    def prompt(self, params: dict) -> dict:
        """Run one request. Runs on its own thread (the reader must stay free for the permission answer and for session/cancel)."""
        from harness.cli import run_turn
        session, ui, running = self.find(params)
        text = prompt_text(params.get("prompt"))
        if not text:
            raise RpcError(INVALID_PARAMS, "the prompt has no text")
        if not running.acquire(blocking=False):
            raise RpcError(INVALID_REQUEST, "a prompt is already running in this session")
        try:
            ui.stop.clear()
            ui.turn, ui.streamed, ui.cancelled = threading.current_thread(), False, False
            ui.errors.clear()
            ui.refused.clear()
            try:
                run_turn(session, SimpleNamespace(watching=nullcontext), text, mentions=False)
            except Exception as e:               # a bug in one request shouldn't end the session
                ui.error(f"{type(e).__name__}: {e}")
            stop = "cancelled" if ui.cancelled else session.agent.stop_reason or ("error" if ui.errors else "completed")
            if stop == "error":
                raise RpcError(-32603, "; ".join(ui.errors) or "the request failed")
            if stop in EXPLAINED:
                ui.say(f"(stopped: {EXPLAINED[stop]})")
            return {"stopReason": STOPS.get(stop, "end_turn")}
        finally:
            running.release()

    def cancel(self, params: dict) -> None:
        found = self.sessions.get(params.get("sessionId"))
        if found is not None and found[2].locked():
            found[1].cancelled = True
            found[1].stop.set()                  # ponytail: noticed at the next event, so a long command finishes first; a thread can't be killed safely

    def handlers(self) -> dict:
        return {"initialize": self.initialize, "session/new": self.new_session, "session/prompt": self.prompt, "session/cancel": self.cancel}


def main(argv: list[str]) -> int:
    from harness.cli import parse_args
    args = parse_args(argv)
    if args.trust:                              # the editor's folder isn't the one you named here: ADR 0072, ADR 0079
        print("harness acp: --trust is not accepted: the folder comes from the editor, so it would trust every repository the editor opens. "
              "Run /trust once in a terminal in that folder instead.", file=sys.stderr)
        return 2
    inp, out = claim_stdio()                    # before anything can print: one stray line would corrupt the client's first read
    acp = Acp(args)
    acp.rpc = Rpc(acp.handlers(), inp, out, threaded=("session/prompt",))
    acp.rpc.serve()
    for session, _, _ in acp.sessions.values():
        session.close()
    return 0
