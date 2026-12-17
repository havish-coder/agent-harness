"""Upgrade U17: the coding loop in the prompt, the snapshot cap, the failed-run and wider unsaved-code nudges, the search budget."""
from harness.agent import MAX_NUDGES, Agent
from harness.context.tokens import estimate_tokens
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.session import SNAPSHOT_TOKENS, capped_snapshot
from harness.tools.base import tool
from harness.tools.registry import ToolRegistry
from harness.workspace import Workspace
from tests.test_todo import make_session

# The prompt before U17 with the same settings (tests.test_todo.make_session, an empty workspace, window 8,192): measured by building a Session
# on the old code and counting estimate_tokens of agent.messages[0].content.
OLD_TOKENS = 608
CODE = "```python\n" + "\n".join(f"x{i} = {i}" for i in range(30)) + "\n```"
FAILED = "The last command failed"


@tool(read_only=True, subject=None, content_kind="command")          # fenced for the model, as the real one is
def run_shell(command: str) -> str:
    """Pretend shell.

    Args:
        command: the command
    """
    return "exit code 3 (failure) · 0.1 s · in .\n--- stderr ---\nboom" if "bad" in command else "exit code 0 (success) · 0.1 s"


@tool(read_only=True, subject=None)
def edit_file(path: str) -> str:
    """Pretend edit.

    Args:
        path: the file
    """
    return "edited"


@tool(subject=None)
def deploy(target: str) -> str:
    """Pretend change: needs approval, which the test approver refuses.

    Args:
        target: where
    """
    return "deployed"


@tool(read_only=True, subject=None)
def web_search(query: str) -> str:
    """Pretend search.

    Args:
        query: the words
    """
    return "results"


def run(tmp_path, monkeypatch, request, *replies):
    s = make_session(tmp_path, monkeypatch, todo=False)
    s.agent.tools = ToolRegistry([run_shell, edit_file, web_search, deploy])
    s.agent.approve, s.agent._approve_takes_decision = (lambda call, tool, decision=None: False), True        # nobody approves a change
    s.agent.provider = ScriptedProvider(list(replies) + [text("done")] * (MAX_NUDGES + 1))
    s.agent.run(request)
    return s, [m.content for m in s.agent.messages if m.role == "user" and FAILED in (m.content or "")]


def call(name, **args):
    return tool_calls(ToolCall(f"{name}-{len(str(args))}", name, args))


# --- the prompt -----------------------------------------------------------------------------------------

def test_the_prompt_has_the_loop_and_the_machine_facts(tmp_path, monkeypatch):
    prompt = make_session(tmp_path, monkeypatch).agent.messages[0].content
    for words in ("How you work:", "1. Look:", "ollama list", "2. Do:", "Never paste a whole file", "3. Check:", "up to 3 tries",
                  "background=true", "4. Report:", "delegate(agent='explore')", "context_for"):
        assert words in prompt
    assert "Python 3." in prompt or "# Environment" in prompt


def test_the_loop_leaves_out_tools_that_are_off(tmp_path, monkeypatch):
    prompt = make_session(tmp_path, monkeypatch, todo=False, graph=False, subagents=False).agent.messages[0].content
    assert "todo_write" not in prompt and "delegate" not in prompt and "context_for" not in prompt and "write_file" in prompt


def test_the_prompt_is_smaller_than_before(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert estimate_tokens(s.agent.messages[0].content) < OLD_TOKENS


def test_how_you_work_is_required(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    s.context.window = 300                                    # nothing optional fits
    built = s.build_prompt()
    assert "How you work:" in built.text


# --- the snapshot -----------------------------------------------------------------------------------------

def test_the_snapshot_counts_files_in_folders_and_stays_in_budget(tmp_path):
    (tmp_path / "tests").mkdir()
    for i in range(78):
        (tmp_path / "tests" / f"test_{i}.py").write_text("x", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "a.js").write_text("x", encoding="utf-8")
    for i in range(300):
        (tmp_path / f"a_long_file_name_number_{i}.txt").write_text("x", encoding="utf-8")
    out = capped_snapshot(Workspace(tmp_path), SNAPSHOT_TOKENS)
    assert out.startswith("tests/ (78 files)") and "node_modules" not in out
    assert estimate_tokens(out) <= SNAPSHOT_TOKENS + 15 and out.endswith("use list_dir)")
    assert capped_snapshot(Workspace(tmp_path / "tests"), 50).count("\n") < 20
    (tmp_path / "empty").mkdir()
    assert capped_snapshot(Workspace(tmp_path / "empty"), 50) == "(empty)"


# --- the failed-run nudge -----------------------------------------------------------------------------------

def test_a_failed_command_left_alone_is_nudged_once(tmp_path, monkeypatch):
    s, nudges = run(tmp_path, monkeypatch, "check it", call("run_shell", command="bad"), text("it failed"), text("still failed"))
    assert len(nudges) == 1 and "(exit 3)" in nudges[0] and "edit_file" in nudges[0]
    assert s.agent.nudges == 1


def test_a_timeout_is_nudged(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, todo=False)
    c = ToolCall("r1", "run_shell", {"command": "sleep 99"})
    from harness.messages import Message
    s.agent.messages += [Message.user("go"), Message("assistant", "", [c]), Message.tool_result(c, "TIMED OUT after 120 s; stopped")]
    s.agent.turn_start = len(s.agent.messages) - 3
    assert "timed out" in s.failed_run()


def test_no_failed_run_nudge_after_an_edit_or_a_rerun_or_success(tmp_path, monkeypatch):
    for follow in (call("edit_file", path="a.py"), call("run_shell", command="good")):
        _, nudges = run(tmp_path / follow.message.tool_calls[0].name, monkeypatch, "check it", call("run_shell", command="bad"), follow, text("done"))
        assert nudges == []
    assert run(tmp_path / "ok", monkeypatch, "check it", call("run_shell", command="good"), text("done"))[1] == []


def test_no_failed_run_nudge_after_a_denial(tmp_path, monkeypatch):
    s, nudges = run(tmp_path, monkeypatch, "check it", call("run_shell", command="bad"), call("deploy", target="prod"), text("done"))
    assert s.agent.denied and nudges == []


# --- the wider unsaved-code nudge --------------------------------------------------------------------------

def unsaved(tmp_path, monkeypatch, request):
    s = make_session(tmp_path, monkeypatch, todo=False)
    s.agent.provider = ScriptedProvider([text(CODE), text("done")])
    asked = []
    s.agent.approve = lambda call, tool, decision=None: asked.append(call.name) or True
    s.agent.run(request)
    return asked == ["write_file"]            # the harness saves what the model only showed (follow-up F4)


def test_code_for_any_creation_request_is_saved_whatever_the_noun(tmp_path, monkeypatch):
    for n, ask in enumerate(("create a plugin for the editor", "build me a landing page", "implement a trie in C++", "generate a tool that lists ports")):
        assert unsaved(tmp_path / str(n), monkeypatch, ask), ask


def test_code_in_the_answer_to_a_question_is_not_saved(tmp_path, monkeypatch):
    for n, ask in enumerate(("explain how the plugin loader works", "show me what the build script does", "how does the writer create files?")):
        assert not unsaved(tmp_path / str(n), monkeypatch, ask), ask


# --- the search budget ----------------------------------------------------------------------------------------

def test_the_search_note_comes_with_the_third_search_only(tmp_path, monkeypatch):
    replies = [call("web_search", query=f"q{i}") for i in range(5)]
    s, _ = run(tmp_path, monkeypatch, "find out", *replies)
    results = [m.content for m in s.agent.messages if m.role == "tool"]
    assert [("You have searched 3 times" in r) for r in results] == [False, False, True, False, False]


def test_the_search_count_restarts_with_each_request(tmp_path, monkeypatch):
    s, _ = run(tmp_path, monkeypatch, "one", call("web_search", query="a"), call("web_search", query="b"))
    s.agent.provider = ScriptedProvider([call("web_search", query="c"), text("done")])
    s.agent.run("two")
    assert not any("searched 3 times" in (m.content or "") for m in s.agent.messages)


def test_the_agent_alone_counts_searches():
    a = Agent(ScriptedProvider([call("web_search", query="1"), call("web_search", query="2"), call("web_search", query="3"), text("ok")]),
              [web_search], "sys")
    a.run("go")
    assert a.searches == 3


# --- an empty journal skeleton is not untrusted content ---------------------------------------------------------

def test_an_empty_journal_skeleton_does_not_taint_but_real_content_still_does(tmp_path, monkeypatch):
    from harness.journal import EMPTY, Journal
    from tests.test_journal import VALID
    from tests.test_journal import make_session as journal_session
    empty = journal_session(tmp_path / "a", monkeypatch, journal_text=Journal(EMPTY), trusted=False)
    assert empty.journal_doc is None and not empty.permissions.taint.active
    real = journal_session(tmp_path / "b", monkeypatch, journal_text=VALID, trusted=False)
    assert real.journal_doc is not None and real.permissions.taint.active
