"""Follow-up F2: a call typed as text (qwen3:4b-instruct wrote write_file("...") in a code fence, claimed the files existed) is not an answer."""
import io

from rich.console import Console

from harness.agent import note_line
from harness.context.compact import FILES_LINE, files_line
from harness.messages import Message, Reply, ToolCall, Usage
from harness.providers.base import TextDelta
from harness.providers.fake import ScriptedProvider, text
from harness.session import TYPED_NUDGE
from harness.tui.rich_ui import RichUI
from tests.test_todo import make_session

# trimmed from the real chat (replies 5 and 16), without its code fence: in a fence the call would run for real (follow-up F3, test_typed_shell.py)
FAKE_WRITE = 'I will create the files.\n\nwrite_file("course-tracker.html", "<!DOCTYPE html>\\n<html>...</html>")\n'
FAKE_LIST = 'list_dir(".")\nThe files are created in the workspace root.'
EXPLAIN = "The helper looks like this:\n\n```python\ndef write_file(path, content):\n    self.write_file(path, content)\n```\nIt saves text."


def ask(tmp_path, monkeypatch, *replies):
    s = make_session(tmp_path, monkeypatch, todo=False)
    s.agent.provider = ScriptedProvider(list(replies))
    events = []
    s.agent.on_event = lambda kind, data: events.append((kind, data))
    answer = s.agent.run("hello there")
    return s, answer, [m.content for m in s.agent.messages if "you typed" in (m.content or "")], [d for k, d in events if k == "not_run"]


def test_a_typed_write_is_nudged_then_reported_without_changing_the_answer(tmp_path, monkeypatch):
    s, answer, notes, lines = ask(tmp_path, monkeypatch, text(FAKE_WRITE), text(FAKE_WRITE), text(FAKE_WRITE))
    assert len(notes) == 2 and "write_file(...)" in notes[0]          # told twice, then let go
    assert answer == FAKE_WRITE                                        # a UI that streamed it must not see different text
    assert len(lines) == 1 and "no file was written in this request" in lines[0] and "write_file(...)" in lines[0]
    assert s.agent.messages[-1].content == FAKE_WRITE + "\n\n" + lines[0]


def test_typed_reads_are_reported_as_not_checked(tmp_path, monkeypatch):
    reply = 'list_dir(".")\nglob("*.html")\nThe files exist.'
    s, answer, notes, lines = ask(tmp_path, monkeypatch, text(reply), text(reply), text(reply))
    assert answer == reply and lines == ["(harness: list_dir(...), glob(...) were typed as text, not run: what the reply says about the result was not checked.)"]


def test_a_typed_call_the_model_fixes_gets_no_line(tmp_path, monkeypatch):
    s, answer, notes, lines = ask(tmp_path, monkeypatch, text(FAKE_LIST), text("Nothing to do."))
    assert len(notes) == 1 and "list_dir(...)" in notes[0] and lines == []


def test_explaining_code_is_not_a_typed_call(tmp_path, monkeypatch):
    s, answer, notes, lines = ask(tmp_path, monkeypatch, text(EXPLAIN))
    assert notes == [] and lines == [] and answer == EXPLAIN


def test_a_nudge_shows_its_own_first_sentence():
    assert note_line(TYPED_NUDGE.format(names="write_file(...)")) == "you typed write_file(...) as text"
    assert note_line("[Note from the harness: your todo list still has unfinished items:\n- a\n]") == "your todo list still has unfinished items:"


# --- compaction's ground truth --------------------------------------------------------------------------------

def written(path, result):
    c = ToolCall("c" + path, "write_file", {"path": path, "content": "x"})
    return [Message("assistant", "", tool_calls=[c]), Message.tool_result(c, result)]


def test_the_summary_lists_only_files_a_tool_result_says_were_written():
    head = [Message.user("make a site"), *written("a.html", "wrote a.html"), *written("b.css", "Error: no")]
    assert files_line(head) == FILES_LINE + "a.html"
    assert files_line([Message.user("make a site"), Message("assistant", FAKE_WRITE)]) == FILES_LINE + "none"


# --- where the terminal prints the line --------------------------------------------------------------------

class Streaming(ScriptedProvider):
    """A provider that streams each scripted reply: its text in two chunks, then the Reply."""

    def stream(self, messages, tools):
        reply = self.chat(messages, [])
        content = reply.message.content
        yield TextDelta(content[:20])
        yield TextDelta(content[20:])
        yield reply


def test_the_terminal_prints_the_warning_after_a_reprinted_answer(tmp_path, monkeypatch):
    out = io.StringIO()
    ui = RichUI(Console(file=out, force_terminal=False, width=200), spinner=False)
    s = make_session(tmp_path, monkeypatch, todo=False)
    s.agent.stream, s.agent.finish_check, s.agent.on_event = True, None, ui
    cut = Reply(Message("assistant", "Here it is:\nwrite_file(\"a.html\", \"<p>"), "max_tokens", Usage())
    s.agent.provider = Streaming([cut, text("hi</p>\")\nDone.")])      # cut off, then continued: the joined answer is never what was streamed
    ui.answer(s.agent.run("make a page"))
    lines = [line for line in out.getvalue().splitlines() if line.strip()]
    assert lines[-1].strip().startswith("(harness: no file was written") and "Done." in "\n".join(lines[:-1])


def test_one_typed_tool_reads_was_not_were(tmp_path, monkeypatch):
    reply = 'list_dir(".")\nAll there.'
    s, answer, notes, lines = ask(tmp_path, monkeypatch, text(reply), text(reply), text(reply))
    assert lines[0].startswith("(harness: list_dir(...) was typed as text")


def test_a_typed_call_in_an_earlier_part_of_a_continued_reply_is_nudged(tmp_path, monkeypatch):
    part1 = Reply(Message("assistant", FAKE_WRITE), "max_tokens", Usage())
    s, answer, notes, lines = ask(tmp_path, monkeypatch, part1, text("That is all."), text("Fine."), text("Fine."))
    assert len(notes) >= 1 and "write_file(...)" in notes[0]
