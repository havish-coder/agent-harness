"""Lesson 53: the web server. The same Session as the terminal, driven over HTTP.

Python's own http.server, one thread per request (ADR 0051). The page talks to it in two directions:

    browser ── POST /api/send {"text"} ──▶ a worker thread runs the request (or a slash command)
    browser ◀── GET /events (Server-Sent Events) ── every event the session reports, numbered

- GET  /              the page; the first visit swaps the key in the address for a cookie
- GET  /static/NAME   its script and style
- GET  /api/state     the conversation so far, the status line's facts, and the last event's number
- GET  /events        the live stream from that number on (a reconnecting page says where it got to)
- POST /api/send      a request or a slash command; while one is running a request is queued (up to 5), a command gets 409
- POST /api/unqueue   {"index"}: take one message out of the queue
- POST /api/stop      stop the running request, as Esc does in the terminal (the queue then waits for you)
- GET  /api/files     a folder of the workspace, for the explorer (Lesson 54)
- GET  /api/find      ?q=words: files of the whole workspace whose path holds every word, at most 50 (the explorer's search)
- GET  /api/machine   {"gpu": {"load", "used", "total"} or null, "branch"}: what the page polls every few seconds; not in /api/state
- GET  /api/file      a text file of the workspace, for the viewer, with secrets hidden
- POST /api/answer    {"id", "answer", "reason"?}: answer the question the agent is waiting on: an approval, a choice, text (Lesson 55)
- GET  /api/chats     this project's saved chats and the projects used before; GET /api/journal, GET /api/settings (Lesson 56)
- POST /api/project   {"path"}: open a project used before; POST /api/connect {"provider", "model", "base_url", "confirm_host"?}: another provider or model
- POST /api/key      {"provider", "key"}: save an API key in ~/.harness/.env (the answer is {"provider", "key_set"}, never the key); GET /api/models ?provider=NAME

Only this computer can connect (127.0.0.1), the Host header must name it, and every request needs the key.
"""
import html
import json
import os
import secrets
import socket
import tempfile
import threading
import time
import webbrowser
from contextlib import nullcontext
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx

from opengo import config, plugins
from opengo.agent import REASON_CHARS, RECOVERED, SAVING, note_line
from opengo.chats import ChatLocked, ChatStore
from opengo.cli import announce, handle_line, trust_question
from opengo.commands import apply_trust, load_commands, resume_text
from opengo.config import ConfigError, describe, key_source, load_dotenv, load_settings, save_key
from opengo.context.prompt import git_branch
from opengo.context.rolling import describe as describe_roll
from opengo.providers.base import ProviderError
from opengo.providers.factory import DEFAULT_MODELS, PROVIDERS, key_host, key_var, list_models
from opengo.security.permissions import CHANGES, MODE_HELP
from opengo.security.redact import is_code, redacted
from opengo.security.taint import unfenced
from opengo.session import Session
from opengo.styles import load_styles
from opengo.tools.search import walk_files
from opengo.tui.latex import render_math
from opengo.tui.plain import always_label
from opengo.web import DEFAULT_PORT
from opengo.workspace import IGNORED_DIRS, Workspace

STATIC = Path(__file__).parent / "static"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml"}            # fixed: Windows' registry can map .js to text/plain, and browsers refuse to run that
KEEP = 5000                  # events kept for a page that reconnects; more than that and it reloads the state instead
PING = 15                    # seconds between keep-alive comments on a quiet stream (also how a closed tab is noticed)
RESULT_CHARS = 4000          # of a tool result, sent to the page
MAX_BODY = 1_000_000
FILE_BYTES = 200_000         # of a file shown in the viewer
FOLDER_ENTRIES = 500         # of a folder shown in the explorer
FIND_RESULTS = 50            # files the explorer's search shows
FIND_VISITED = 20_000        # files looked at for one search: a huge project answers "truncated" instead of making you wait
PREVIEW_CHARS = 20_000       # of a diff shown with an approval question
ANSWER_CHARS = 10_000        # of an answer typed in the page (an edited plan, Lesson 58)
MAX_QUEUE = 5                # messages that wait for the running request (upgrade U12)
NOT_RUN = ("tool_denied", "tool_refused")
SECURITY_HEADERS = {         # Lesson 57: what the page may load and who may frame it; the page needs nothing else
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",                       # the same for browsers without frame-ancestors: no clickjacking a Yes
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",                # a link in an answer doesn't tell the site where it came from
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class Hub:
    """Everything the session said, for every open page: numbered, the newest KEEP kept, so a page that reconnects gets what it missed."""

    def __init__(self, keep: int = KEEP):
        self.keep, self.events, self.last = keep, [], 0
        self.changed = threading.Condition()

    def publish(self, event: dict) -> None:
        data = json.dumps(event, ensure_ascii=False, default=str)       # one line: JSON escapes newlines
        with self.changed:
            self.last += 1
            self.events.append((self.last, data))
            del self.events[:-self.keep]
            self.changed.notify_all()

    def after(self, last: int, timeout: float) -> list[tuple[int, str]]:
        """Events numbered after `last`, waiting up to `timeout` seconds for one."""
        with self.changed:
            if last > self.last:                 # from a page that saw another server: start again
                last = 0
            self.changed.wait_for(lambda: self.last > last, timeout)
            return [(i, e) for i, e in self.events if i > last]


def call_json(call) -> dict:
    return {"id": call.id, "name": call.name, "args": call.arguments}


def result_json(call_id: str, name: str, text: str) -> dict:
    return {"type": "tool_result", "id": call_id, "name": name, "text": text[:RESULT_CHARS], "chars": len(text),
            "error": text.startswith("Error")}


RENDER_EVERY = 0.2   # seconds between rendered streams of the reply (at most ~5 a second)

NOTES = {                  # events the page shows as one line
    "compacting": lambda n: f"the window is nearly full: summarising {n} older messages",
    "compact": lambda c: f"summarised {c.removed} messages (~{c.before:,} -> ~{c.after:,} tokens)"
    + (f"; the summary may have lost detail: {c.why}" if c.degraded else ""),
    "compact_failed": lambda why: f"couldn't summarise: {why}",
    "rolling": describe_roll,
    "microcompact": lambda m: f"cleared {len(m.cleared)} tool results" + (" from earlier requests" if m.earlier_requests else "") + f" (~{m.saved:,} tokens)",
    "nudge": lambda note: f"{note_line(note)} — asking the agent to carry on",
    "not_run": lambda line: line,
    "notice": lambda text: text,
    "proof": lambda d: f"proof {d[1]}: {d[0]}" + (f" ({d[2]})" if d[2] else ""),
    "specialist": lambda d: f"{d[0]}, step {d[1]}, call {d[2]}: {d[3]}",
    "saving_code": lambda call: SAVING.format(name=call.arguments["path"]),
    "recovered_call": lambda call: RECOVERED.format(name=call.name),
    "subagent_approval": lambda d: ("✓ " if d[0] else "✗ ") + d[1],
    "interrupted": lambda _: "stopped part-way: kept the calls that ran, files may be changed",
    "limit": lambda why: f"stopped: {why}",
    "redacted": lambda d: f"hid {', '.join(d[1])} in the result of {d[0].name}",
}


def parts_json(b) -> dict:
    """Where the context tokens go, as the page's segmented bar draws them (raw estimates: the page scales them to the total)."""
    return {"system": b.system, "tools": b.tools, "user": b.user, "assistant": b.assistant, "results": sum(b.results.values())}


def event_json(kind: str, data) -> dict | None:
    """An agent event as JSON for the page, or None for one the page doesn't need (docs/reference/events.md)."""
    if kind in ("text_delta", "thinking_delta"):
        return {"type": kind, "text": data}
    if kind == "tool_call":
        return {"type": kind} | call_json(data)
    if kind == "tool_result":
        return result_json(data[0].id, data[0].name, data[1])
    if kind in NOT_RUN:
        call, reason = (data, "you said no") if kind == "tool_denied" else data
        return {"type": kind, "id": call.id, "reason": reason}
    if kind == "model_call":
        return {"type": kind}
    if kind == "progress":                       # "step 3 of 10 · 412 tokens": at most once a second (session.on_event)
        return {"type": kind, "text": data}
    if kind == "model_reply":
        u = data.usage
        return {"type": kind, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens, "speed": u.speed(),
                "tok_s": round(u.output_tokens / u.output_seconds, 1) if u.output_seconds > 0 else None}
    if kind == "context":
        return {"type": kind, "tokens": data.estimated, "window": data.window, "level": data.level, "parts": parts_json(data.breakdown)}
    if kind == "todos":
        return {"type": kind, "items": data}
    if kind == "task":
        return {"type": kind, "id": data[1].id, "command": data[1].command, "text": data[1].describe()}
    if kind == "subagent":
        name, what, info = data
        return {"type": kind, "name": name, "what": what, "info": call_json(info) if what == "tool_call" else info}
    if kind == "rolled_back":
        return {"type": kind}
    if kind == "advisor":                # "no_change" is not shown: only a correction is
        return None if data == "no_change" else {"type": "note", "text": f"advisor: {data}", "warn": True}
    if kind == "fix_proof":
        return {"type": kind, "command": data[0], "proved": data[1] == "proved", "why": data[2]}
    if kind in NOTES:
        return {"type": "note", "text": NOTES[kind](data), "warn": kind == "not_run" or bool(getattr(data, "degraded", False))}
    return None


NOTE = "[Note from the harness: "


def user_event(content: str) -> dict:
    """A user-role message as the page shows it: the user's own words, or (only a harness note) a note line, never a request. The notes
    the agent adds are `[Note...]\n\nTEXT` and `TEXT\n\n[Note...]` (agent.py _run); a note may hold newlines and "]", so when
    the shape is unclear the whole text is shown rather than hiding the user's words."""
    text = content
    if text.startswith(NOTE):
        if "]\n\n" not in text:
            return {"type": "note", "text": note_line(content), "warn": False} if text.endswith("]") else {"type": "user", "text": content}
        text = text.split("]\n\n", 1)[1]
    if "\n\n" + NOTE in text and text.endswith("]"):
        text = text.split("\n\n" + NOTE, 1)[0]
    if text.strip():
        return {"type": "user", "text": text}
    return {"type": "note", "text": note_line(content), "warn": False}


def transcript(messages, not_run=(), verdicts=()) -> list[dict]:
    """The conversation so far, as the same events the page gets live, so one renderer draws both. `not_run`: ids of calls that were refused or denied.
    `verdicts`: (answer message, whether its fix was proved), matched by identity, never by text: another "Done." must not look proved."""
    out = []
    for m in messages[1:]:                      # not the system prompt
        if m.role == "user":
            out.append(user_event(m.content) if NOTE in m.content else {"type": "user", "text": m.content})
        elif m.role == "assistant":
            if m.content:
                out += [event_json("fix_proof", v) for answer, v in verdicts if answer is m]          # before the answer, as it is live
                out.append({"type": "answer", "text": m.content, "markdown": render_math(m.content)} | ({"interim": True} if m.tool_calls else {}))
            out += [{"type": "tool_call"} | call_json(c) for c in m.tool_calls]
        elif m.role == "tool":
            out.append(result_json(m.tool_call_id, m.tool_name, unfenced(m.content)) | ({"not_run": True} if m.tool_call_id in not_run else {}))
    return out


def folder_json(ws: Workspace, path: str) -> dict:
    """One folder for the explorer: what the agent's list_dir would see (the jail, without the folders it skips)."""
    folder = ws.path(path or ".")
    if not folder.is_dir():
        raise FileNotFoundError(f"'{path}' is not a folder")
    entries = []
    for p in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))[:FOLDER_ENTRIES]:
        if not (p.is_dir() and p.name in IGNORED_DIRS) and not ws.leads_outside(p):
            entries.append({"name": p.name, "path": ws.display(p), "dir": p.is_dir()})
    return {"path": ws.display(folder), "entries": entries}


def find_json(ws: Workspace, query: str) -> dict:
    """The explorer's search: files whose path holds every word of `query` (any case). walk_files is the walker of glob and grep: it skips
    IGNORED_DIRS and .gitignore'd files and never enters or returns a link that leads outside the workspace. ponytail: stops after
    FIND_VISITED files, so a huge project may miss a late match; `truncated` says so."""
    words = query.lower().split()[:8]
    found, seen = [], 0
    if words:
        for p in walk_files(ws.root, ws):
            seen += 1
            rel = ws.display(p)
            if all(w in rel.lower() for w in words):
                found.append({"name": p.name, "path": rel})
                if len(found) > FIND_RESULTS:
                    break
            if seen >= FIND_VISITED:
                return {"results": found[:FIND_RESULTS], "truncated": True}
    return {"results": found[:FIND_RESULTS], "truncated": len(found) > FIND_RESULTS}


def machine_json(ws: Workspace) -> dict:
    from opengo.tui import hud  # here, not at the top: hud pulls in rich, and nvidia-smi can take a second
    gpu = hud.gpu_stats()
    return {"gpu": {"load": gpu[0], "used": gpu[1], "total": gpu[2]} if gpu else None, "branch": git_branch(ws.root)}


def file_json(ws: Workspace, path: str) -> dict:
    """A text file for the viewer: through the jail, the start of a big one, secrets hidden (the page may be on a shared screen)."""
    p = ws.path(path)
    if not p.is_file():
        raise FileNotFoundError(f"'{path}' is not a file")
    with p.open("rb") as f:
        data = f.read(FILE_BYTES + 1)
    if b"\0" in data[:8000]:
        return {"path": ws.display(p), "binary": True}
    return {"path": ws.display(p), "text": redacted(data[:FILE_BYTES].decode("utf-8", "replace"), is_code(p)), "truncated": len(data) > FILE_BYTES}


class Question:
    """What the agent waits for (Lesson 55): shown in every open page, answered by the first one that answers."""

    def __init__(self, payload: dict, default):
        self.payload, self.default, self.answer = payload, default, default
        self.done = threading.Event()


def check_answer(payload: dict, answer) -> str | None:
    """Why `answer` can't answer this question, or None. The page is trusted no more than its form fields."""
    kind = payload["kind"]
    if kind == "approval":
        allowed = {"yes", "no"} | ({"always"} if payload["always"] else set())
        return None if answer in allowed else f"answer one of: {', '.join(sorted(allowed))}"
    if kind == "choice":
        return None if answer == "" or answer in payload["options"] else "answer one of the options"
    return None if isinstance(answer, str) and len(answer) <= ANSWER_CHARS else f"answer with text of at most {ANSWER_CHARS:,} characters"


class WebUI:
    """The Session's ui in the browser: every event and message becomes an event in the hub, and a question waits for a page."""

    def __init__(self, hub: Hub):
        self.hub = hub
        self.stop = threading.Event()      # /api/stop: the next event in the turn's thread raises KeyboardInterrupt
        self.turn: threading.Thread | None = None
        self.question: Question | None = None
        self.asked = 0
        self.lock = threading.Lock()
        self.text = ""                     # the reply streaming now, so its math can be rendered as it grows
        self.rendered_at = 0.0

    # --- questions (Lesson 55): the agent's thread waits; a page's POST /api/answer, or Stop, wakes it -------------------------
    def ask(self, payload: dict, default):
        with self.lock:
            self.asked += 1
            question = self.question = Question(payload | {"type": "question", "id": f"q{self.asked}"}, default)
        self.hub.publish(question.payload)
        if self.stop.is_set():                   # Stop came first: don't wait for an answer nobody will give
            self.cancel()
        question.done.wait()
        with self.lock:
            self.question = None
        said = question.answer
        shown = said if payload["kind"] != "text" else bool(said)    # typed text isn't repeated to every page
        extra = {}
        if isinstance(said, tuple):                          # ("no", reason): a refusal that says why (upgrade U11)
            shown, extra = said[0], {"reason": said[1]}
        self.hub.publish({"type": "answered", "id": question.payload["id"], "answer": shown} | extra)
        return said

    def reply(self, qid, answer, reason="") -> str | None:
        """A page's answer: None when it was taken, else why not. `reason` goes with a "no" to an approval."""
        with self.lock:
            question = self.question
            if question is None or question.payload["id"] != qid or question.done.is_set():
                return "that question isn't waiting (answered already, or stopped)"
            why = check_answer(question.payload, answer)
            if why is None:
                reason = reason.strip()[:REASON_CHARS] if isinstance(reason, str) else ""
                question.answer = ("no", reason) if answer == "no" and reason and question.payload["kind"] == "approval" else answer
                question.done.set()
            return why

    def cancel(self) -> None:
        """Stop: the waiting question gets its safe answer (no, or nothing)."""
        with self.lock:
            if self.question is not None and not self.question.done.is_set():
                self.question.answer = self.question.default
                self.question.done.set()

    def ask_choice(self, question: str, options: dict[str, str]) -> str:
        return self.ask({"kind": "choice", "question": question, "options": options}, "")

    def ask_text(self, question: str, default: str = "") -> str:
        """`default` fills the box: an edited plan starts as the plan (Lesson 58)."""
        return self.ask({"kind": "text", "question": question, "default": default}, "")

    def request(self, text: str) -> None:
        """A request the harness sends for you (carry out the approved plan, Lesson 58): drawn as your message."""
        self.hub.publish({"type": "user", "text": text})

    def show_plan(self, plan: str) -> None:
        self.hub.publish({"type": "plan", "text": plan, "markdown": render_math(plan)})

    def __call__(self, kind, data):
        if self.stop.is_set() and threading.current_thread() is self.turn:
            self.stop.clear()
            raise KeyboardInterrupt        # the agent's own cancel path rolls the turn back, as Esc does in the terminal
        if kind in ("model_reply", "interrupted", "rolled_back"):
            self.flush_text()                  # the reply ended (or was cut off): the page gets its final rendering
        event = event_json(kind, data)
        if event is not None:
            if kind == "text_delta":
                self.text += data
                if time.monotonic() - self.rendered_at >= RENDER_EVERY:        # throttled: render_math is O(n) per call
                    self.rendered_at = time.monotonic()
                    event |= {"markdown": render_math(self.text)}
            self.hub.publish(event)

    def flush_text(self) -> None:
        """Send the rendered text of the reply so far, once, when the reply is over (Lesson 25b)."""
        if self.text:
            self.hub.publish({"type": "rendered", "markdown": render_math(self.text)})
            self.text = ""
        self.rendered_at = 0.0

    def say(self, kind: str, text: str) -> None:
        self.hub.publish({"type": kind, "text": text})

    def info(self, text):
        self.say("info", text)

    def warn(self, text):
        self.say("warn", text)

    def error(self, text):
        self.flush_text()
        self.say("error", redacted(text))        # a server's error can echo what was sent, a key included

    def usage_line(self, text):
        self.say("usage", text)

    def banner(self, title, details):
        self.say("info", f"{title} · {details}")

    def answer(self, text):
        self.hub.publish({"type": "answer", "text": text, "markdown": render_math(text)})

    def retry(self, notice):
        self.warn(f"{notice.error}: " + ("switching to the fallback model" if notice.fallback else
                                         f"retrying in {notice.delay:.1f} s (retry {notice.attempt})"))


class WebApprover:
    """Asks the page about a call the permissions sent to "ask" (Lesson 55): the terminal's question, with the diff, the command, the
    reason and the risks. yes, no, or always (when the permissions offer a rule to remember)."""

    def __init__(self, ui: WebUI):
        self.ui = ui

    def __call__(self, call, tool, decision=None) -> bool | str | tuple[str, str]:
        try:
            preview = tool.preview(**call.arguments) if tool.preview else ""
        except Exception as e:                      # a preview that fails mustn't stop the question
            preview = f"(no preview: {e})"
        answer = self.ui.ask({"kind": "approval", "call_id": call.id, "tool": tool.name, "args": call.arguments,
                              "preview": preview[:PREVIEW_CHARS], "destructive": tool.is_destructive(call.arguments),
                              "reason": decision.reason if decision and decision.reason != CHANGES else "",
                              "notes": list(decision.notes) if decision else [], "always": always_label(decision)}, "no")
        return answer if isinstance(answer, tuple) else {"yes": True, "always": "always"}.get(answer, False)


def build_session(workspace: Path, flags: dict, ui: WebUI, fresh: bool = False) -> tuple[Session, object]:
    """What `harness` does at start, for one project and the command line's settings, with the page as the interface (Lesson 56:
    also when the page opens another project or connects another model)."""
    _, env_warnings = load_dotenv(workspace)                    # never overrides a variable that is already set
    settings, warnings = load_settings(workspace, flags)        # ConfigError: the caller keeps what it had
    ws = Workspace(workspace, extra_dirs=[workspace / Path(d).expanduser() for d in settings.additional_directories])
    commands = load_commands(workspace)
    styles, style_warnings = load_styles(workspace)
    for warning in env_warnings + warnings + commands.warnings + style_warnings:
        ui.warn(f"warning: {warning}")
    session = Session(settings, ws, ui, WebApprover(ui), styles, interface="web", fresh=fresh)
    session.commands = commands
    ui.banner("OpenGo", f"{settings.provider} · {session.provider.model} · {ws.root}")
    announce(session)
    return session, commands


def ollama_models(base_url: str | None) -> list[str]:
    """The models the Ollama server has, for the settings' list; [] when it doesn't answer."""
    try:
        r = httpx.get(f"{(base_url or 'http://localhost:11434').rstrip('/')}/api/tags", timeout=2)
        return sorted(m["name"] for m in r.json().get("models", []))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return []


class WebApp:
    """What the server runs: one session, the hub its events go to, and the request in progress."""

    def __init__(self, session: Session, commands, flags: dict | None = None):
        self.session, self.commands, self.ui = session, commands, session.ui
        self.flags = dict(flags or {})           # the command line's settings: kept when the page opens another project or model (Lesson 56)
        self.lock = threading.Lock()
        self.keys = SimpleNamespace(watching=nullcontext)      # run_turn's keyboard watcher: the browser has a Stop button instead
        self.notes: list[dict] = []          # what was said before any page was open (the banner, warnings): shown first on every page
        # Messages typed while a run works (upgrade U12). ponytail: web only; the terminal keeps its type-ahead.
        self.queue: list[str] = []
        self.stopped = False                 # Stop was pressed during this run: its queue waits for you instead of starting
        self.ending = False                  # the run is past its last look at the queue: a send now starts its own run, never joins the queue

    @property
    def busy(self) -> bool:
        turn = self.ui.turn      # a thread made but not yet started (start_run's gap) has no ident and is_alive() is False: still busy
        return turn is not None and (turn.is_alive() or turn.ident is None) and not self.ending

    def start_run(self, text: str, action=None) -> None:
        """Start the worker thread. The caller holds self.lock and has checked nobody is running."""
        self.ui.stop.clear()
        self.stopped = self.ending = False
        self.ui.turn = threading.Thread(target=self.run, args=(text, action), name="harness-turn", daemon=True)
        self.ui.turn.start()

    def send(self, text: str, action=None) -> bool:
        """Start a request, a command, or `action` (Lesson 56) on a worker thread. False while one is running."""
        with self.lock:
            if self.busy:
                return False
            self.start_run(text, action)
            return True

    def submit(self, text: str) -> str:
        """/api/send: "started", or while a run works: "queued" (plain text), "full", or "busy" (a /command is never queued)."""
        with self.lock:
            if not self.busy:
                self.start_run(text)
                return "started"
            if text.split(maxsplit=1)[0].lower() == "/btw":      # the one command that may run now: it takes no lock and changes nothing
                threading.Thread(target=self.side, args=(text,), name="harness-btw", daemon=True).start()
                return "started"
            if text.startswith("/"):
                return "busy"
            if len(self.queue) >= MAX_QUEUE:
                return "full"
            self.queue.append(text)
            self.publish_queue()
            return "queued"

    def side(self, text: str) -> None:
        """/btw typed while a request runs: shown and answered on its own thread, with no busy flag and no lock."""
        self.ui.hub.publish({"type": "user", "text": text})
        try:
            command, rest = self.commands.parse(text)
            self.ui.info(command.run(self.session, rest))
        except Exception as e:                     # (ProviderError is already text inside /btw)
            self.ui.error(f"{type(e).__name__}: {e}")

    def unqueue(self, index) -> bool:
        with self.lock:
            if type(index) is not int or not 0 <= index < len(self.queue):
                return False
            del self.queue[index]
            self.publish_queue()
            return True

    def publish_queue(self) -> None:
        self.ui.hub.publish({"type": "queue", "items": list(self.queue)})

    def start_next(self) -> None:
        """The end of a run: start the first queued message, unless you pressed Stop (then you decide what happens to the queue).
        This thread is still alive, so send()'s busy check would refuse; instead the check and the hand-over happen under one lock,
        and `ending` tells a send that arrives after it that nobody is running. A send before it joined the queue, which is read here."""
        with self.lock:
            if self.queue and not self.stopped:
                text = self.queue.pop(0)
                self.publish_queue()
                self.start_run(text)
            else:
                self.ending = True

    def shape(self) -> tuple:
        """Which conversation this is: another session, another list (/reset, /resume), or a shorter one (/rewind, /compact) means redraw."""
        return id(self.session), id(self.session.agent.messages), len(self.session.agent.messages)

    def run(self, text: str, action=None) -> None:
        hub = self.ui.hub
        if action is None:
            hub.publish({"type": "user", "text": " ".join(text.split()[:2]) if text.lstrip().startswith("/key") else text})   # a key typed after /key by mistake isn't repeated
        else:
            self.ui.info(text)
        hub.publish({"type": "busy", "busy": True})
        before = self.shape()
        try:
            if action is not None:
                with self.session.exclusive():       # a command or a project switch uses the model too (scale S4)
                    action()
            else:
                self.session.announce_tasks()          # background tasks that ended since the last request (Lesson 48)
                if not handle_line(self.session, self.keys, self.commands, text):
                    self.ui.info("/bye ends a terminal session; here, close the tab (Ctrl+C in the server's terminal stops the server)")
        except KeyboardInterrupt:
            self.ui.error("stopped")
            self.session.stop_steps("was stopped at")           # the plan ends with the request, and "accept file edits" with it (run_turn does this too: this is the backstop)
        except (ConfigError, ProviderError) as e:
            self.ui.error(str(e))
        except Exception as e:                     # a bug in one request mustn't take the server down
            self.ui.error(f"{type(e).__name__}: {e}")
        finally:
            self.ui.stop.clear()
            after = self.shape()
            if after[:2] != before[:2] or after[2] < before[2]:
                hub.publish({"type": "conversation"})       # the pages draw it again from /api/state
            hub.publish({"type": "busy", "busy": False, "status": self.status(busy=False)})   # this thread is still alive
            self.start_next()                                                                          # (upgrade U12)

    # --- projects, models and chats (Lesson 56) -------------------------------------------------------------------------------
    def replace(self, workspace: Path, overrides: dict, resume: str | None = None) -> None:
        """A new session for `workspace` with these settings; the old one closes only once the new one works."""
        first = self.ui.hub.last
        session, commands = build_session(workspace, self.flags | overrides, self.ui, self.session.fresh)
        self.session.close()
        self.session, self.commands = session, commands
        self.flags |= overrides
        self.notes = [e for i, data in self.ui.hub.events if i > first and (e := json.loads(data))["type"] in ("info", "warn")]
        try:
            info = session.store.find(resume) if resume and session.store is not None else None
        except ChatLocked as e:                                  # scale S5: open in another terminal
            self.ui.warn(f"{e}; this one stays as it is")
            info = None
        if info is not None:
            self.ui.info(resume_text(session, info))

    def open_project(self, path: str) -> str | None:
        """Switch to a project used before. Only those: the page can't point the agent at any folder it names."""
        known = {p["path"] for p in ChatStore.projects(config.USER_DIR)}
        if not isinstance(path, str) or path not in known or not Path(path).is_dir():
            return "that isn't a project you have used here; start one with opengo --web --workspace FOLDER"
        ok = self.send(f"opening the project {path} ...", lambda: self.replace(Path(path), {}))
        return None if ok else "a request is running"

    def connect(self, provider, model, base_url, confirm=None) -> str | dict | None:
        """Another provider or model; the chat carries on (Session.switch_provider). A key is sent only to the provider's own server, this
        computer, or a host you confirmed: for any other, {"confirm": host} comes back and the page asks, then sends `confirm` with that host."""
        if provider not in PROVIDERS:
            return f"choose a provider from: {', '.join(PROVIDERS)}"
        if not isinstance(model, str) or len(model) > 200 or not isinstance(base_url, str) or len(base_url) > 300:
            return "the model and the address must be short text"
        if base_url and not base_url.startswith(("http://", "https://")):
            return "the address must start with http:// or https://"
        if not model.strip() and provider != self.session.settings.provider and provider not in DEFAULT_MODELS:
            return f"{provider} has no default model: type one in the model field"       # before anything changes
        overrides = {"provider": provider, "model": model.strip() or None, "base_url": base_url.strip() or None}
        var = key_var(provider)
        host = key_host(provider, overrides["base_url"]) if var and os.environ.get(var) else None
        if host and host not in self.session.key_hosts.get(provider, ()) and confirm != host:
            return {"confirm": host}
        ok = self.send(f"connecting to {provider} · {model.strip() or 'its default model'} ...",
                       lambda: self.switch(overrides, host if confirm == host else None))
        return None if ok else "a request is running"

    def switch(self, overrides: dict, confirmed_host: str | None) -> None:
        provider = overrides["provider"]
        if confirmed_host:
            self.session.key_hosts.setdefault(provider, set()).add(confirmed_host)
        self.ui.info(self.session.switch_provider(provider, overrides["model"], overrides["base_url"]))
        self.flags |= overrides                                    # a project opened later keeps it (Lesson 56)

    def set_key(self, provider, key) -> tuple[dict, int]:
        """/api/key: save a provider's key in ~/.harness/.env. The answer never holds the key, and neither does anything logged or said."""
        var = key_var(provider) if isinstance(provider, str) else None
        if not var or not isinstance(key, str):
            return {"error": "choose a provider that has an API key, and send the key as text"}, 400
        with self.lock:
            if self.busy:
                return {"error": "a request is running"}, 409
            try:
                save_key(var, key)
            except ValueError as e:                              # (the message never repeats the value)
                return {"error": str(e)}, 400
            self.session.audit("key_set", provider=provider)
            if provider == self.session.settings.provider:         # the running provider holds the old key
                try:
                    with self.session.exclusive():
                        self.session.provider.inner = self.session.make_provider(self.session.provider.model, main=True)
                except ProviderError as e:
                    return {"provider": provider, "key_set": True, "error": f"saved, but the running provider couldn't use it: {e}"}, 400
        return {"provider": provider, "key_set": True}, 200

    def models_json(self, provider: str) -> dict:
        s = self.session
        try:
            return {"models": list_models(provider, s.settings.base_url if provider == s.settings.provider else None, s.key_hosts.get(provider, ()))}
        except ProviderError as e:
            return {"models": [], "error": str(e)}

    def chats_json(self) -> dict:
        s = self.session
        return {"current": s.chat.id if s.chat else None, "saving": s.store is not None, "workspace": str(s.ws.root),
                "chats": [{"id": i.id, "title": i.title or "(no title)", "age": i.age(), "messages": i.messages, "model": i.model}
                          for i in s.chats()[:100]],
                "projects": [{"path": p["path"], "name": p.get("name", ""), "current": Path(p["path"]) == s.ws.root}
                             for p in ChatStore.projects(config.USER_DIR)[:50]]}

    def journal_json(self) -> dict:
        s = self.session
        doc = s.journal.read()
        return {"mode": s.settings.journal, "active": s.journal_active(), "exists": doc is not None,
                "updated": doc.updated if doc else None, "by": doc.updated_by if doc else None,
                "tainted": doc.tainted if doc else False, "body": redacted(doc.body) if doc else ""}

    def settings_json(self) -> dict:
        s = self.session
        return {"provider": s.settings.provider, "model": s.provider.model, "base_url": s.settings.base_url or "",
                "providers": [{"name": p, "key": key_var(p), "key_set": bool(key_var(p) and os.environ.get(key_var(p))),
                               "source": key_source(key_var(p)) if key_var(p) else "", "default": DEFAULT_MODELS.get(p, "")} for p in PROVIDERS],
                "models": ollama_models(s.settings.base_url) if s.settings.provider == "ollama" else [],
                "styles": list(s.styles), "style": s.style.name, "context_window": s.context.window, "window_reason": s.window_reason, "window_setting": s.settings.context_window,
                "config": describe(s.settings), "plugins": plugins.as_json(config.USER_DIR)}      # Lesson 61

    def stop(self) -> bool:
        if not self.busy:
            return False
        self.stopped = True
        self.ui.stop.set()       # ponytail: noticed at the next event, so a long shell command finishes first; a thread can't be killed safely
        self.ui.cancel()         # a question waiting for you is answered no
        return True

    def status(self, busy: bool | None = None) -> dict:
        """The status line's facts, plus the context's parts and the modes' meanings. `busy` for the end of a run, when this thread still lives."""
        s = self.session
        parts = parts_json(s.context.check(s.agent.messages, s.agent.tools.schemas()).breakdown)
        return s.status() | {"busy": self.busy if busy is None else busy, "parts": parts, "mode_help": MODE_HELP}

    def state(self) -> dict:
        last = self.ui.hub.last                     # read first: an event after this is in the stream, not lost
        s = self.session
        tasks = [{"id": t.id, "command": t.command, "text": t.describe(), "running": t.running}
                 for t in (s.tasks.tasks.values() if s.tasks else [])]
        return {"status": self.status(), "messages": self.notes + transcript(list(s.agent.messages), s.not_run, s.verdicts), "last_event": last,
                "todos": s.todos.as_data(), "tasks": tasks, "queue": list(self.queue), "question": self.ui.question.payload if self.ui.question else None,
                "trust": trust_question(s),
                "chat": {"id": s.chat.id, "title": s.chat.title} if s.chat else None}


class Server(ThreadingHTTPServer):
    daemon_threads = True            # an open event stream doesn't keep the process alive
    allow_reuse_address = os.name != "nt"     # on Windows SO_REUSEADDR lets a second server bind the same port (measured)

    def server_bind(self):
        if os.name == "nt":                  # ... and this stops anything else binding ours
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, app: WebApp, port: int):
        super().__init__(("127.0.0.1", port), Handler)      # this computer only
        self.app, self.key, self.closing = app, secrets.token_urlsafe(24), False
        port = self.server_port
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}          # what a browser says in Origin on our own page's POSTs
        self.cookie = f"harness_key_{port}"                   # cookies don't separate ports: two servers mustn't share one
        self.url = f"http://127.0.0.1:{port}/?key={self.key}"


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "harness"

    def log_message(self, format, *args):           # quiet: the terminal is for the server's address and errors
        pass

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():   # on every answer, the page and the API alike (Lesson 57)
            self.send_header(name, value)
        super().end_headers()

    # --- who may ask ---------------------------------------------------------------------------------
    def allowed(self, url) -> bool:
        """The Host must be this server (a web page can make a name resolve to 127.0.0.1: DNS rebinding), and the request must
        carry the key: as the cookie, or in the address on the first visit, which swaps it for the cookie."""
        if self.headers.get("Host") not in self.server.hosts:
            self.reply(403, "text/plain; charset=utf-8", b"wrong Host: open the address the server printed")
            return False
        given = parse_qs(url.query).get("key", [""])[0]
        if url.path == "/" and given and secrets.compare_digest(given, self.server.key):
            self.send_response(303)                    # the key leaves the address bar and the history
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"{self.server.cookie}={self.server.key}; HttpOnly; SameSite=Strict; Path=/")
            self.end_headers()
            return False
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get(self.server.cookie)
        if cookie is None or not secrets.compare_digest(cookie.value, self.server.key):
            self.reply(401, "text/plain; charset=utf-8",
                       b"This page needs the key: open the address the server printed in its terminal (it ends with ?key=...).")
            return False
        return True

    # --- answers -------------------------------------------------------------------------------------
    def reply(self, code: int, kind: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, code: int = 200) -> None:
        self.reply(code, "application/json", json.dumps(data, ensure_ascii=False, default=str).encode())

    def do_GET(self):
        url = urlparse(self.path)
        if not self.allowed(url):
            return
        if url.path == "/":
            return self.static("index.html")
        if url.path.startswith("/static/"):
            return self.static(url.path[len("/static/"):])
        if url.path == "/api/state":
            return self.json(self.server.app.state())
        if url.path == "/events":
            return self.events(url)
        if url.path == "/api/commands":           # the / menu of the message box
            from opengo.tui.prompt import command_rows
            registry = self.server.app.commands
            return self.json({"commands": [{"name": n, "about": about, "also": also, "takes": registry.commands[n[1:]].argument_hint} for n, about, also in command_rows(registry)]})
        if url.path in ("/api/chats", "/api/journal", "/api/settings"):
            app = self.server.app
            try:
                return self.json({"/api/chats": app.chats_json, "/api/journal": app.journal_json, "/api/settings": app.settings_json}[url.path]())
            except ConfigError as e:                          # a damaged file of yours: the message, not a broken page
                return self.json({"error": str(e)}, 500)
        if url.path == "/api/models":
            return self.json(self.server.app.models_json(parse_qs(url.query).get("provider", [""])[0][:40]))
        if url.path == "/api/machine":
            return self.json(machine_json(self.server.app.session.ws))
        if url.path == "/api/find":
            return self.json(find_json(self.server.app.session.ws, parse_qs(url.query).get("q", [""])[0][:200]))
        if url.path in ("/api/files", "/api/file"):
            path = parse_qs(url.query).get("path", [""])[0]
            try:
                return self.json((folder_json if url.path == "/api/files" else file_json)(self.server.app.session.ws, path))
            except PermissionError as e:                  # outside the workspace (OutsideWorkspace), or the system said no
                return self.json({"error": str(e)}, 403)
            except OSError as e:
                return self.json({"error": str(e)}, 404)
        self.reply(404, "text/plain", b"not found")

    def do_POST(self):
        url = urlparse(self.path)
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            return self.json({"error": f"the body must be at most {MAX_BODY:,} bytes"}, 413)      # closed with it unread
        raw = self.rfile.read(size)    # read before any refusal: a socket closed with unread data resets, and the client sees no answer (Windows)
        if not self.allowed(url):
            return
        # SameSite=Strict already keeps the cookie off other sites' requests; these two hold for a browser that ignores it (Lesson 57)
        if self.headers.get("Origin") not in (None, *self.server.origins):
            return self.json({"error": "requests must come from this server's own page"}, 403)
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self.json({"error": "send JSON (Content-Type: application/json)"}, 415)     # an HTML form can't
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self.json({"error": "send a JSON object"}, 400)
        app = self.server.app
        if url.path == "/api/send":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                return self.json({"error": "nothing to send"}, 400)
            done = app.submit(text.strip())
            if done == "queued":
                return self.json({"ok": True, "queued": len(app.queue)})
            return self.json({"ok": True} if done == "started" else
                             {"error": "the queue is full" if done == "full" else "a request is running"}, 200 if done == "started" else 409)
        if url.path == "/api/unqueue":
            return self.json({"ok": True}) if app.unqueue(body.get("index")) else self.json({"error": "nothing queued there"}, 400)
        if url.path == "/api/stop":
            return self.json({"stopping": app.stop()})
        if url.path in ("/api/project", "/api/connect"):
            why = (app.open_project(body.get("path")) if url.path == "/api/project" else
                   app.connect(body.get("provider"), body.get("model", ""), body.get("base_url", ""), body.get("confirm_host")))
            if isinstance(why, dict):
                return self.json(why)                      # {"confirm": host}: the page asks, then sends it back
            return self.json({"ok": True}) if why is None else self.json({"error": why}, 409 if "running" in why else 400)
        if url.path == "/api/key":                  # the same Host, token, Origin and JSON checks as every POST; the body is never logged or echoed
            data, code = app.set_key(body.get("provider"), body.get("key"))
            return self.json(data, code)
        if url.path == "/api/trust":              # the once-per-folder question; the same token, Origin and JSON checks as every POST
            if not isinstance(body.get("trust"), bool) or trust_question(app.session) is None:
                return self.json({"error": "send {\"trust\": true or false} while the folder's question is open"}, 400)
            if app.busy:
                return self.json({"error": "a request is running"}, 409)
            try:
                app.ui.info(apply_trust(app.session, body["trust"]))
            except ConfigError as e:                          # trusted-folders.json is damaged: nothing was written
                return self.json({"error": str(e)}, 500)
            return self.json({"ok": True})
        if url.path == "/api/answer":
            why = app.ui.reply(body.get("id"), body.get("answer"), body.get("reason", ""))
            return self.json({"ok": True}) if why is None else self.json({"error": why}, 409 if "waiting" in why else 400)
        self.reply(404, "text/plain", b"not found")

    def static(self, name: str) -> None:
        if name not in {p.name for p in STATIC.iterdir()}:      # a fixed list: no path in the name can reach another file
            return self.reply(404, "text/plain", b"not found")
        path = STATIC / name
        self.reply(200, TYPES.get(path.suffix, "application/octet-stream"), path.read_bytes())

    def events(self, url) -> None:
        """Server-Sent Events: `id: N` and `data: {json}` per event, until the page goes away."""
        try:
            last = int(self.headers.get("Last-Event-ID") or parse_qs(url.query).get("after", ["0"])[0])
        except ValueError:
            last = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        hub = self.server.app.ui.hub
        try:
            while not self.server.closing:
                batch = hub.after(last, PING)
                chunk = "".join(f"id: {i}\ndata: {data}\n\n" for i, data in batch) or ": ping\n\n"
                if batch:
                    last = batch[-1][0]
                self.wfile.write(chunk.encode())
                self.wfile.flush()
        except OSError:                                   # the page closed: BrokenPipe, ConnectionReset, ConnectionAborted
            pass


def start(session: Session, commands, port: int = DEFAULT_PORT, flags: dict | None = None) -> Server:
    """The server, listening but not yet serving (tests run serve_forever on a thread)."""
    return Server(WebApp(session, commands, flags), port)


def listen(session: Session, commands, port: int, flags: dict | None) -> Server:
    """`start`, except that the usual port, when another terminal has it, becomes any free one (scale S5). ponytail: `--web 8765` is
    the same as `--web`, so it falls back too; a port you chose any other way is an error when it is taken."""
    try:
        return start(session, commands, port, flags)
    except OSError:
        if port != DEFAULT_PORT:
            raise
        server = start(session, commands, 0, flags)
        print(f"port {DEFAULT_PORT} is in use (another terminal?); using {server.server_port} instead", flush=True)
        return server


def open_page(url: str) -> Path:
    """Open the page in the browser without putting its key on a command line, where other users of this computer can read it
    (a process list; /proc on Linux): the browser is given a private file that redirects to the address. Returns the file, which
    holds the key until the server stops and deletes it (Lesson 57)."""
    fd, name = tempfile.mkstemp(prefix="harness-open-", suffix=".html")       # readable by you only (0600 on POSIX)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={html.escape(url)}">'
                f'<a href="{html.escape(url)}">Open OpenGo</a>')
    webbrowser.open(Path(name).as_uri())
    return Path(name)


def serve(workspace: Path, flags: dict, port: int = DEFAULT_PORT, open_browser: bool = True, fresh: bool = False) -> None:
    """`opengo --web`: make the session with the browser as its interface and serve it until Ctrl+C."""
    ui = WebUI(Hub())
    session, commands = build_session(workspace, flags, ui, fresh)
    try:
        server = listen(session, commands, port, flags)
    except OSError as e:
        session.close()
        raise OSError(f"can't listen on port {port} ({e.strerror or e}): another program may be using it. Try --web 0 for a free port") from e
    server.app.notes = [json.loads(data) for _, data in ui.hub.events]
    print(f"OpenGo in your browser: {server.url}\n(only this computer can open it; Ctrl+C here stops the server)", flush=True)
    opener = open_page(server.url) if open_browser else None
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.closing = True
        server.server_close()
        if opener is not None:
            opener.unlink(missing_ok=True)
        session = server.app.session              # the page may have opened another project or model since
        session.close()
        if session.costs.models:
            print(f"session: {session.costs.summary()}")
