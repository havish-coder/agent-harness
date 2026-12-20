"""Lesson 22: the rich terminal UI, rendered into a recording console."""
import io

from rich.console import Console

from harness.messages import Message, Reply, ToolCall, Usage
from harness.tools.base import tool
from harness.tui.rich_ui import RichApprover, RichUI, short_args


def ui(width=80):
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=width,
                      color_system=None, legacy_windows=False)
    return RichUI(console, spinner=False), console


def test_streamed_markdown_is_rendered_and_not_printed_twice():
    r, console = ui()
    for piece in ["# Fixed\n\n", "The **subtotal** now ", "multiplies by `qty`."]:
        r("text_delta", piece)
    r("model_reply", Reply(Message("assistant", "x"), "end", Usage()))
    r.answer("# Fixed\n\nThe **subtotal** now multiplies by `qty`.")
    text = console.export_text()
    assert "Fixed" in text and "# Fixed" not in text          # a heading, not raw Markdown
    assert "**" not in text
    assert text.count("multiplies by qty") == 1                # streamed once, not repeated by answer()


def test_tool_calls_and_results_are_compact():
    r, console = ui()
    call = ToolCall("1", "read_file", {"path": "project/shop/cart.py"})
    r("tool_call", call)
    r("tool_result", (call, "\n".join(f"line {i}" for i in range(20))))
    r("tool_result", (call, "Error: FileNotFoundError: no file named 'x'"))
    text = console.export_text()
    assert "● read_file(path='project/shop/cart.py')" in text
    assert "└ line 0" in text and "line 3" in text and "line 4" not in text
    assert "16 more lines" in text and "Error: FileNotFoundError" in text


def test_short_args_cuts_long_values():
    out = short_args({"path": "a.py", "old_string": "x" * 200})
    assert out.startswith("path='a.py', old_string='xxx") and len(out) <= 70


def test_approver_shows_a_highlighted_diff_and_the_command():
    @tool
    def edit(path: str) -> str:
        """Edit."""
        return ""
    edit.preview = lambda path: "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new"
    r, console = ui()
    approver = RichApprover(ui=r)
    approver.show(ToolCall("1", "edit", {"path": "x"}), edit)

    @tool
    def run_shell(command: str) -> str:
        """Run."""
        return ""
    approver.show(ToolCall("2", "run_shell", {"command": "python -m pytest -q"}), run_shell)
    text = console.export_text()
    assert "? edit wants to run" in text and "-old" in text and "+new" in text
    assert "python -m pytest -q" in text


def test_questions_stop_the_spinner_a_subagent_call_started(monkeypatch):
    @tool
    def edit(path: str) -> str:
        """Edit."""
        return ""
    console = Console(file=io.StringIO(), force_terminal=True, width=80, color_system=None, legacy_windows=False)
    r = RichUI(console)
    seen = []
    monkeypatch.setattr(console, "input", lambda *a, **k: seen.append(r.status) or "y")

    def asks(ask):
        r("subagent", ("worker", "tool_call", ToolCall("1", "edit", {"path": "x"})))
        assert r.status is not None                       # the spinner is running, as in the real flow
        ask()
        assert seen and seen[-1] is None                  # and it was stopped before the prompt read a key
        seen.clear()
        r("model_call", None)
        assert r.status is not None                       # the next model call brings it back

    asks(lambda: RichApprover(ui=r)(ToolCall("1", "edit", {"path": "x"}), edit))
    asks(lambda: r.ask_choice("sure?", {"y": "yes"}))
    asks(lambda: r.ask_text("name?"))
    r.stop_spinner()


def test_math_is_rendered_while_streaming():
    r, console = ui()
    for piece in [r"The sum is $\sum_{i=1}^{n} i", r" = \frac{n(n+1)}{2}$, and $5 is a price."]:
        r("text_delta", piece)
    r("model_reply", Reply(Message("assistant", "x"), "end", Usage()))
    text = console.export_text()
    assert "∑ᵢ₌₁ⁿ i = (n(n + 1))/2" in text and "$5 is a price" in text and r"\frac" not in text


def test_long_stream_taller_than_terminal_is_printed_once():
    console = Console(file=io.StringIO(), record=True, force_terminal=True, height=10, width=60,
                      color_system=None, legacy_windows=False)
    r = RichUI(console, spinner=False)
    lines = [f"row-{i:03d} text" for i in range(100)]
    text = "\n\n".join(lines)                       # 100 paragraphs, far taller than 10 rows
    refreshes = 0
    for i in range(0, len(text), 7):
        r("text_delta", text[i:i + 7])
        r.last_render = 0.0
        r.live.refresh()                            # a real terminal refreshes while streaming
        refreshes += 1
    # a frame taller than the screen cannot be erased: it lands in the scrollback again and again
    assert len(console.export_text().splitlines()) <= refreshes * console.height   # (this also drops the frames)
    r("model_reply", Reply(Message("assistant", "x"), "end", Usage()))
    out = console.export_text()
    assert all(line in out for line in lines)                    # the final text is complete
    assert all(out.count(line) == 1 for line in lines[:90])      # printed once (the last frame adds 8 tail rows)
    r.answer(text)
    assert console.export_text().count("row-042 text") == 0      # answer() still suppressed


def test_a_quiet_stream_shows_how_long_the_tool_call_is_being_written():
    now = [100.0]
    console = Console(file=io.StringIO(), record=True, force_terminal=True, width=100, color_system=None, legacy_windows=False)
    r = RichUI(console, spinner=False, clock=lambda: now[0])
    r("text_delta", "First, let me create the HTML file...")
    now[0] += 2
    r.live.refresh()
    assert "writing" not in console.export_text(clear=False)          # a short pause is just a pause
    now[0] += 78                                                       # 80 s of silence
    r.live.refresh()
    assert "writing… 1m 20s (a tool call's arguments aren't shown until it's complete)" in console.export_text(clear=False)
    now[0] += 1
    r.live.refresh()
    assert "writing… 1m 21s" in console.export_text(clear=False)       # the time moves with no new text
    r("tool_call", ToolCall("1", "write_file", {"path": "a.html"}))
    out = console.export_text()
    assert r.live is None and "write_file" in out
    assert out.split("●")[0].rstrip().endswith("create the HTML file...")      # what stays on screen is the text, not the status (a recording keeps the erased frames above it)


def test_plain_ui_says_once_that_it_is_still_writing(monkeypatch, capsys):
    import time

    from harness.tui import plain
    monkeypatch.setattr(plain, "QUIET_AFTER", 0.05)
    ui = plain.PlainUI()
    ui("text_delta", "First, ")
    time.sleep(0.4)
    ui("tool_call", ToolCall("1", "write_file", {"path": "a.html"}))
    time.sleep(0.2)
    out = capsys.readouterr().out
    assert out.count("still writing") == 1 and out.index("still writing") < out.index("write_file")
    assert ui.timer is None
