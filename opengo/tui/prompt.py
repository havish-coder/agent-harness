"""Lesson 23: reading what the user types.

With a real terminal and prompt_toolkit installed: a line editor with persistent history
(↑/↓, Ctrl+R to search), grey suggestions from history (→ to accept), Esc then Enter (or
Alt+Enter) for a new line, a menu of the commands as soon as you type /, Tab completion for
@file mentions, and Ctrl+O to read the agent's thinking.
Otherwise: plain input().
"""
import re
import shutil
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

from opengo.tools.search import walk_files
from opengo.workspace import Workspace

MENU_ROWS = 12                              # lines kept under the prompt for the menu while it is open
ROOM = 76                                   # characters for what a command does
COMMAND = re.compile(r"/[^\s/]*")           # a command still being typed: "/", "/mo" (not "/mode plan", not "//text", not a path)


def command_rows(commands) -> list[tuple[str, str, tuple]]:
    """(name, what it does, other names) for the menu, each command once. `commands` is the registry, or a plain list of "/names"."""
    if not hasattr(commands, "commands"):
        return [(name, "", ()) for name in commands]
    rows = []
    for c in {id(c): c for c in commands.commands.values()}.values():
        words = " ".join(c.description.replace("`", "").split())
        if len(words) > ROOM:                     # the menu has one line for it: end at a pause in the sentence (/help has all of it)
            words = re.split(r"[;:(,]\s|\s\(", words[:ROOM])[0] if re.search(r"[;:(,]\s|\s\(", words[20:ROOM]) else words[:ROOM].rsplit(" ", 1)[0] + "…"
        rows.append((f"/{c.name}", words[:1].upper() + words[1:] + ("" if c.source == "built-in" else f"  ({c.source})"), tuple(f"/{a}" for a in c.aliases)))
    return sorted(rows)


def matching(rows, typed: str) -> list[tuple[str, str]]:
    """The commands `typed` could mean: names that start with it first, then other names of theirs, then names that only contain it."""
    word, found = typed[1:].lower(), []
    for name, words, aliases in rows:
        shown = next((n for n in (name, *aliases) if n[1:].lower().startswith(word)), None)
        rank = 0 if shown == name else 1
        if shown is None and word in name.lower():
            shown, rank = name, 2
        if shown:
            found.append((rank, shown, words))
    return [(name, words) for _, name, words in sorted(found)]


def make_completer(ws: Workspace, commands):
    from prompt_toolkit.completion import Completer, Completion

    class HarnessCompleter(Completer):
        def get_completions(self, document, complete_event):
            word = document.get_word_before_cursor(WORD=True)
            if word.startswith("/") and document.text_before_cursor.strip() == word:
                for name, words in matching(command_rows(commands), word):
                    at = name.lower().find(word[1:].lower(), 1)          # the letters you typed stand out in each name
                    end = at + len(word) - 1
                    yield Completion(name, start_position=-len(word), display_meta=words,
                                     display=[("", name[:at]), ("class:typed", name[at:end]), ("", name[end:])])
            elif word.startswith("@"):
                prefix = word[1:].replace("\\", "/")
                for i, p in enumerate(walk_files(ws.root, ws)):
                    rel = ws.display(p)
                    if rel.startswith(prefix) or ("/" not in prefix and p.name.startswith(prefix)):
                        yield Completion("@" + rel, start_position=-len(word))
                    if i > 2000:
                        break

    return HarnessCompleter()


def quiet_history(path: Path):
    """The prompt's history file, without the /key and /provider lines: a key is never typed on a line (/key asks for it hidden), but those
    lines needn't be kept either (stage I)."""
    from prompt_toolkit.history import FileHistory

    class QuietHistory(FileHistory):
        def store_string(self, string: str) -> None:
            if not string.lstrip().startswith(("/key", "/provider")):
                super().store_string(string)

    return QuietHistory(str(path))


def read_aloud(title: str, text: str, **io) -> None:
    """A full-screen page to read a long text in, and leave with a key: nothing of it stays in the conversation."""
    from prompt_toolkit import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.styles import Style
    from prompt_toolkit.widgets import TextArea

    from opengo.tui.theme import DIM, SHELL, WOOD
    keys = KeyBindings()
    for key in ("escape", "q", "enter", "c-o", "c-c"):
        keys.add(key, eager=True)(lambda event: event.app.exit())
    width = max(shutil.get_terminal_size().columns - 4, 20)
    text = "\n".join(textwrap.fill(line, width) for line in text.splitlines())          # break lines between words
    page = TextArea(text, read_only=True, wrap_lines=True, scrollbar=True, focus_on_click=True)
    Application(Layout(HSplit([Window(height=1, content=_line("class:title", f" {title}")), Window(height=1), page, Window(height=1),
                               Window(height=1, content=_line("class:foot", " ↑ ↓ PgUp PgDn to scroll, Esc to go back"))])),
                key_bindings=keys, full_screen=True, mouse_support=True, **io,
                style=Style.from_dict({"title": f"bold {SHELL}", "foot": WOOD, "text-area": DIM, "scrollbar.background": "", "scrollbar.button": "bg:#4A5D80"})).run()


def _line(style: str, text: str):
    from prompt_toolkit.layout import FormattedTextControl
    return FormattedTextControl([(style, text)])


class LineReader:
    def __init__(self, ws: Workspace, history_file: Path | None = None, commands=(), hud: bool = False, thoughts: Callable[[], str] = lambda: "", **io):
        self.session, self.hud, self.thoughts, self.io = None, hud, thoughts, io       # `io`: a test's input and output instead of the terminal's
        self.you = "○ " if hud else "you> "              # the board look: you play the black stone
        if not io and not sys.stdin.isatty():
            return
        try:
            from prompt_toolkit import PromptSession
            from prompt_toolkit.application import get_app
            from prompt_toolkit.auto_suggest import AutoSuggestFromHistory, ConditionalAutoSuggest
            from prompt_toolkit.filters import Condition, has_completions
            from prompt_toolkit.history import InMemoryHistory
            from prompt_toolkit.key_binding import KeyBindings
            from prompt_toolkit.styles import Style
        except ImportError:
            return
        bindings = KeyBindings()

        @Condition
        def naming():                             # a /command is being typed: the menu is open and follows every letter
            buffer = get_app().current_buffer
            return COMMAND.fullmatch(buffer.text) is not None and buffer.cursor_position == len(buffer.text)

        def pick(event, send: bool):
            """Take the command the menu points at. Enter also sends it, unless it needs something after it (/rename TITLE)."""
            buffer, state = event.current_buffer, event.current_buffer.complete_state
            name = (state.current_completion or state.completions[0]).text if state and state.completions else buffer.text     # a name typed in full has no menu
            if state and state.completions:
                buffer.cancel_completion()        # back to what was typed: ↑ and ↓ put the name they point at in the line
            command = getattr(commands, "commands", {}).get(name[1:].lower())
            wants = bool(command and command.argument_hint)
            buffer.text = name + (" " if wants and not send or wants and not command.argument_hint.startswith("[") else "")
            buffer.cursor_position = len(buffer.text)
            if send and not buffer.text.endswith(" "):
                buffer.validate_and_handle()

        bindings.add("enter", filter=naming & has_completions)(lambda event: pick(event, send=True))
        bindings.add("tab", filter=naming)(lambda event: pick(event, send=False))
        bindings.add("escape", filter=has_completions, eager=True)(lambda event: event.current_buffer.cancel_completion())

        @bindings.add("escape", "enter")          # Esc then Enter, or Alt+Enter: a new line
        def _(event):
            event.current_buffer.insert_text("\n")

        @bindings.add("c-o")                      # the agent's thinking, on a page of its own; what you had typed is kept
        def _(event):
            if self.thoughts():
                event.app.exit(result=(event.current_buffer.text,))

        history = InMemoryHistory()
        if history_file is not None:
            history_file.parent.mkdir(parents=True, exist_ok=True)
            history = quiet_history(history_file)
        self.session = PromptSession(history=history, style=Style.from_dict(menu_style(hud)), auto_suggest=ConditionalAutoSuggest(AutoSuggestFromHistory(), ~naming),     # the menu suggests: an old "/mode bypass" must not
                                     completer=make_completer(ws, commands), key_bindings=bindings, reserve_space_for_menu=MENU_ROWS,
                                     complete_while_typing=naming, enable_history_search=~naming,     # prompt_toolkit gives up the first for the second
                                     erase_when_done=hud, **io)
        self.session.default_buffer.on_completions_changed += point_at_first
        settle_menu(self.session)

    def read(self, prompt: str | None = None, default: str = "", toolbar=None) -> str:
        prompt = self.you if prompt is None else prompt
        if self.session is None:
            return input(f"\n{prompt}")
        if self.io == {}:
            print()
        while True:
            line = self.session.prompt(self.above(prompt), default=default, bottom_toolbar=self.below(toolbar))
            if not isinstance(line, tuple):
                return line
            default = line[0]                     # Ctrl+O: read the thinking, then carry on with what was typed
            read_aloud("What the agent thought", self.thoughts(), **self.io)

    def rule(self) -> tuple[str, str]:
        return "class:rule", "─" * (self.session.output.get_size().columns - 1)

    def above(self, prompt: str):
        """The prompt. The board look draws a line over it, as wide as the window is now."""
        return (lambda: [self.rule(), ("", "\n"), ("class:you", prompt)]) if self.hud else [("bold", prompt)]

    def below(self, toolbar):
        return (lambda: [self.rule(), ("", "\n"), ("", f"{toolbar}")]) if self.hud and toolbar else toolbar


def settle_menu(session) -> None:
    """The menu stays at the left edge instead of following the cursor, and has a scrollbar only when there is more than it shows."""
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.layout import ConditionalMargin, FloatContainer, ScrollbarMargin
    from prompt_toolkit.layout.menus import CompletionsMenu

    def more() -> bool:
        state = session.default_buffer.complete_state
        return state is not None and len(state.completions) >= MENU_ROWS
    for box in session.app.layout.walk():
        for f in box.floats if isinstance(box, FloatContainer) else ():
            if isinstance(f.content, CompletionsMenu):
                f.xcursor, f.left = False, 1
                f.content.content.right_margins = [ConditionalMargin(ScrollbarMargin(), Condition(more))]


def point_at_first(buffer) -> None:
    """The menu always points at something, so Enter is never a surprise. Only the mark: what you typed stays as it is until you choose."""
    state = buffer.complete_state
    if state and [c.text for c in state.completions] in ([], [buffer.text]):
        return                                    # a name typed in full: prompt_toolkit empties this list, and a mark on it would crash the prompt
    if state and state.complete_index is None and COMMAND.fullmatch(buffer.text):
        state.complete_index = 0


def menu_style(hud: bool) -> dict[str, str]:
    from opengo.tui.theme import DIM, LINE, SHELL, TEXT, WOOD
    look = {"rule": LINE, "you": f"bold {SHELL}", "bottom-toolbar": f"noreverse {DIM}"} if hud else {}
    return look | {"completion-menu": "bg:default", "completion-menu.completion": f"bg:default {TEXT}", "completion-menu.completion typed": f"bold {SHELL}",
                   "completion-menu.completion.current": f"noreverse bg:default bold {WOOD}", "completion-menu.completion.current typed": f"bold {WOOD}",
                   "completion-menu.meta.completion": f"bg:default {DIM}", "completion-menu.meta.completion.current": f"bg:default {TEXT}",
                   "scrollbar.background": "bg:default", "scrollbar.button": f"bg:{LINE}"}
