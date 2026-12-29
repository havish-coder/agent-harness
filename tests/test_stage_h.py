"""Stage H: an approved plan is built in one request, and recovery is a set of tools the model chooses (harness_help and four more). Fakes only: no model, no network."""
import pytest

from opengo.config import TYPES, Settings
from opengo.messages import Message, ToolCall
from opengo.plan import BUILD_REQUEST
from opengo.providers.fake import ScriptedProvider, text, tool_calls
from opengo.security.permissions import Rule
from opengo.session import EDIT_NUDGE, FAIL_NUDGE
from opengo.tools import base
from opengo.tools.recovery import HELP_MARK, NAMES, make_recovery_tools, playbook, py_files, run_check
from tests.test_plan import PLAN, propose
from tests.test_plan import make_session as plain_session


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test, or a later test file sees this one's."""
    monkeypatch.setattr(base, "SCALE", base.SCALE)


def make_session(tmp_path, monkeypatch, **kw):
    """(no tool search by default: the deferred tools are shown, so a test can call them)"""
    return plain_session(tmp_path, monkeypatch, **({"tool_search": "off"} | kw))


def build(tmp_path, monkeypatch, **kw):
    """A session in plan mode with plan_steps off (the default), a yes ready, and a split that fails the test if it is called."""
    s = make_session(tmp_path, monkeypatch, mode="plan", plan_steps=False, **kw)
    s.split_plan = lambda plan: pytest.fail("the plan was split")
    s.ui.answers = ["y"]
    return s


def call(s, name, **args):
    """A tool as the agent would run it (resolved, then invoked)."""
    c = ToolCall("c", name, args)
    tool, error = s.agent.tools.resolve(c)
    return error or s.agent.tools.invoke(tool, c.arguments)


def users(s):
    return [m.content for m in s.agent.messages if m.role == "user"]


# --- the build ----------------------------------------------------------------------------------------------------------

def test_the_setting_exists_and_is_off():
    assert Settings().plan_steps is False and "plan_steps" in TYPES


def test_a_yes_gives_one_build_request_and_the_todo_list_with_no_split(tmp_path, monkeypatch):
    s = build(tmp_path, monkeypatch)
    limit = s.agent.max_steps = 20      # a small limit of yours is raised for the build, and comes back
    propose(s)
    result = [m.content for m in s.agent.messages if m.role == "tool"][0]
    assert BUILD_REQUEST[:30] in result and "one at a time" not in result and "todo list has one item per plan point" in result and "harness_help" in result
    assert s.plan_size == 0 and s.plan_steps == [] and s.ui.plans == [PLAN.strip()]                    # shown without steps
    assert [i.content for i in s.todos.items][0].startswith("Edit shop/cart.py") and len(s.todos.items) == 3
    assert s.agent.max_steps == 80 and s.max_before == limit
    s.end_plan()
    assert s.agent.max_steps == limit and s.max_before is None


def test_a_plan_with_one_point_leaves_the_todo_list_to_the_model(tmp_path, monkeypatch):
    s = build(tmp_path, monkeypatch)
    assert "todo_write first" in s.approve_plan("Goal: x\n1. Write app.py", "y") and s.todos.items == []


def test_the_plan_written_as_an_answer_is_built_in_one_request_too(tmp_path, monkeypatch):
    s = build(tmp_path, monkeypatch)
    s.agent.stop_reason = "completed"
    first = s.after_plan(PLAN)
    assert first.startswith("Build the approved plan above") and s.permissions.mode == "default" and s.plan_size == 0 and len(s.todos.items) == 3


def test_plan_steps_on_still_splits(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", plan_steps=True)
    seen = []
    s.split_plan = lambda plan: seen.append(plan) or []
    s.ui.answers = ["y"]
    propose(s)
    assert seen and "one at a time" in [m.content for m in s.agent.messages if m.role == "tool"][0]


def test_the_nudges_say_where_to_get_help():
    assert "harness_help" in EDIT_NUDGE and "harness_help" in FAIL_NUDGE


# --- harness_help ---------------------------------------------------------------------------------------------------------

def test_the_help_tool_is_always_shown_and_the_others_are_visible(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    names = [t["name"] for t in s.agent.tools.schemas()]
    assert "harness_help" in names and all(n in names for n in NAMES)


def test_the_playbook_lists_the_tools_that_fit_the_failure_first():
    have = {*NAMES, "todo_write"}
    lines = playbook(have, "same error again").splitlines()
    assert lines[0].startswith(HELP_MARK) and lines[1].startswith("- search_error") and sum(x.startswith("- ") for x in lines) == 5
    assert playbook(have, "I broke the file").splitlines()[1].startswith("- undo_file")
    assert playbook(have, "syntax error").splitlines()[1].startswith("- a syntax error")
    assert "search_error" not in playbook({"undo_file"}, "same error")                                    # only the tools the model has


def test_asking_for_help_loads_the_deferred_tools(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, tool_search="on")
    assert not any(n in [t["name"] for t in s.agent.tools.schemas()] for n in NAMES)
    out = call(s, "harness_help", problem="going in circles")
    assert out.startswith(HELP_MARK) and "start_over" in out.splitlines()[1] and all(n in [t["name"] for t in s.agent.tools.schemas()] for n in NAMES)


def test_a_reply_asking_for_help_in_words_gets_the_playbook_once_in_three(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    s.agent.provider = ScriptedProvider([text("I'm stuck, harness help please"), text("Still stuck, I need harness help"), text("ok"), text("ok")])
    s.agent.run("do it")
    notes = [u for u in users(s) if HELP_MARK in u]
    assert len(notes) == 1 and notes[0].startswith("[Note from the harness:") and "search_error" in notes[0]
    s.agent.messages.append(Message("assistant", "harness help"))                                  # the 2nd reply since the note: not yet
    assert s.asked_for_help() is None
    s.agent.messages.append(Message("assistant", "harness help"))
    assert HELP_MARK in s.asked_for_help()                                                         # the 3rd


def test_the_same_failure_twice_adds_the_playbook_to_the_result_and_again_after_four_more(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)

    def missing(n):
        return tool_calls(ToolCall(f"r{n}", "read_file", {"path": "nope.txt", "offset": n}))
    s.agent.provider = ScriptedProvider([missing(1), missing(2), text("ok"), text("ok")])
    s.agent.run("read it")
    results = [m.content for m in s.agent.messages if m.role == "tool"]
    assert HELP_MARK not in results[0] and HELP_MARK in results[1] and "search_error" in results[1]
    s.help_wait = 3                                                                                  # four failures to go
    assert s.auto_help() == "" and s.auto_help() == "" and HELP_MARK in s.auto_help()


# --- check_command ----------------------------------------------------------------------------------------------------------

def project(tmp_path):
    (tmp_path / "app.py").write_text("import sys\nprint('hello', *sys.argv[1:])\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("raise ValueError('boom')\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.py").write_text("print('deep')\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.py").write_text("print(1)\n", encoding="utf-8")
    from opengo.workspace import Workspace
    return Workspace(tmp_path)


def test_check_command_passes_fails_and_runs_a_file_one_folder_down(tmp_path):
    ws = project(tmp_path)
    assert "node_modules/x.py" not in py_files(ws) and {"app.py", "sub/deep.py"} <= set(py_files(ws))
    allow = lambda c: True      # noqa: E731
    assert run_check(ws, "python app.py there", "prints hello there", allow).startswith("PASSED")
    assert run_check(ws, "python app.py there", "prints goodbye", allow).startswith("FAILED: it didn't print 'goodbye'")
    out = run_check(ws, "python bad.py", "", allow)
    assert out.startswith("FAILED: exit code 1") and "ValueError: boom" in out
    assert run_check(ws, "python sub/deep.py", "", allow).startswith("RAN: exit 0") and "deep" in run_check(ws, "python sub/deep.py", "", allow)
    assert "isn't one the harness can judge" in run_check(ws, "python app.py", "it works nicely", allow)


@pytest.mark.parametrize("command", [
    'python -c "print(1)"', "python -m http.server", "python app.py; rm x", "python app.py | cat", "python app.py > out.txt", "python app.py `id`", "python app.py $(id)",
    "python ../outside.py", "python /etc/x.py", "python missing.py", "python node_modules/x.py", "python bad.py\nrm x", "ls", "python app.py && ls",
])
def test_check_command_runs_only_python_files_of_the_folder(tmp_path, command):
    out = run_check(project(tmp_path), command, "", lambda c: True)
    assert out.startswith("Error: check_command runs only")


def test_check_command_asks_the_permission_check_and_obeys_a_no(tmp_path):
    asked = []
    assert run_check(project(tmp_path), "python app.py", "", lambda c: asked.append(c) or False).startswith("Error: the command isn't allowed here") and asked == ["python app.py"]


def test_check_command_is_a_run_shell_to_the_permission_rules(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    s.permissions.rules.append(Rule.parse("run_shell", "deny", "test"))
    (s.ws.root / "app.py").write_text("print('x')\n", encoding="utf-8")
    assert call(s, "check_command", command="python app.py").startswith("Error: the command isn't allowed")
    assert not s.agent.tools.get("check_command").is_read_only({}) and s.agent.tools.get("check_command").changes_project is False


def test_check_command_never_runs_outside_a_sandbox_in_use(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    (s.ws.root / "app.py").write_text("open('ran.txt', 'w').write('x')\n", encoding="utf-8")
    s.sandbox = object()                                    # a sandbox is in use: run_shell runs inside it, the clean folder wouldn't
    assert "sandbox is on" in call(s, "check_command", command="python app.py")
    s.sandbox, s.settings.sandbox = None, "on"              # required, but this machine has none: commands are off
    assert "sandbox is on" in call(s, "check_command", command="python app.py")


# --- undo_file --------------------------------------------------------------------------------------------------------------

def test_undo_file_puts_back_the_version_before_the_last_change(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files={"a.py": "one = 1\n"})
    call(s, "read_file", path="a.py")
    assert call(s, "write_file", path="a.py", content="one = 2\n").startswith("Overwrote")
    assert call(s, "undo_file", path="a.py").startswith("Put a.py back") and (s.ws.root / "a.py").read_text(encoding="utf-8") == "one = 1\n"
    assert call(s, "undo_file", path="a.py").startswith("Error: no change to a.py")                 # once


def test_undo_file_refuses_a_file_the_model_created_and_one_changed_since(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files={"a.py": "one = 1\n"})
    assert call(s, "write_file", path="new.py", content="x = 1\n").startswith("Created")
    assert "didn't exist before" in call(s, "undo_file", path="new.py") and (s.ws.root / "new.py").exists()
    call(s, "read_file", path="a.py")
    call(s, "write_file", path="a.py", content="one = 2\n")
    (s.ws.root / "a.py").write_text("one = 99  # the user\n", encoding="utf-8")
    assert "changed since your last write" in call(s, "undo_file", path="a.py") and "99" in (s.ws.root / "a.py").read_text(encoding="utf-8")
    assert call(s, "undo_file", path="../x.py").startswith("Error")                                 # outside the folder


def test_undo_file_asks_like_a_write_and_stays_in_the_file_history(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files={"a.py": "one = 1\n"}, file_history=True)
    t = s.agent.tools.get("undo_file")
    assert not t.is_read_only({}) and t.destructive and t.changes_project
    call(s, "read_file", path="a.py")
    call(s, "write_file", path="a.py", content="one = 2\n")
    call(s, "undo_file", path="a.py")
    assert s.history.turn is not None and s.history.turn.edits["a.py"].tools[-1] == "undo_file"


# --- search_error ----------------------------------------------------------------------------------------------------------

TRACE = 'Traceback (most recent call last):\n  File "C:\\Users\\someone\\secretproj\\minigit.py", line 3, in <module>\nValueError: carol broke minigit parsing\n'


def fake_web(s, monkeypatch, result="Search results\n1. Fix it\n   https://example.org\nUse web_fetch to read a result."):
    calls, t = [], s.agent.tools.get("web_search")
    monkeypatch.setattr(t, "fn", lambda query, max_results=8: calls.append(query) or result)
    return calls


def test_search_error_sends_only_the_cleaned_words(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files={"minigit.py": "x = 1\n"})
    calls = fake_web(s, monkeypatch)
    out = call(s, "search_error", error=TRACE, command="python minigit.py init")
    assert calls == ["python ValueError carol broke parsing"]                                       # no path, no project name (minigit), no line number
    assert out.startswith("Searched the web for: ") and "Fix it" in out and "Use web_fetch" not in out
    t = s.agent.tools.get("search_error")
    assert t.content_kind == "web" and not t.is_read_only({}) and t.changes_project is False        # untrusted result, asks like web_search


def test_search_error_refuses_what_cannot_be_searched_safely_or_is_denied(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    calls = fake_web(s, monkeypatch)
    assert call(s, "search_error", error="SystemExit: 3").startswith("Error: nothing in that error can be searched safely") and calls == []
    s.permissions.rules.append(Rule.parse("web_search", "deny", "test"))
    assert call(s, "search_error", error=TRACE).startswith("Error: the web search isn't allowed") and calls == []


# --- start_over -------------------------------------------------------------------------------------------------------------

def test_start_over_cuts_the_chat_back_to_the_build_request_and_keeps_files_todos_and_taint(tmp_path, monkeypatch):
    s = build(tmp_path, monkeypatch)
    s.permissions.taint.add("web", "web_fetch x")
    s.agent.provider = ScriptedProvider([
        tool_calls(ToolCall("p", "exit_plan_mode", {"plan": PLAN})),
        tool_calls(ToolCall("w", "write_file", {"path": "cart.py", "content": "x = 1\n"})),
        tool_calls(ToolCall("o", "start_over", {"what_went_wrong": "wrong design"})),
        text("ok"), text("ok"), text("ok")])
    s.agent.run("plan it")
    msgs = s.agent.messages
    assert not any(c.name in ("write_file", "start_over") for m in msgs for c in m.tool_calls)           # the tries are gone
    note = next(m.content for m in msgs if "you started over" in (m.content or ""))
    assert "write_file cart.py" in note and "wrong design" in note and "DIFFERENT approach" in note
    assert (s.ws.root / "cart.py").exists() and len(s.todos.items) == 3 and s.permissions.taint.active
    assert msgs[1].content == "plan it" and msgs[3].tool_name == "exit_plan_mode" and msgs[4].content == note


def test_start_over_is_refused_without_a_build_and_after_two(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert call(s, "start_over", what_went_wrong="x").startswith("Error: there is no build request")
    s.build_ref = s.agent.messages[0]
    assert call(s, "start_over", what_went_wrong="x").startswith("Starting over") and call(s, "start_over", what_went_wrong="y").startswith("Starting over")
    assert call(s, "start_over", what_went_wrong="z").startswith("Error: you already started over twice")


def test_a_sub_agent_cannot_start_the_main_chat_over(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    s.build_ref, s.actor = s.agent.messages[0], "helper"
    assert call(s, "start_over", what_went_wrong="x").startswith("Error: a sub-agent") and s.over is None


def test_a_compacted_away_build_request_means_no_start_over(tmp_path, monkeypatch):
    s = build(tmp_path, monkeypatch)
    propose(s)
    assert s.build_ref is not None
    s.agent.messages.remove(s.build_ref)
    assert call(s, "start_over", what_went_wrong="x").startswith("Error: there is no build request")
    assert s.over_notes() == []


def test_the_recovery_tools_are_the_ones_the_playbook_names():
    tools = make_recovery_tools(None, None, lambda p: "", lambda e, c: "", lambda c: True, lambda w: "")
    assert [t.name for t in tools] == ["harness_help", *NAMES] and tools[0].is_read_only({}) and not any(t.deferrable for t in tools[:1]) and all(t.deferrable for t in tools[1:])


