"""Follow-up F1: a model that answers a file request with pasted code is sent back once to save it."""
from harness.agent import MAX_NUDGES
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from tests.test_todo import make_session

CODE = "```python\n" + "\n".join(f"x{i} = {i}" for i in range(30)) + "\n```"
ASK = "make a python file that animates waves"
NUDGE = "you put code in your answer but didn't save it"


def run(tmp_path, monkeypatch, request, *replies, **settings):
    s = make_session(tmp_path, monkeypatch, **settings)
    s.agent.provider = ScriptedProvider(list(replies) + [text("done")] * (MAX_NUDGES + 1))
    s.agent.run(request)
    return s, [m.content for m in s.agent.messages if m.role == "user" and NUDGE in (m.content or "")]


def test_code_answer_to_a_file_request_is_nudged(tmp_path, monkeypatch):
    _, nudges = run(tmp_path, monkeypatch, ASK, text(CODE))
    assert len(nudges) == 1 and "program.py" in nudges[0]


def test_nudged_only_once_per_request(tmp_path, monkeypatch):
    _, nudges = run(tmp_path, monkeypatch, ASK, text(CODE), text(CODE))
    assert len(nudges) == 1


def test_no_nudge_when_explaining(tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, "explain this code", text(CODE))[1] == []


def test_no_nudge_for_a_short_snippet(tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, ASK, text("```python\nprint(1)\n```"))[1] == []


def test_no_nudge_after_write_file_ran(tmp_path, monkeypatch):
    write = tool_calls(ToolCall("w1", "write_file", {"path": "a.py", "content": "print(1)\n"}))
    s, nudges = run(tmp_path, monkeypatch, ASK, write, text(CODE), mode="accept-edits")
    assert nudges == [] and (s.ws.root / "a.py").exists()


def test_no_nudge_after_a_denied_call(tmp_path, monkeypatch):
    write = tool_calls(ToolCall("w1", "write_file", {"path": "a.py", "content": "print(1)\n"}))    # the test approver refuses
    s = make_session(tmp_path, monkeypatch)
    s.agent.approve = lambda call, tool, decision=None: False
    s.agent.provider = ScriptedProvider([write, text(CODE), text("done")])
    s.agent.run(ASK)
    assert s.agent.denied and not any(NUDGE in (m.content or "") for m in s.agent.messages)


def test_todo_nudges_still_work(tmp_path, monkeypatch):
    items = [{"content": "a", "status": "pending"}]
    s = make_session(tmp_path, monkeypatch)
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("t1", "todo_write", {"todos": items})), text("ok")] + [text("ok")] * MAX_NUDGES)
    s.agent.run("a task with steps")
    assert s.agent.nudges == MAX_NUDGES


def test_prompt_has_the_coding_loop(tmp_path, monkeypatch):
    prompt = make_session(tmp_path, monkeypatch).agent.messages[0].content
    assert "write_file" in prompt and "background=true" in prompt and "Never paste a whole file" in prompt
