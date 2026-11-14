"""Scale S1: keep_alive, output speed, throttled rendering, LaTeX only for math."""
import io
import json

import httpx
from rich.console import Console

from harness import config
from harness.config import Settings
from harness.messages import Message, Usage
from harness.providers.ollama import OllamaProvider, from_ollama
from harness.session import MATH_RULE, Session
from harness.tui import rich_ui
from harness.tui.plain import PlainUI
from harness.tui.rich_ui import RichUI
from harness.workspace import Workspace


def test_keep_alive_is_sent_at_the_top_level_of_the_request():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "hi"}, "done": True})
    OllamaProvider(keep_alive="30m", transport=httpx.MockTransport(handler)).chat([Message.user("x")], [])
    assert seen[0]["keep_alive"] == "30m" and "keep_alive" not in seen[0]["options"]


def test_keep_alive_defaults_to_30m_and_reaches_the_provider(tmp_path, monkeypatch):
    assert Settings().keep_alive == "30m"
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    s = Session(Settings(save_chats=False, auto_memory="off", journal="off", file_history=False),
                Workspace(tmp_path), PlainUI(), lambda *a: True)
    assert s.make_provider(None).keep_alive == "30m"


def test_the_provider_reads_eval_duration_as_output_seconds():
    reply = from_ollama({"message": {"content": "hi"}, "eval_count": 100, "eval_duration": 2_000_000_000})
    assert reply.usage.output_seconds == 2.0 and reply.usage.speed() == " · 50 tok/s"


def test_usage_arithmetic_keeps_output_seconds():
    a, b = Usage(1, 10, output_seconds=1.0), Usage(2, 20, output_seconds=3.0)
    total = a.copy()
    total += b
    assert total.output_seconds == 4.0 and (total - a).output_seconds == 3.0
    assert Usage(1, 5).speed() == ""            # no timing: no speed shown


def test_math_rule_is_in_the_prompt_unless_the_style_is_latex(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    base = dict(save_chats=False, auto_memory="off", journal="off", file_history=False)
    default = Session(Settings(**base), Workspace(tmp_path), PlainUI(), lambda *a: True)
    latex = Session(Settings(output_style="latex", **base), Workspace(tmp_path), PlainUI(), lambda *a: True)
    assert MATH_RULE in default.prompt.text and MATH_RULE not in latex.prompt.text


def test_plain_output_renders_math_but_not_inside_code(capsys):
    ui = PlainUI()
    for piece in ["Area is $x", "^2$ here\n```py\ny = '$x^2$'\n``", "`\nlast $x^2$"]:
        ui("text_delta", piece)
    ui("model_reply", None)
    out = capsys.readouterr().out
    assert "Area is x² here" in out and "y = '$x^2$'" in out and "last x²" in out
    assert out.count("Area is") == 1


def test_rich_rerenders_at_most_every_100ms_and_ends_complete(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(rich_ui.time, "monotonic", lambda: clock[0])
    ui = RichUI(Console(file=io.StringIO(), highlight=False), spinner=False)
    renders = []
    monkeypatch.setattr(RichUI, "markdown", staticmethod(lambda text: renders.append(text) or text))
    for _ in range(1000):
        clock[0] += 0.0001                      # 1000 deltas in 0.1 s
        ui("text_delta", "w ")
    ui("model_reply", None)
    assert len(renders) <= 5 and renders[-1] == "w " * 1000


def test_plain_output_renders_a_multi_line_display_block(capsys):
    ui = PlainUI()
    ui("text_delta", "Hence:\n$$\n\\frac{1}{2} x^2\n$$\ndone\n```\n$$ raw\n```\n$$\n\\alpha")   # last block never closes
    ui("model_reply", None)
    out = capsys.readouterr().out
    assert "> ½x²" in out and "> α" in out and "$$ raw" in out and "\\frac" not in out and "\\alpha" not in out
