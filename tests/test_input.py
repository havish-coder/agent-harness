"""Lesson 23: the key watcher, @mentions and completion."""
import threading
import time

import pytest
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from opengo.commands import load_commands
from opengo.mentions import expand_mentions
from opengo.tools import default_tools
from opengo.tui.keys import CTRL_O, ESC, KeyWatcher
from opengo.tui.prompt import LineReader, command_rows, make_completer, matching, read_aloud
from opengo.workspace import Workspace


class FakeKeyboard:
    def __init__(self):
        self.keys, self.lock = [], threading.Lock()

    def press(self, *keys):
        with self.lock:
            self.keys.extend(keys)

    def waiting(self):
        with self.lock:
            return bool(self.keys)

    def read(self):
        with self.lock:
            return self.keys.pop(0)


def settle(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not condition():
        time.sleep(0.01)
    return condition()


def test_escape_interrupts_and_other_keys_become_typeahead():
    kb, escapes = FakeKeyboard(), []
    watcher = KeyWatcher((kb.waiting, kb.read), on_escape=lambda: escapes.append(1), poll=0.01)
    with watcher.watching():
        kb.press(*"fix it", "\x08", "\x08", *"t", "\r", "\xe0", "H")   # backspaces, Enter, an arrow key
        assert settle(lambda: not kb.waiting())
        kb.press(ESC)
        assert settle(lambda: escapes == [1])
    assert watcher.take_typeahead() == "fix t"
    assert watcher.take_typeahead() == ""


def test_paused_watcher_leaves_keys_alone():
    kb = FakeKeyboard()
    watcher = KeyWatcher((kb.waiting, kb.read), on_escape=lambda: None, poll=0.01)
    with watcher.watching():
        with watcher.paused():
            kb.press("y")
            time.sleep(0.1)
            assert kb.keys == ["y"]          # the approval prompt can read it
        kb.keys.clear()


def test_no_console_means_no_watcher():
    watcher = KeyWatcher(keys=None)
    assert not watcher.available
    with watcher.watching():
        pass


def test_mentions_attach_files_and_count_as_read(tmp_path):
    (tmp_path / "notes.txt").write_text("TODO: a\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    text, attached = expand_mentions("check @notes.txt and @src, mail me@example.com, @missing.py", ws)
    assert attached == ["notes.txt", "src"]
    assert '<file path="notes.txt">' in text and "TODO: a" in text
    assert '<folder path="src">' in text and "app.py" in text
    tools = {t.name: t for t in default_tools(ws)}
    assert tools["edit_file"].check(path="notes.txt", old_string="TODO", new_string="DONE") is None
    assert expand_mentions("no mentions here", ws) == ("no mentions here", [])


def test_completer_offers_commands_and_files(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "cart.py").write_text("", encoding="utf-8")
    completer = make_completer(Workspace(tmp_path), ["/reset", "/cost", "/bye"])

    def complete(text):
        return [c.text for c in completer.get_completions(Document(text), None)]

    assert complete("/c") == ["/cost"]
    assert complete("fix @proj") == ["@project/cart.py"]
    assert complete("fix @car") == ["@project/cart.py"]
    assert complete("hello /c") == []          # commands only at the start


# --- the / menu and Ctrl+O, with real key presses ------------------------------------------------------------------------

def type_keys(tmp_path, keys, thoughts=""):
    """What the prompt returns when `keys` are pressed one by one, the menu having time to open after each."""
    with create_pipe_input() as pipe:
        reader = LineReader(Workspace(tmp_path), commands=load_commands(tmp_path), hud=True, thoughts=lambda: thoughts, input=pipe, output=DummyOutput())

        def press():
            for key in keys:
                time.sleep(0.15)
                pipe.send_text(key)
        thread = threading.Thread(target=press, daemon=True)
        thread.start()
        line = reader.read()
        thread.join()
        return line


ENTER, TAB, DOWN, UP, RIGHT = "\r", "\t", "\x1b[B", "\x1b[A", "\x1b[C"


@pytest.mark.parametrize("keys, line", [
    (["/", "c", "o", "s", ENTER], "/cost"),                     # the first match, marked in the menu, without Tab
    (["/", "m", "o", "d", DOWN, ENTER], "/model"),              # /mode, then /model
    (["/", "m", "o", "d", DOWN, DOWN, UP, ENTER], "/model"),
    (["/", "m", "o", "d", "e", "l", ENTER], "/model"),          # typed in full: itself, not /models
    (["/", "q", "u", ENTER], "/quit"),                          # another name of /bye
    (["/", "p", "l", "a", "n", TAB, "x", ENTER], "/plan x"),    # Tab fills it in and leaves room for the rest
    (["/", "r", "e", "n", "a", ENTER, "t", "i", ENTER], "/rename ti"),       # it needs a title: Enter doesn't send it yet
    (["/", "x", "y", "z", "q", ENTER], "/xyzq"),                # nothing matches: sent as it is, and the app says so
    (["/", "m", "o", "d", "e", " ", "p", "l", "a", "n", ENTER], "/mode plan"),
    (["h", "i", " ", "/", "c", ENTER], "hi /c"),                # not at the start: just text
    (["/", "/", "c", ENTER], "//c")])
def test_the_menu_of_commands(tmp_path, keys, line):
    assert type_keys(tmp_path, keys) == line


def test_an_old_command_is_not_suggested_while_the_menu_is_open(tmp_path):
    """Seen in the real program: "/mo" showed the "/mode bypass" of an earlier day in grey, one → away."""
    with create_pipe_input() as pipe:
        reader = LineReader(Workspace(tmp_path), commands=load_commands(tmp_path), input=pipe, output=DummyOutput())
        reader.session.history.append_string("/mode bypass")
        reader.session.history.append_string("fix the cart")

        def press():
            for key in ("/", "m", "o", RIGHT, " ", ENTER):
                time.sleep(0.15)
                pipe.send_text(key)
        threading.Thread(target=press, daemon=True).start()
        assert reader.read() == "/mo "


def test_ctrl_o_at_the_prompt_opens_the_thinking_and_keeps_what_you_typed(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("opengo.tui.prompt.read_aloud", lambda title, text, **io: seen.append(text))
    assert type_keys(tmp_path, ["h", "i", CTRL_O, "!", ENTER], thoughts="17 + 25 is 42") == "hi!" and seen == ["17 + 25 is 42"]
    assert type_keys(tmp_path, ["h", "i", CTRL_O, "!", ENTER]) == "hi!" and len(seen) == 1          # nothing thought: nothing opens


def test_the_thinking_page_closes_with_a_key():
    with create_pipe_input() as pipe:
        pipe.send_text("q")
        read_aloud("What the agent thought", "a\nb", input=pipe, output=DummyOutput())


def test_the_menu_lists_each_command_once_and_says_what_it_does(tmp_path):
    rows = command_rows(load_commands(tmp_path))
    names = [name for name, _, _ in rows]
    assert len(names) == len(set(names)) and "/reset" in names and "/clear" not in names and all(words for _, words, _ in rows)
    assert [n for n, _ in matching(rows, "/cle")] == ["/clear"]                                    # typed by its other name, shown by it
    found = [n for n, _ in matching(rows, "/mod")]
    assert found[:3] == ["/mode", "/model", "/models"]
    assert "/fix-tests" in [n for n, _ in matching(rows, "/tests")] and len(matching(rows, "/")) == len(rows)


def test_ctrl_o_is_passed_on_while_the_agent_works_and_is_not_typed():
    kb, pressed = FakeKeyboard(), []
    watcher = KeyWatcher((kb.waiting, kb.read), on_escape=lambda: None, on_details=lambda: pressed.append(1), poll=0.01)
    with watcher.watching():
        kb.press("a", CTRL_O, "b")
        assert settle(lambda: watcher.typeahead == "ab")
    assert pressed == [1] and watcher.take_typeahead() == "ab"


def test_line_reader_falls_back_without_a_terminal(tmp_path, monkeypatch):
    reader = LineReader(Workspace(tmp_path))   # pytest's stdin is not a terminal
    assert reader.session is None
    monkeypatch.setattr("builtins.input", lambda prompt: "typed")
    assert reader.read() == "typed"


# --- S7: @path only where somebody typed it ----------------------------------------------------------

def test_only_the_mentions_the_user_typed_are_attached_and_secrets_are_hidden(tmp_path):
    (tmp_path / "a.txt").write_text("key ghp_" + "a" * 36 + "\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("B\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    text, attached = expand_mentions("look at @a.txt and @b.txt", ws, only="@a.txt", redact=True)
    assert attached == ["a.txt"] and "ghp_" + "a" * 36 not in text and "B\n" not in text
    assert expand_mentions("look at @a.txt", ws, only="nothing typed")[1] == []
    assert "ghp_" in expand_mentions("@a.txt", Workspace(tmp_path))[0]                      # as before when nothing is asked for


def test_version(capsys):
    from opengo import __version__
    from opengo.cli import parse_args
    with pytest.raises(SystemExit) as stop:
        parse_args(["--version"])
    assert stop.value.code == 0 and capsys.readouterr().out == f"opengo {__version__}\n"
