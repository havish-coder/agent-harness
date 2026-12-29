"""Lesson 22: a richer terminal: Markdown answers rendered as they stream, highlighted diffs,
compact tool lines, and a spinner while the model is thinking.

Built on `rich` (an optional dependency, ADR 0002). Same interface as PlainUI, so the app
doesn't care which one it got.
"""
import time

from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.markup import escape
from rich.padding import Padding
from rich.panel import Panel
from rich.segment import Segment
from rich.syntax import Syntax
from rich.text import Text

from opengo.agent import RECOVERED, SAVING, note_line
from opengo.context.rolling import describe as describe_roll
from opengo.fixproof import line as fix_line
from opengo.security.permissions import CHANGES
from opengo.tools.base import EDIT_TOOLS
from opengo.tui.latex import render_math
from opengo.tui.plain import PlainApprover
from opengo.tui.theme import AGENT, BAR, HUD, RESULT

TOOL_RESULT_LINES = 4       # lines of a tool result shown under the call
RENDER_EVERY = 0.1          # seconds between re-renders of a streaming answer (scale S1)
SUBJECT = ("path", "command", "pattern", "url", "query", "task", "name", "question")
QUIET_AFTER = 3             # seconds without text before the "writing…" line appears


def short_args(arguments: dict, width: int = 70) -> str:
    """read_file(path='a.py') style, with long values cut so one call fits on one line."""
    parts = []
    for key, value in arguments.items():
        shown = repr(value)
        if len(shown) > 40:
            shown = shown[:37] + "…'"
        parts.append(f"{key}={shown}")
    text = ", ".join(parts)
    return text if len(text) <= width else text[: width - 1] + "…"


def subject(arguments: dict, width: int = 100) -> str:
    """What a call is about, for the board look: its path, its command ... without the name of the argument (the web page shows the same)."""
    if isinstance(arguments.get("todos"), list):
        done = sum(isinstance(t, dict) and t.get("status") == "completed" for t in arguments["todos"])
        return f"{done} of {len(arguments['todos'])} steps done"
    value = next((arguments[k] for k in SUBJECT if isinstance(arguments.get(k), str)), None)
    text = " ".join(value.split()) if value is not None else short_args(arguments, width)
    return text if len(text) <= width else text[: width - 1] + "…"


class Marked:
    """A renderable with a wood bar down its left side: it is your move."""

    def __init__(self, renderable, style: str):
        self.renderable, self.style = renderable, style

    def __rich_console__(self, console, options):
        for line in console.render_lines(self.renderable, options.update(width=options.max_width - 2), pad=False):
            yield Segment(BAR + " ", console.get_style(self.style))
            yield from line
            yield Segment.line()


class Tail:
    """The last lines of a renderable that fit the terminal: a live region taller than the screen
    re-prints itself into the scrollback on every refresh, so the stream shows only its tail.
    `quiet` is called on every refresh (10 per second) and returns a dim line shown under the tail, or ""."""

    def __init__(self, renderable, quiet=lambda: ""):
        self.renderable, self.quiet = renderable, quiet

    def __rich_console__(self, console, options):
        quiet = self.quiet()
        lines = console.render_lines(self.renderable, options, pad=False)
        for line in lines[-max(console.height - 2 - bool(quiet), 1):]:
            yield from line
            yield Segment.line()
        if quiet:
            yield Text(quiet, style="dim")


class RichUI:
    pending_proof = ""      # whether the fix is proved (opengo/fixproof.py), printed after the answer too
    pending_warn = ""       # the harness's "not run" line, printed after the answer so a reprinted answer can't bury it

    def __init__(self, console: Console | None = None, spinner: bool = True, clock=time.monotonic):
        self.console = console or Console(highlight=False)
        self.console.push_theme(HUD)         # named styles (hud.title ...); the classic look never asks for them
        self.hud = False                     # the board look: cli.py switches it on from the `theme` setting
        self.started = time.time()           # for the session clock
        self.speeds: list[float] = []        # tokens a second of each reply, for the status sparkline
        self.turn: tuple[int, int] | None = None   # tokens in and out of the last reply, for the status line
        self.spinner = spinner               # off for recordings and screenshots
        self.live: Live | None = None        # the answer being streamed, rendered as Markdown
        self.status = None                   # the "thinking" spinner
        self.current = ""
        self.last_streamed = ""
        self.thinking = False                # a thought is coming in now
        self.show_thinking = False           # Ctrl+O: print the thinking as it comes, instead of one line that counts the seconds
        self.thought, self.printed = "", 0   # the thought so far, and how much of it is on screen
        self.thought_at = 0.0
        self.kept: list[str] = []            # the thoughts of this request, for Ctrl+O at the prompt and /thinking
        self.last_render = 0.0
        self.clock = clock                   # a fake in tests
        self.last_text = 0.0                 # when the last text arrived
        self.progress = ""                   # "step 3 of 10 · 412 tokens", under the streaming answer

    @property
    def dim(self) -> str:
        return "hud.dim" if self.hud else "dim"

    def pick(self, hud, classic):
        return hud if self.hud else classic

    def lead(self):
        """The blank line before an answer."""
        self.console.print()

    def quiet(self) -> str:
        """Ollama sends a tool call's arguments only when complete: minutes of silence that look like a crash."""
        s = int(self.clock() - self.last_text)
        if s < QUIET_AFTER:
            return self.progress
        return f"writing… {f'{s // 60}m ' if s >= 60 else ''}{s % 60}s (a tool call's arguments aren't shown until it's complete)"

    @staticmethod
    def markdown(text: str) -> Markdown:
        """An answer as rich Markdown, with LaTeX math shown as Unicode (Lesson 25b)."""
        return Markdown(render_math(text))

    # --- the two live regions: never more than one at a time ---------------------------------
    def stop_spinner(self):
        if self.status is not None:
            self.status.stop()
            self.status = None

    def start_spinner(self, text: str = "Thinking…"):
        self.stop_live()
        if self.spinner and self.status is None and self.console.is_terminal:
            self.status = self.console.status(f"[dim]{text}[/dim]", spinner="dots")
            self.status.start()

    def stop_live(self):
        if self.live is not None:
            self.live.stop()                         # transient: the tail vanishes ...
            self.live = None
            self.console.print(self.markdown(self.current))   # ... and the full answer is printed once
            self.current = ""

    def think(self, text: str):
        """A piece of the model's thinking. The board look keeps it to one line (a thinking model writes pages before it answers "42"),
        unless you asked for it with Ctrl+O; the classic look prints it."""
        if not self.thinking:
            self.thinking, self.thought, self.printed, self.thought_at = True, "", 0, self.clock()
        self.thought += text
        if self.hud and not self.show_thinking:
            if self.printed:                             # hidden half-way: end the line it was on
                self.console.print()
                self.printed = 0
            words = f"Thinking… {self.clock() - self.thought_at:.0f} s  (Ctrl+O shows it)"
            if self.status is None:
                self.start_spinner(words)
            else:
                self.status.update(f"[hud.dim]{words}[/hud.dim]")
            return
        self.stop_spinner()
        if not self.printed:
            self.console.print(Text("✻ ", style=self.dim), end="")
        self.console.print(Text(self.thought[self.printed:], style=self.pick("hud.think", "dim italic")), end="")
        self.printed = len(self.thought)

    def end_thinking(self):
        if not self.thinking:
            return
        self.thinking = False
        self.stop_spinner()
        if self.printed or not self.hud:
            self.console.print()
        elif self.thought.strip():
            self.console.print(Text(f"✻ Thought for {max(self.clock() - self.thought_at, 1):.0f} s  (Ctrl+O to read it)", style=self.dim))
        if self.thought.strip():
            self.kept.append(self.thought.strip())

    def toggle_thinking(self):
        """Ctrl+O while the agent works. Called on the key watcher's thread: only the flag, the next piece of the thought acts on it."""
        self.show_thinking = not self.show_thinking

    def thoughts(self) -> str:
        return "\n\n───\n\n".join(self.kept)

    def typed(self, line: str, echo: bool):
        """A new line from you: the last request's thoughts are done with. The board look shows it as a band across the window, easy to find
        when you scroll (the prompt erased itself; without prompt_toolkit your terminal shows what you typed, so `echo` is off)."""
        if not line.startswith("/thinking"):
            self.kept = []
        if self.hud and echo:
            self.console.print()
            self.console.print(Padding(Text(f"○ {line}", style="hud.title"), (0, 1, 0, 0), style="hud.you", expand=True))

    # --- events -------------------------------------------------------------------------------
    def __call__(self, kind, data):
        if kind == "model_call":
            self.start_spinner()
        elif kind == "thinking_delta":
            self.think(data)
        elif kind == "text_delta":
            self.stop_spinner()
            self.end_thinking()
            self.current += data
            self.last_text = self.clock()
            if self.live is None:
                self.lead()                          # a blank line before the answer
                self.live = Live(Tail(self.markdown(self.current), self.quiet), console=self.console, refresh_per_second=10,
                                 vertical_overflow="crop", transient=True)
                self.live.start()
            elif self.last_text - self.last_render >= RENDER_EVERY:
                self.live.update(Tail(self.markdown(self.current), self.quiet))    # per-token re-rendering is quadratic; model_reply renders the rest
                self.last_render = self.last_text
        elif kind == "progress":
            self.progress = data
            if self.status is not None and not self.thinking:       # nothing is streaming: "3 agents working · 12 s"
                self.status.update(f"[dim]{data}[/dim]")
        elif kind == "model_reply":
            self.progress = ""
            self.stop_spinner()
            self.end_thinking()
            streamed = self.current
            self.stop_live()                         # prints the full answer once
            self.last_streamed, self.current = streamed, ""
        elif kind == "tool_call":
            self.stop_spinner()
            self.stop_live()
            line = Text(f"{AGENT} ", style=self.pick("hud.stone", "cyan"))
            line.append(data.name, style=self.pick("hud.title", "bold cyan"))
            if self.hud:
                line.append(f"  {subject(data.arguments)}", style="hud.value")
            else:
                line.append(f"({short_args(data.arguments)})", style="cyan")
            self.console.print(line)
        elif kind == "tool_denied":
            self.console.print(Text(self.pick(f"{RESULT} not run", "  └ denied"), style=self.pick("hud.warn", "yellow")))
        elif kind == "subagent_approval":
            self.stop_spinner()
            self.console.print(Text(f"  {'✓' if data[0] else '✗'} {data[1]}", style=self.dim))
            self.start_spinner()
        elif kind == "compacting":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  ↺ the window is nearly full: summarising {data} older messages ...", style=self.dim))
            self.start_spinner()
        elif kind == "compact":
            self.stop_spinner()
            self.console.print(Text(f"  ↺ summarised {data.removed} messages (~{data.before:,} -> ~{data.after:,} tokens)", style=self.dim))
            if data.degraded:
                self.console.print(Text(f"  ! the summary may have lost detail: {data.why}", style=self.pick("hud.warn", "yellow")))
        elif kind == "compact_failed":
            self.stop_spinner()
            self.console.print(Text(f"  ! couldn't summarise: {data}", style=self.pick("hud.warn", "yellow")))
        elif kind == "task":
            _, t = data
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  ⏹ background task {t.id} ended: {t.describe()}  [{t.command[:60]}]", style=self.dim))
            self.start_spinner()
        elif kind == "subagent":
            name, what, info = data
            self.stop_spinner()
            self.stop_live()
            if what == "start":
                self.console.print(Text(f"  ↳ {name}: {info[:100]}", style=self.pick("hud.value", "cyan")))
            elif what == "tool_call":
                self.console.print(Text(f"      · {name + ': ' if ' ' in name else ''}{info.name}({short_args(info.arguments)[:80]})", style=self.dim))
            else:
                self.console.print(Text(f"  ↳ {name} finished: {info['calls']} tool calls, ~{info['tokens']:,} tokens, {info['seconds']:.0f} s", style=self.dim))
            self.start_spinner()
        elif kind == "nudge":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  ↺ {note_line(data)} — asking the agent to carry on", style=self.dim))
            self.start_spinner()
        elif kind in ("recovered_call", "saving_code"):
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text("  ↺ " + (RECOVERED.format(name=data.name) if kind == "recovered_call" else SAVING.format(name=data.arguments["path"])), style=self.dim))
            self.start_spinner()
        elif kind == "advisor" and data != "no_change":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  advisor: {data.splitlines()[0]}", style=self.pick("hud.warn", "yellow")))
            self.start_spinner()
        elif kind == "not_run":
            self.stop_spinner()
            self.stop_live()
            self.pending_warn = "  " + data         # printed by answer(), after the answer: a reprinted answer must not bury it
        elif kind == "fix_proof":
            self.pending_proof = fix_line(data)
        elif kind == "proof":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  ↺ proof {data[1]}: {data[0]}" + (f" ({data[2]})" if data[2] else ""), style=self.dim))
            self.start_spinner()
        elif kind == "specialist":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text(f"  ↺ {data[0]}, step {data[1]}, call {data[2]}: {data[3]}", style=self.dim))
            self.start_spinner()
        elif kind == "interrupted":
            self.stop_spinner()
            self.stop_live()
            self.console.print(Text("  ↺ stopped part-way: kept the calls that ran, files may be changed", style=self.dim))
        elif kind == "rolling":
            self.console.print(Text(f"  ↺ {describe_roll(data)}", style=self.dim))      # may come from the digest thread, between turns
        elif kind == "microcompact":
            self.stop_spinner()
            self.stop_live()
            why = "cleared {n} tool result{s} from earlier requests" if data.earlier_requests else "the window is filling: cleared {n} old result{s}"
            self.console.print(Text(f"  ↺ {why.format(n=len(data.cleared), s='s' if len(data.cleared) != 1 else '')} (~{data.saved:,} tokens)", style=self.dim))
        elif kind == "tool_result":
            call, result = data
            lines = result.splitlines() or ["(empty)"]
            if call.name in EDIT_TOOLS and not result.startswith("Error"):
                lines = shown = lines[:1]            # the diff was already shown when approving
            elif call.name == "todo_write":
                shown = lines[:22]                    # the whole checklist: it is the point of the call
            elif call.name == "run_shell" and len(lines) > TOOL_RESULT_LINES:
                shown = [lines[0], "…", *lines[-(TOOL_RESULT_LINES - 1):]]   # status + the end (summaries)
            else:
                shown = lines[:TOOL_RESULT_LINES]
            hidden = len(lines) - len([line for line in shown if line != "…"])
            more = f"  … {hidden} more lines" if hidden > 0 and "…" not in shown else ""
            style = self.pick("hud.err", "red") if result.startswith("Error") else self.dim
            body = Text("\n".join(line[:200] for line in shown) + more, style=style)
            if self.hud:                             # a line down the side, from this stone to the next
                self.console.print(Text("\n").join(Text(f"{RESULT} ", style="hud.line") + row for row in body.split("\n")))
            else:
                self.console.print(Padding(Text("└ ", style=self.dim) + body, (0, 0, 0, 2)))

    # --- messages from the app ----------------------------------------------------------------
    def answer(self, text: str):
        self.stop_spinner()
        self.stop_live()
        if text.strip() != self.last_streamed.strip():
            self.lead()
            self.console.print(self.markdown(text))
        self.last_streamed = ""
        if self.pending_warn:
            self.warn(self.pending_warn)
            self.pending_warn = ""
        if self.pending_proof:
            ok = self.pending_proof.startswith("✓")
            if self.hud:
                self.console.print()                 # a line of its own: it is the one thing here the model can't write itself
            self.console.print(Text(self.pick("", "  ") + self.pending_proof, style=self.pick("hud.ok" if ok else "hud.warn", "green" if ok else "yellow")))
            self.pending_proof = ""

    def retry(self, notice):
        self.stop_spinner()
        self.stop_live()
        if notice.fallback:
            self.console.print(Text(f"! {notice.error} — switching to the fallback model", style=self.pick("hud.warn", "yellow")))
        else:
            self.console.print(Text(f"! {notice.error} — retrying in {notice.delay:.1f} s (retry {notice.attempt})", style=self.pick("hud.warn", "yellow")))

    def info(self, text: str):
        self.console.print(Text(text, style=self.dim))

    def warn(self, text: str):
        self.console.print(Text(text, style=self.pick("hud.warn", "yellow")))

    def ask_choice(self, question: str, options: dict[str, str]) -> str:
        """Ask once; returns the key of the option chosen, or "" for Enter or the end of input."""
        self.stop_spinner()
        self.stop_live()
        self.console.print(Text(question, style=self.pick("hud.warn", "yellow")))
        labels = " / ".join(f"[{k}] {v}" for k, v in options.items())
        try:
            answer = self.console.input(Text(f"  {labels}: ", style=self.pick("hud.warn", "yellow"))).strip().lower()
        except EOFError:
            return ""
        return answer[:1] if answer[:1] in options else ""

    def ask_text(self, question: str) -> str:
        """Ask for a line of text; "" for Enter or the end of input (Lessons 45, 46)."""
        self.stop_spinner()
        self.stop_live()
        try:
            return self.console.input(Text(f"{question} ", style=self.pick("hud.warn", "yellow"))).strip()
        except EOFError:
            return ""

    def ask_secret(self, question: str) -> str:
        """Ask for a secret (an API key) without showing it; "" for Enter or the end of input. Not kept anywhere."""
        self.stop_spinner()
        self.stop_live()
        try:
            return self.console.input(Text(f"{question} ", style=self.pick("hud.warn", "yellow")), password=True).strip()
        except (EOFError, KeyboardInterrupt):
            return ""

    def show_plan(self, plan: str):
        """The plan the agent proposes, for the user to read before answering (Lesson 45)."""
        self.stop_spinner()
        self.stop_live()
        self.console.print()
        self.console.print(Panel(self.markdown(plan), title="Proposed plan", title_align="left", border_style=self.pick("hud.line", "cyan")))

    def error(self, text: str):
        self.end_thinking()                      # stopped in the middle of a thought
        self.stop_spinner()
        self.stop_live()
        self.console.print(Text(f"error: {text}", style=self.pick("hud.err", "bold red")))

    def banner(self, title: str, details: str):
        self.console.rule(Text(title, style="bold"), style=self.dim)
        self.console.print(Text(details, style=self.dim), justify="center")

    def dashboard(self, session):
        """The start-up screen of the board look, instead of the banner."""
        from opengo.tui.hud import gather, layout
        self.console.print(layout(gather(session), self.console.width))

    def usage_line(self, text: str):
        self.console.print(Text(f"  {text}", style=self.dim))

    def read_input(self, prompt: str = "you> ") -> str:
        self.console.print()
        return self.console.input(f"[bold]{prompt}[/bold]")


class RichApprover(PlainApprover):
    """The same y/n/always answers as PlainApprover, with a highlighted diff."""

    def __init__(self, ui: RichUI | None = None):
        super().__init__()
        self.ui = ui
        self.console = ui.console if ui else Console()

    def show(self, call, tool, reason: str | None = None, notes=()):
        if self.ui:                               # a sub-agent's tool_call restarts the spinner, which would redraw over the question
            self.ui.stop_spinner()
            self.ui.stop_live()
        hud = self.ui is not None and self.ui.hud
        warn, dim = ("hud.warn", "hud.dim") if hud else ("yellow", "dim")
        out = []                                  # printed one by one, or with a wood bar beside them all
        destructive = tool.is_destructive(call.arguments)
        title = Text(f"Your move: allow {tool.name}?", style="hud.move") if hud else Text("? ", style=warn)
        if not hud:
            title.append(f"{tool.name}", style="bold yellow")
            title.append(" wants to run", style=warn)
        if destructive:
            title.append(" (may destroy data)", style="hud.err" if hud else "bold red")
        out.append(title)
        if reason and reason != CHANGES:
            out.append(Text(f"  asking because {reason}", style=warn))
        for note in notes:
            risky = note.startswith(("deletes", "rewrites", "overwrites", "changes files outside", "runs as administrator"))
            out.append(Text(f"  ! {note}", style=("hud.err" if hud else "bold red") if risky else warn))
        if call.name == "run_shell":
            out.append(Padding(Syntax(call.arguments.get("command", ""), "bash", theme="ansi_dark", word_wrap=True), (0, 0, 0, 2)))
        if tool.preview:
            try:
                preview = tool.preview(**call.arguments)
                lexer = "diff" if preview.startswith(("---", "new file")) else "text"
                out.append(Padding(Syntax(preview, lexer, theme="ansi_dark", word_wrap=True), (0, 0, 0, 2)))
            except Exception as e:
                out.append(Text(f"  (no preview: {e})", style=dim))
        if hud:
            self.console.print()
            self.console.print(Marked(Group(*out), "hud.warn"))
        else:
            for part in out:
                self.console.print(part)

    def ask(self, always: str | None) -> str:
        hud = self.ui is not None and self.ui.hud
        tag, bar = ("hud.warn", BAR) if hud else ("yellow", " ")
        return self.console.input(f"[{tag}]{bar} allow? {options_markup(always)}: [/{tag}]")


def options_markup(always: str | None) -> str:
    options = "[bold]y[/bold]es / [bold]n[/bold]o, stop ([bold]n: why[/bold] = no, do this instead)"
    if always:
        options += f" / [bold]a[/bold]lways allow {escape(always)} (this session)"
    return options
