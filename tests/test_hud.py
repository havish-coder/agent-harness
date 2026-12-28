"""The board look: the helpers in theme.py, the start-up screen, the status line and /hud."""
import io
from datetime import datetime

import pytest
from rich.console import Console

from opengo import config
from opengo.commands import load_commands
from opengo.config import Settings, check_layer
from opengo.providers.fake import ScriptedProvider, text
from opengo.session import Session
from opengo.tui import hud
from opengo.tui.plain import PlainUI
from opengo.tui.rich_ui import RichApprover, RichUI, subject
from opengo.tui.theme import HUD, bar, board, spark
from opengo.workspace import Workspace

FACTS = {"provider": "ollama", "model": "qwen3:4b-instruct", "tokens": 2900, "window": 8192, "reason": "auto: 8,192 (a test)",
         "cost": "$0.00", "kv": "server default", "gpu": (37, 3 * 2**30, 8 * 2**30), "ram": 12 * 2**30, "share": 1.0, "dir": "corner-shop",
         "chat": "new", "tin": 1200, "tout": 340, "started": 0.0, "speeds": [10.0, 15.0, 12.0], "turn": None}
NOW = datetime(2026, 11, 14, 14, 30)


def styles(text_):
    return {span.style for span in text_.spans} | {text_.style}


def test_bar_and_its_colour_thresholds():
    b = bar(0.36, 6)
    assert b.plain == "●●···· 36%" and "hud.stone" in styles(b)
    assert "hud.warn" in styles(bar(0.71)) and "hud.stone" in styles(bar(0.70))
    assert "hud.err" in styles(bar(0.91)) and "hud.warn" in styles(bar(0.90))
    assert bar(5).plain.endswith("100%") and bar(-1).plain.startswith("·")      # clamped
    assert "hud.err" not in styles(bar(0.95, hot=False))


def test_a_gauge_is_empty_or_full_only_when_it_really_is():
    assert bar(0.001, 10).plain.count("●") == 1 and bar(0.999, 10).plain.count("●") == 9
    assert bar(0, 10).plain.count("●") == 0 and bar(1, 10).plain.count("●") == 10


def test_spark():
    assert spark([0, 4, 8], 8).plain == "▁▅█"
    assert spark([31, 38, 35, 44], 8).plain == "▁▅▃█"                       # scaled from the smallest, so small changes show
    assert spark([]).plain == "—" and spark([5]).plain == "▄" and spark([7, 7]).plain == "▄▄"


def test_the_board_fills_row_by_row_with_the_share_of_the_window():
    lines = board(0.5).plain.split("\n")
    assert len(lines) == 9 and {len(line) for line in lines} == {17}
    assert board(0.5).plain.count("●") == round(81 * 0.5)
    assert lines[0].count("●") == 9 and "●" not in lines[8]                   # from the top
    assert "●" not in board(0).plain and board(1).plain.count("●") == 81
    assert "hud.err" in styles(board(0.95)) and "hud.warn" in styles(board(0.8)) and "hud.stone" in styles(board(0.2))


def render(width, facts=FACTS, live=False):
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=width, color_system=None, theme=HUD, legacy_windows=False)
    console.print(hud.layout(facts, width, NOW, live=live))
    return console.export_text()


@pytest.mark.parametrize("width", [60, 80, 140])
def test_the_start_screen_at_every_width(width):
    out = render(width)
    for wanted in ("○peng●", "qwen3:4b-instruct", "ollama", "2,900 of 8,192 tokens", "3.0 GB of 8.0 GB", "/hud", "corner"):
        assert wanted in out, wanted
    assert "A·G·E" not in out and max(len(line.rstrip()) for line in out.splitlines()) <= width


def test_the_facts_sit_beside_the_board_when_there_is_room():
    wide, narrow = render(140).splitlines(), render(80).splitlines()
    assert len(wide) < len(narrow) and len(wide) <= 12                       # the old start-up screen took a whole window
    assert any("●" in line and "Context" in line for line in wide)


def test_unknown_gpu_and_ram_show_a_dash():
    out = render(140, {**FACTS, "gpu": None, "share": None, "ram": None}, live=True)
    assert out.count("—") >= 3 and "GB" not in out


def test_a_model_that_does_not_fit_on_the_gpu_is_said_at_start():
    assert "On the GPU" not in render(140) and "runs on the processor" in render(140, {**FACTS, "share": 0.6})


def test_status_line():
    line = hud.status_line({**FACTS, "started": 0.0, "cost": "$0.01"})
    assert line.plain.startswith("● qwen3:4b-instruct   context ●●●····· 35%") and "12 tok/s" in line.plain and line.plain.endswith("$0.01")
    assert "tok/s" not in hud.status_line({**FACTS, "speeds": []}).plain
    assert "↑1,200 ↓340" in hud.status_line({**FACTS, "turn": (1200, 340)}).plain


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr("opengo.session.make_provider", lambda name, model, base_url, **kw: ScriptedProvider([text("hi")], model=model or "m1"))
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    monkeypatch.setattr(hud, "gpu_stats", lambda: (50, 2 * 2**30, 8 * 2**30))
    monkeypatch.setattr(hud, "gpu_share", lambda base_url, model: 0.5)
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=140, color_system=None, legacy_windows=False)
    ui = RichUI(console, spinner=False)
    ui.hud = True
    s = Session(Settings(model="m1", context_window=8192, save_chats=False), Workspace(tmp_path), ui, RichApprover(ui))
    s.commands = load_commands(tmp_path)
    return s


def test_hud_renders_a_frame_and_exits_on_a_key(session):
    pending = ["à", "H"]                                                     # an arrow key: two reads, both swallowed
    assert hud.run(session, keys=(lambda: bool(pending), pending.pop), sleep=lambda s: None) is None
    assert pending == []
    out = session.ui.console.export_text()
    assert "Press any key" in out and "GPU load" in out and "Speed" in out and "Tokens" in out and "m1" in out


def test_hud_leaves_on_ctrl_c(session):
    def stop(seconds):
        raise KeyboardInterrupt
    assert hud.run(session, keys=(lambda: False, lambda: ""), sleep=stop) is None


def test_hud_command_refuses_without_a_rich_terminal(session):
    plain = Session.__new__(Session)
    plain.ui = PlainUI()
    assert "needs the coloured terminal" in hud.run(plain, keys=(lambda: False, lambda: "x"))


def test_dashboard_from_a_real_session(session):
    session.ui.dashboard(session)
    out = session.ui.console.export_text()
    assert "○peng●" in out and "m1" in out and "8,192" in out and "50%" in out


def test_theme_setting():
    assert Settings().theme == "hud"
    assert check_layer({"theme": "classic"}, "x") == []
    with pytest.raises(config.ConfigError):
        check_layer({"theme": "neon"}, "x")


def test_classic_look_is_unchanged_and_the_board_look_differs():
    def lines(hud_on):
        console = Console(file=io.StringIO(), record=True, force_terminal=True, width=80, color_system=None, legacy_windows=False)
        ui = RichUI(console, spinner=False)
        ui.hud = hud_on
        from opengo.messages import ToolCall
        call = ToolCall("1", "web_fetch", {"url": "x"})
        ui("tool_call", call)
        ui("tool_result", (call, "ok"))
        ui.answer("hello")
        ui.error("boom")
        return console.export_text()
    assert "● web_fetch(url='x')" in lines(False) and "  └ ok" in lines(False)
    out = lines(True)
    assert "● web_fetch  x\n│ ok" in out and "error: boom" in out


@pytest.mark.parametrize("arguments, shown", [
    ({"path": "a.py", "old_string": "x"}, "a.py"), ({"command": "ls  -l\n| wc"}, "ls -l | wc"), ({"x": 1}, "x=1"), ({}, ""), ({"command": "y" * 200}, "y" * 99 + "…"),
    ({"todos": [{"content": "a", "status": "completed"}, {"content": "b", "status": "pending"}]}, "1 of 2 steps done"), ({"todos": ["not a step"]}, "0 of 1 steps done")])
def test_a_call_shows_what_it_is_about(arguments, shown):
    assert subject(arguments) == shown


def test_an_approval_has_a_bar_down_its_side():
    from opengo.messages import ToolCall
    from opengo.tools.base import tool

    @tool
    def run_shell(command: str) -> str:
        """Run."""
        return ""
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=80, color_system=None, legacy_windows=False)
    ui = RichUI(console, spinner=False)
    ui.hud = True
    RichApprover(ui).show(ToolCall("1", "run_shell", {"command": "ls"}), run_shell)
    out = console.export_text()
    lines = out.strip().splitlines()
    assert lines[0].startswith("┃ Your move: allow run_shell?") and "ls" in out and all(line.startswith("┃") for line in lines)
