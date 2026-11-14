"""The HUD look: the helpers in theme.py, the dashboard, the status line and /hud."""
import io
from datetime import datetime

import pytest
from rich.console import Console

from harness import config
from harness.commands import load_commands
from harness.config import Settings, check_layer
from harness.providers.fake import ScriptedProvider, text
from harness.session import Session
from harness.tui import hud
from harness.tui.plain import PlainUI
from harness.tui.rich_ui import RichApprover, RichUI
from harness.tui.theme import HUD, bar, big, ring, spaced, spark
from harness.workspace import Workspace

FACTS = {"provider": "ollama", "model": "qwen3:4b-instruct", "tokens": 2900, "window": 8192, "reason": "auto: 8,192 (a test)",
         "cost": "$0.00", "kv": "server default", "gpu": (37, 3 * 2**30, 8 * 2**30), "ram": 12 * 2**30, "share": 1.0, "dir": "proj",
         "chat": "new", "tin": 1200, "tout": 340, "started": 0.0, "speeds": [10.0, 15.0, 12.0], "turn": None}
NOW = datetime(2026, 11, 14, 14, 30)


def styles(text_):
    return {span.style for span in text_.spans} | {text_.style}


def test_spaced():
    assert spaced("age of agents") == "A·G·E  O·F  A·G·E·N·T·S"
    assert spaced("go now", " ") == "G O   N O W"


def test_bar_and_its_colour_thresholds():
    b = bar(0.36, 6)
    assert b.plain == "▰▰▱▱▱▱ 36%" and "hud.cyan" in styles(b)
    assert "hud.warn" in styles(bar(0.71)) and "hud.cyan" in styles(bar(0.70))
    assert "hud.err" in styles(bar(0.91)) and "hud.warn" in styles(bar(0.90))
    assert bar(5).plain.endswith("100%") and bar(-1).plain.startswith("▱")      # clamped


def test_spark():
    assert spark([0, 4, 8], 8).plain == "▁▅█"
    assert spark([31, 38, 35, 44], 8).plain == "▁▅▃█"                       # scaled from the smallest, so small changes show
    assert spark([]).plain == "—" and spark([5]).plain == "▄" and spark([7, 7]).plain == "▄▄"


def test_ring_is_a_circle_of_dots_filled_clockwise_from_the_top():
    r = ring(0.5)
    lines = r.plain.split("\n")
    assert len(lines) == 9 and len({len(line) for line in lines}) == 1
    assert r.plain.count("●") + r.plain.count("○") == len([c for c in "".join(lines) if c in "●○"]) >= 24
    assert r.plain.count("●") == r.plain.count("○")                            # half filled
    assert "●" in lines[0] and lines[0].index("●") >= len(lines[0]) // 2 - 1 and "○" in lines[8]      # starts at the top, goes right, ends at the left
    assert "●" not in ring(0).plain and "○" not in ring(1).plain
    assert "hud.err" in styles(ring(0.95)) and "hud.warn" in styles(ring(0.8)) and "hud.cyan" in styles(ring(0.2))
    assert "%" not in ring(0.36).plain and "╱" in ring(0.36).plain             # the percentage is in big digits
    assert "100%" in ring(1).plain                                              # too wide for big digits: plain


def test_small_ring_for_narrow_terminals():
    lines = ring(0.36, small=True).plain.split("\n")
    assert len(lines) == 5 and "36%" in lines[2]


def test_big_clock_is_three_lines():
    assert len(big("14:30").plain.split("\n")) == 3


def render(width, facts=FACTS, live=False):
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=width, color_system=None, theme=HUD, legacy_windows=False)
    console.print(hud.layout(facts, width, NOW, live=live))
    return console.export_text()


@pytest.mark.parametrize("width", [80, 140])
def test_dashboard_renders_at_both_widths(width):
    out = render(width)
    for wanted in ("A·G·E  O·F  A·G·E·N·T·S", "qwen3:4b-instruct", "8,192 tokens", "CONTEXT", "LIVE LINK · OLLAMA", "SAT 14 NOV 2026",
                   "[ /hud ]", "VRAM", "RAM"):
        assert wanted in out, wanted
    assert "JARVIS" not in out.upper()


def test_three_columns_wide_and_stacked_narrow():
    wide, narrow = render(140).splitlines(), render(80).splitlines()
    assert len(wide) < len(narrow)                                            # side by side is shorter than stacked
    assert "PERSONAL CODING SYSTEM" in render(80) and "P E R S O N A L" in render(140)      # no letter-spacing where it would wrap
    assert max(len(line) for line in narrow) <= 80 and max(len(line) for line in wide) <= 140


def test_unknown_gpu_and_ram_show_a_dash():
    out = render(140, {**FACTS, "gpu": None, "share": None, "ram": None})
    assert out.count("—") >= 3 and "GB" not in out


def test_status_line():
    line = hud.status_line({**FACTS, "started": 0.0, "cost": "$0.01"})
    assert line.plain.startswith("◉ qwen3:4b-instruct  ctx ▰▰▱▱▱ 35%") and "⚡ 12 tok/s" in line.plain and line.plain.endswith("$0.01")
    assert "⚡" not in hud.status_line({**FACTS, "speeds": []}).plain
    assert "↑1,200 ↓340" in hud.status_line({**FACTS, "turn": (1200, 340)}).plain


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr("harness.session.make_provider", lambda name, model, base_url, **kw: ScriptedProvider([text("hi")], model=model or "m1"))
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
    assert "PRESS ANY KEY" in out and "LOAD" in out and "SPEED" in out and "TOKENS" in out and "m1" in out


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
    assert "A·G·E  O·F  A·G·E·N·T·S" in out and "m1" in out and "8,192" in out and "50%" in out


def test_theme_setting():
    assert Settings().theme == "hud"
    assert check_layer({"theme": "classic"}, "x") == []
    with pytest.raises(config.ConfigError):
        check_layer({"theme": "neon"}, "x")


def test_classic_look_is_unchanged_and_hud_look_differs():
    def lines(hud_on):
        console = Console(file=io.StringIO(), record=True, force_terminal=True, width=80, color_system=None, legacy_windows=False)
        ui = RichUI(console, spinner=False)
        ui.hud = hud_on
        from harness.messages import ToolCall
        call = ToolCall("1", "web_fetch", {"url": "x"})
        ui("tool_call", call)
        ui("tool_result", (call, "ok"))
        ui.answer("hello")
        ui.error("boom")
        return console.export_text()
    assert "● web_fetch(url='x')" in lines(False) and "◉ AGENT" not in lines(False)
    out = lines(True)
    assert "◈ web_fetch(url='x')" in out and "└ ok" in out and "◉ AGENT" in out and "✖ error: boom" in out


def test_hud_approval_is_a_framed_panel():
    from harness.messages import ToolCall
    from harness.tools.base import tool

    @tool
    def run_shell(command: str) -> str:
        """Run."""
        return ""
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=80, color_system=None, legacy_windows=False)
    ui = RichUI(console, spinner=False)
    ui.hud = True
    RichApprover(ui).show(ToolCall("1", "run_shell", {"command": "ls"}), run_shell)
    out = console.export_text()
    assert "APPROVAL" in out and "run_shell wants to run" in out and out.lstrip().startswith("╭")
