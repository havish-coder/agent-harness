"""Upgrade U10: headless mode, `harness -p PROMPT`. One request, no terminal, no one to ask; the answer on stdout.

The session is built exactly as the terminal builds it (settings, memory, hooks, permissions), but with no approver:
a call that needs a question is refused (agent.NO_APPROVER), so only --mode accept-edits, --yes or an allow rule lets
a change through. The request goes through cli.handle_line, so a slash command works as the prompt too.
"""
import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace

from harness.fixproof import line as fix_line
from harness.providers.base import ProviderError


class HeadlessUI:
    """The session's `ui` with nothing drawn. text and json print nothing as it goes; stream-json prints each event as a line.
    No ask_choice/ask_text: the agent's ask_user tool isn't offered (Session.can_ask)."""

    def __init__(self, fmt: str = "text"):
        self.fmt = fmt
        self.answer_text: str | None = None
        self.notes: list[str] = []         # what a slash command printed: the result when no model answered
        self.errors: list[str] = []
        self.steps = 0                     # model calls

    def __call__(self, kind, data):
        if kind == "model_reply":
            self.steps += 1
        elif kind == "not_run":
            print(data, file=sys.stderr)
        elif kind == "fix_proof":
            print(fix_line(data), file=sys.stderr)
        if self.fmt == "stream-json":
            # not at the top: the server imports cli, which imports this
            from harness.web.server import event_json
            event = event_json(kind, data)     # tool results are cut at 4,000 characters here, as for the web page
            if event is not None:
                emit(event)

    def answer(self, text):
        self.answer_text = text

    def info(self, text):
        self.notes.append(text)

    def warn(self, text):
        print(text, file=sys.stderr)

    def error(self, text):
        self.errors.append(text)
        print(f"error: {text}", file=sys.stderr)

    def retry(self, notice):
        what = "switching to the fallback model" if notice.fallback else f"trying again in {notice.delay:.0f} s"
        print(f"{notice.error}: {what}", file=sys.stderr)

    def usage_line(self, text):
        pass

    def banner(self, title, details):
        pass


def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, default=str), flush=True)      # one line each: JSON escapes newlines


def read_prompt(arg: str) -> str:
    return sys.stdin.read().strip() if arg == "-" else arg


def run_print(args, settings, ws, commands, styles, ui: HeadlessUI) -> int:
    """Run args.print as one request; print the result in args.output_format; return the exit code."""
    from harness.cli import handle_line  # not at the top: cli imports this module
    from harness.session import Session
    prompt = read_prompt(args.print)
    if not prompt:
        print("error: the prompt is empty", file=sys.stderr)
        return 1
    try:
        session = Session(settings, ws, ui, None, styles, interface="headless", fresh=args.fresh)
    except ProviderError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    session.commands = commands
    if getattr(args, "trust", False):
        from harness.commands import apply_trust
        apply_trust(session, True, save=False)
    try:
        handle_line(session, SimpleNamespace(watching=nullcontext), commands, prompt)
    except KeyboardInterrupt:
        session.agent.stop_reason = "cancelled"
    except Exception as e:                                  # a bug in one command shouldn't print a traceback into a script's output
        ui.error(f"{type(e).__name__}: {e}")
    stop = session.agent.stop_reason or ("error" if ui.errors else "completed")     # None: a slash command that never called the model
    usage, cost = session.agent.usage, session.costs.cost()
    result = ui.answer_text if ui.answer_text is not None else "\n".join(ui.notes)
    final = {"result": result, "stop_reason": stop, "steps": ui.steps,      # steps: model calls
             "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
             "cost_usd": None if cost is None else round(cost, 6),          # null: the model's price isn't known
             "chat_id": session.chat.id if session.chat is not None else None}
    session.close()
    if args.output_format == "stream-json":
        emit({"type": "result"} | final)
    elif args.output_format == "json":
        emit(final)
    else:
        print(result)
        if stop != "completed":
            print(f"stopped: {stop}", file=sys.stderr)
    return 130 if stop == "cancelled" else 0 if stop == "completed" else 1
