"""Lessons 07-21: the plain terminal interface: ANSI colours and print(), no extra libraries.

Used when output isn't a terminal (pipes, logs, tests), when `rich` isn't installed, or with
`--plain`. The rich interface (Lesson 22) implements the same three things: an event handler,
an approver and a few messages.
"""
import getpass
import os
import threading
from contextlib import nullcontext

from opengo.agent import RECOVERED, SAVING, note_line
from opengo.context.rolling import describe as describe_roll
from opengo.fixproof import line as fix_line
from opengo.security.permissions import CHANGES
from opengo.tui.latex import render_math

QUIET_AFTER = 10   # seconds without text before one "still writing" line is printed (no animation: this output may be a log)

DIM, CYAN, BOLD, YELLOW, GREEN, RESET = "\033[2m", "\033[36m", "\033[1m", "\033[33m", "\033[32m", "\033[0m"


def enable_ansi() -> None:
    if os.name == "nt":
        os.system("")  # makes old Windows consoles understand ANSI colour codes


class PlainUI:
    """Prints the agent's events as they happen, including streamed text."""
    pending_proof = ""      # whether the fix is proved (opengo/fixproof.py), printed after the answer too
    pending_warn = ""       # the harness's "not run" line, printed after the answer so a reprinted answer can't bury it

    def __init__(self):
        self.mid_line = False      # inside a streamed line that hasn't ended yet
        self.current = ""          # text streamed for the reply in progress
        self.last_streamed = ""    # text streamed for the last complete reply
        self.line = ""             # streamed text of the unfinished line: math is rendered per whole line (scale S1)
        self.block: list[str] = []  # finished lines of a $$ or \[ block that hasn't closed yet
        self.fenced = False        # inside a ``` code block, where text is left alone
        self.timer = None          # fires once if the stream goes quiet (a tool call's arguments aren't streamed)

    def quiet(self):
        self.end_line()
        print(f"{DIM}  (still writing… a tool call's arguments aren't shown until it's complete){RESET}", flush=True)

    def show_line(self, line: str, end: str):
        fence = line.lstrip().startswith("```")
        self.fenced ^= fence
        if fence or self.fenced:
            self.flush_block("\n")
            print(line, end=end, flush=True)
            return
        text = "\n".join([*self.block, line])
        if text.count("$$") % 2 or text.count("\\[") > text.count("\\]"):   # a display block is open: wait for its end (scale S1)
            self.block.append(line)
            return
        self.block = []
        print(render_math(text), end=end, flush=True)

    def flush_block(self, end: str):
        """Render what a still-open display block holds (an unclosed one renders to the end, Lesson 25b)."""
        if self.block:
            print(render_math("\n".join(self.block)), end=end, flush=True)
            self.block = []

    # --- events -----------------------------------------------------------------------------
    def end_line(self):
        if self.timer:                                  # every event that ends or interrupts a stream comes through here
            self.timer.cancel()
            self.timer = None
        if self.line:                                   # flush the remainder
            self.show_line(self.line, "")
            self.line, self.mid_line = "", True
        if self.block:
            self.flush_block("")
            self.mid_line = True
        if self.mid_line:
            print()
            self.mid_line = False

    def __call__(self, kind, data):
        if kind == "thinking_delta":
            if not self.mid_line:
                print(f"{DIM}  (thinking) ", end="")
            print(f"{DIM}{data}{RESET}", end="", flush=True)
            self.mid_line = True
        elif kind == "text_delta":
            if not self.current:
                self.end_line()
                print(f"\n{BOLD}agent>{RESET} ", end="")
            self.current += data
            *done, self.line = (self.line + data).split("\n")
            for line in done:
                self.show_line(line, "\n")
            self.mid_line = True
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(QUIET_AFTER, self.quiet)      # restarted by every delta
            self.timer.daemon = True
            self.timer.start()
        elif kind == "model_reply":
            self.end_line()
            self.fenced = False
            self.last_streamed, self.current = self.current, ""
        elif kind == "tool_call":
            self.end_line()
            args = ", ".join(f"{k}={v!r}" for k, v in data.arguments.items())
            print(f"{CYAN}  → {data.name}({args}){RESET}")
        elif kind == "tool_denied":
            print(f"{DIM}    (denied){RESET}")
        elif kind == "subagent_approval":
            self.end_line()
            print(f"{DIM}  {'✓' if data[0] else '✗'} {data[1]}{RESET}")
        elif kind == "compacting":
            self.end_line()
            print(f"{DIM}  (the window is nearly full: summarising {data} older messages ...){RESET}")
        elif kind == "compact":
            print(f"{DIM}  (summarised {data.removed} messages: ~{data.before:,} -> ~{data.after:,} tokens){RESET}")
            if data.degraded:
                print(f"{YELLOW}  (the summary may have lost detail: {data.why}){RESET}")
        elif kind == "compact_failed":
            print(f"{YELLOW}  (couldn't summarise: {data}){RESET}")
        elif kind == "task":
            _, t = data
            self.end_line()
            print(f"{DIM}  ⏹ background task {t.id} ended: {t.describe()}  [{t.command[:60]}]{RESET}")
        elif kind == "subagent":
            name, what, info = data
            self.end_line()
            if what == "start":
                print(f"{CYAN}  ↳ {name}: {info[:100]}{RESET}")
            elif what == "tool_call":
                args = ", ".join(f"{k}={v!r}" for k, v in info.arguments.items())
                print(f"{DIM}      · {name + ': ' if ' ' in name else ''}{info.name}({args[:80]}){RESET}")
            else:
                print(f"{DIM}  ↳ {name} finished: {info['calls']} tool calls, ~{info['tokens']:,} tokens, {info['seconds']:.0f} s{RESET}")
        elif kind == "nudge":
            self.end_line()
            print(f"{DIM}  ({note_line(data)} — asking the agent to carry on){RESET}")
        elif kind in ("recovered_call", "saving_code"):
            self.end_line()
            print(f"{DIM}  ({RECOVERED.format(name=data.name) if kind == 'recovered_call' else SAVING.format(name=data.arguments['path'])}){RESET}")
        elif kind == "advisor" and data != "no_change":
            self.end_line()
            print(f"{YELLOW}  advisor: {data.splitlines()[0]}{RESET}")
        elif kind == "not_run":
            self.pending_warn = "  " + data         # printed by answer(), after the answer: a reprinted answer must not bury it
        elif kind == "fix_proof":
            self.pending_proof = fix_line(data)
        elif kind == "proof":
            self.end_line()
            print(f"{DIM}  proof {data[1]}: {data[0]}" + (f" ({data[2]})" if data[2] else "") + RESET)
        elif kind == "specialist":
            self.end_line()
            print(f"{DIM}  {data[0]}, step {data[1]}, call {data[2]}: {data[3]}{RESET}")
        elif kind == "interrupted":
            self.end_line()
            print(f"{DIM}  (stopped part-way: kept the calls that ran, files may be changed){RESET}")
        elif kind == "rolling":
            print(f"{DIM}  ({describe_roll(data)}){RESET}")
        elif kind == "microcompact":
            self.end_line()
            why = "cleared {n} tool result{s} from earlier requests" if data.earlier_requests else "the window is filling: cleared {n} old result{s}"
            print(f"{DIM}  ({why.format(n=len(data.cleared), s='s' if len(data.cleared) != 1 else '')}, ~{data.saved:,} tokens){RESET}")
        elif kind == "tool_result":
            call, result = data
            preview = result if len(result) <= 300 or call.name == "todo_write" else result[:300] + " …"
            print(DIM + "    " + preview.replace("\n", "\n    ") + RESET)

    # --- messages from the app ----------------------------------------------------------------
    def answer(self, text: str):
        """Print the final answer, unless it was already streamed to the screen."""
        self.end_line()
        if text.strip() != self.last_streamed.strip():
            print(f"\n{BOLD}agent>{RESET} {text}")
        self.last_streamed = ""
        if self.pending_warn:
            self.warn(self.pending_warn)
            self.pending_warn = ""
        if self.pending_proof:
            print(f"{GREEN if self.pending_proof.startswith('✓') else YELLOW}  {self.pending_proof}{RESET}")
            self.pending_proof = ""

    def retry(self, notice):
        """Called by RetryingProvider before it waits and tries again."""
        self.end_line()
        if notice.fallback:
            print(f"{YELLOW}  ! {notice.error} — switching to the fallback model{RESET}")
        else:
            print(f"{YELLOW}  ! {notice.error} — retrying in {notice.delay:.1f} s (retry {notice.attempt}){RESET}")

    def info(self, text: str):
        print(f"{DIM}{text}{RESET}")

    def ask_choice(self, question: str, options: dict[str, str]) -> str:
        """Ask once; returns the key of the option chosen, or "" for Enter or the end of input."""
        labels = " / ".join(f"[{k}] {v}" for k, v in options.items())
        try:
            answer = input(f"{YELLOW}{question}\n  {labels}: {RESET}").strip().lower()
        except EOFError:
            return ""
        return answer[:1] if answer[:1] in options else ""

    def ask_text(self, question: str) -> str:
        """Ask for a line of text; "" for Enter or the end of input (Lessons 45, 46)."""
        self.end_line()
        try:
            return input(f"{YELLOW}{question} {RESET}").strip()
        except EOFError:
            return ""

    def ask_secret(self, question: str) -> str:
        """Ask for a secret (an API key) without showing it; "" for Enter or the end of input. Not kept anywhere."""
        self.end_line()
        try:
            return getpass.getpass(f"{question} ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""

    def show_plan(self, plan: str):
        """The plan the agent proposes, for the user to read before answering (Lesson 45)."""
        self.end_line()
        print(f"\n{BOLD}Proposed plan{RESET}")
        print("  " + plan.replace("\n", "\n  "))

    def warn(self, text: str):
        self.end_line()
        print(f"{YELLOW}{text}{RESET}")

    def error(self, text: str):
        self.end_line()
        print(f"error: {text}")

    def banner(self, title: str, details: str):
        print(f"{BOLD}{title}{RESET} · {details}")

    def usage_line(self, text: str):
        print(f"{DIM}  [{text}]{RESET}")

    def read_input(self, prompt: str = "you> ") -> str:
        return input(f"\n{BOLD}{prompt}{RESET}")


def always_label(decision) -> str | None:
    """What [a]lways would allow, in words, or None when "always" isn't offered (Lesson 29)."""
    rule = decision.remember if decision is not None else None
    if rule is None:
        return None
    return "this exact command" if rule.exact else f"every {rule.tool} call" if rule.pattern is None else str(rule)


class PlainApprover:
    """Asks the user about a call the permissions sent to "ask" (Lesson 29). Answers True, False,
    or "always": run it and add the decision's suggested rule for the rest of the session. Which
    calls get here, and what "always" remembers, is decided by opengo/security/permissions.py."""

    def __init__(self, ui: PlainUI | None = None):
        self.pause = nullcontext        # replaced by KeyWatcher.paused, so the prompt gets the keys

    def show(self, call, tool, reason: str | None = None, notes=()):
        warning = " (may destroy data)" if tool.is_destructive(call.arguments) else ""
        print(f"{YELLOW}  ? {tool.name} wants to run{warning}{RESET}")
        if reason and reason != CHANGES:
            print(f"{YELLOW}    asking because {reason}{RESET}")
        for note in notes:
            print(f"{YELLOW}    ! {note}{RESET}")
        if tool.preview:
            try:
                print(DIM + "    " + tool.preview(**call.arguments).replace("\n", "\n    ") + RESET)
            except Exception as e:
                print(f"{DIM}    (no preview: {e}){RESET}")

    def ask(self, always: str | None) -> str:
        options = "[y]es / [n]o, stop (n: why = no, do this instead)" + (f" / [a]lways allow {always} (this session)" if always else "")
        return input(f"{YELLOW}    allow? {options}: {RESET}")

    def __call__(self, call, tool, decision=None) -> bool | str | tuple[str, str]:
        always = always_label(decision)
        with self.pause():
            self.show(call, tool, decision.reason if decision else None, decision.notes if decision else ())
            while True:
                typed = self.ask(always).strip()
                answer = typed.lower()
                if answer in ("y", "yes"):
                    return True
                if answer in ("n", "no", ""):
                    return False
                if answer.startswith(("n:", "no:")):          # "n: use the test db": the model is told why (upgrade U11)
                    return "no", typed.split(":", 1)[1].strip()
                if always and answer in ("a", "always"):
                    return "always"
