"""Nets under a small model: a call typed as text is recovered, one reply can't flood the loop, and changed files get run."""
from harness.agent import MAX_CALLS_PER_REPLY, MAX_NUDGES, Agent
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.session import TODO_LINE, VERIFY_NUDGE
from harness.tools.base import tool
from tests.test_prompt_v2 import deploy, edit_file, run_shell
from tests.test_todo import make_session

ran: list[str] = []


@tool(read_only=True, subject=None)
def ping(n: int = 0) -> str:
    """Pretend read.

    Args:
        n: a number
    """
    ran.append(f"ping{n}")
    return f"pong{n}"


def agent(*replies, approve=None, tools=(ping, deploy)):
    ran.clear()
    return Agent(ScriptedProvider(list(replies) + [text("done")]), list(tools), "sys", stream=False, approve=approve)


def results(a):
    return [m.content for m in a.messages if m.role == "tool"]


# --- the prompt ---------------------------------------------------------------------------------------------

def test_the_todo_line_is_not_in_the_prompt(tmp_path, monkeypatch):
    assert TODO_LINE not in make_session(tmp_path, monkeypatch).agent.messages[0].content


# --- text calls ---------------------------------------------------------------------------------------------

def test_a_call_typed_as_text_is_recovered_and_run():
    for body in ('{"name": "ping", "arguments": {"n": 2}}', '```json\n{"function": "ping", "parameters": {"n": 2}}\n```',
                 '<tool_call>{"tool": "ping", "arguments": {"n": 2}}</tool_call>'):
        a = agent(text(body))
        events: list[str] = []
        a.on_event = lambda kind, data, events=events: events.append(kind)
        assert a.run("go") == "done" and results(a) == ["pong2"] and "recovered_call" in events
        assert a.messages[2].tool_calls[0].id and a.messages[2].content == ""


def test_no_arguments_key_means_no_arguments():
    a = agent(text('{"name": "ping"}'))
    a.run("go")
    assert results(a) == ["pong0"] and ran == ["ping0"]


def test_prose_around_the_json_is_not_recovered():
    a = agent(text('Sure! {"name": "ping", "arguments": {}}'))
    assert a.run("go") == 'Sure! {"name": "ping", "arguments": {}}' and results(a) == []


def test_an_unknown_tool_is_not_recovered():
    a = agent(text('{"name": "nuke", "arguments": {}}'))
    a.run("go")
    assert results(a) == [] and a.messages[2].tool_calls == []


def test_a_json_answer_is_not_recovered():
    for body in ('{"result": 3}', '{"name": "ping", "n": 1}', '{"name": "ping", "arguments": [1]}', '[{"name": "ping"}]'):
        a = agent(text(body))
        assert a.run("go") == body and results(a) == []


def test_a_recovered_call_still_needs_permission():
    a = agent(text('{"name": "deploy", "arguments": {"target": "prod"}}'), approve=lambda call, tool: False)
    a.run("go")
    assert a.denied and results(a)[0].startswith("The user denied")


# --- calls per reply ----------------------------------------------------------------------------------------

def test_calls_beyond_the_cap_get_an_error_and_every_call_is_answered():
    calls = [ToolCall(f"c{i}", "ping", {"n": i}) for i in range(MAX_CALLS_PER_REPLY + 3)]
    a = agent(tool_calls(*calls))
    a.run("go")
    out = [m for m in a.messages if m.role == "tool"]
    assert [m.tool_call_id for m in out] == [c.id for c in calls]
    assert len(ran) == MAX_CALLS_PER_REPLY
    assert results(a).count("Error: too many calls in one reply (11). Do at most 8 at a time; the first 8 ran.") == 3


def test_identical_calls_in_one_reply_run_once():
    a = agent(tool_calls(ToolCall("a", "ping", {"n": 1}), ToolCall("b", "ping", {"n": 1}), ToolCall("c", "ping", {"n": 2})))
    a.run("go")
    assert ran == ["ping1", "ping2"]
    by_id = {m.tool_call_id: m.content for m in a.messages if m.role == "tool"}
    assert by_id == {"a": "pong1", "b": "Same call as above; see its result.", "c": "pong2"}


# --- the verify nudge ---------------------------------------------------------------------------------------

@tool(read_only=True, subject=None)
def write_file(path: str) -> str:
    """Pretend write.

    Args:
        path: the file
    """
    return "wrote"


def verify(tmp_path, monkeypatch, request, *replies):
    s = make_session(tmp_path, monkeypatch, todo=False)
    from harness.tools.registry import ToolRegistry
    s.agent.tools = ToolRegistry([run_shell, edit_file, write_file, deploy])
    s.agent.approve, s.agent._approve_takes_decision = (lambda call, tool, decision=None: False), True
    s.agent.provider = ScriptedProvider(list(replies) + [text("done")] * (MAX_NUDGES + 1))
    s.agent.run(request)
    return s, sum(VERIFY_NUDGE in (m.content or "") for m in s.agent.messages)


def c(name, **args):
    return tool_calls(ToolCall(f"{name}{len(str(args))}", name, args))


def test_changed_but_never_run_is_nudged_once(tmp_path, monkeypatch):
    _, n = verify(tmp_path, monkeypatch, "fix app.py", c("edit_file", path="app.py"), text("fixed"), text("fixed again"))
    assert n == 1


def test_no_verify_nudge_when_it_ran_after_the_change_or_asked_only_to_write(tmp_path, monkeypatch):
    assert verify(tmp_path / "a", monkeypatch, "fix app.py", c("edit_file", path="a"), c("run_shell", command="ok"), text("fixed"))[1] == 0
    assert verify(tmp_path / "b", monkeypatch, "write app.py", c("write_file", path="a"), text("written"))[1] == 0
    assert verify(tmp_path / "c", monkeypatch, "explain app.py", text("it does x"))[1] == 0


def test_a_run_before_the_change_does_not_count(tmp_path, monkeypatch):
    assert verify(tmp_path, monkeypatch, "fix app.py", c("run_shell", command="ok"), c("edit_file", path="a"), text("fixed"))[1] == 1


def test_no_verify_nudge_after_a_denial(tmp_path, monkeypatch):
    s, n = verify(tmp_path, monkeypatch, "fix app.py", c("edit_file", path="a"), c("deploy", target="x"), text("done"))
    assert s.agent.denied and n == 0


def test_the_real_shells_fenced_results_are_read(tmp_path, monkeypatch):
    """The real run_shell's result reaches the model in <untrusted> tags; both checks looked only at the first characters, so a run that
    worked was nudged as never made and a failed one was never sent back (seen live in the web page)."""
    def go(folder, command):
        s = make_session(tmp_path / folder, monkeypatch, todo=False)
        s.agent.approve, s.agent._approve_takes_decision = (lambda call, tool, decision=None: True), True
        s.agent.provider = ScriptedProvider([c("write_file", path="a.txt", content="x"), c("run_shell", command=command)] + [text("done")] * (MAX_NUDGES + 1))
        s.agent.run("fix a.txt and run it")
        shell = next(m.content for m in s.agent.messages if m.tool_name == "run_shell")
        said = [m.content for m in s.agent.messages if m.role == "user"]
        return shell, sum(VERIFY_NUDGE in m for m in said), sum("The last command failed (exit 3)" in m for m in said)
    shell, unverified, failed = go("ok", "echo ok")
    assert shell.startswith("<untrusted") and "exit code 0" in shell and (unverified, failed) == (0, 0)
    shell, unverified, failed = go("bad", "exit 3")
    assert shell.startswith("<untrusted") and "exit code 3" in shell and failed == 1
