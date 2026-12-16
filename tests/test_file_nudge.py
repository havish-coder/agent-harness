"""What stays of follow-up F1: the prompt's coding loop, and todo nudges. Pasted code is saved by the harness now (follow-up F4, test_save_code.py)."""
from harness.agent import MAX_NUDGES
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from tests.test_todo import make_session


def test_todo_nudges_still_work(tmp_path, monkeypatch):
    items = [{"content": "a", "status": "pending"}]
    s = make_session(tmp_path, monkeypatch)
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("t1", "todo_write", {"todos": items})), text("ok")] + [text("ok")] * MAX_NUDGES)
    s.agent.run("a task with steps")
    assert s.agent.nudges == MAX_NUDGES


def test_prompt_has_the_coding_loop(tmp_path, monkeypatch):
    prompt = make_session(tmp_path, monkeypatch).agent.messages[0].content
    assert "write_file" in prompt and "background=true" in prompt and "Never paste a whole file" in prompt
