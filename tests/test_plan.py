"""Lesson 45: plan mode. The agent looks and proposes; only the user's yes lets it change anything."""
import os

import pytest

from harness import config
from harness.commands import Send, load_commands
from harness.config import Settings
from harness.messages import ToolCall
from harness.plan import (
    CHOICES,
    IMPLEMENT,
    MAX_PLAN_CHARS,
    PLAN_RULE,
    latest_plan,
    make_plan_tools,
    plan_items,
    proven_steps,
    save_plan,
    slug,
    steps,
    title_of,
)
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.session import Session
from harness.tools.base import tool
from harness.tools.registry import ToolRegistry
from harness.tui.plain import PlainUI
from harness.workspace import Workspace

PLAN = """Goal: fix the subtotal bug.
1. Edit shop/cart.py: multiply price by quantity in subtotal().
2. Add a test in tests/test_cart.py for quantity 0.
   (it should expect ValueError)
3. Run the tests.
Unsure: whether quantity 0 should be allowed."""


# --- reading a plan ---------------------------------------------------------------------------------------------

def test_numbered_lines_at_the_margin_are_the_steps():
    assert steps(PLAN) == ["Edit shop/cart.py: multiply price by quantity in subtotal().", "Add a test in tests/test_cart.py for quantity 0.", "Run the tests."]


def test_indented_detail_bullets_and_prose_are_not_steps():
    assert steps("Goal\n- a bullet\n    1. deeply indented\nthen 2. in a sentence\n1) first\n2) second") == ["first", "second"]


def test_steps_are_short_clean_lines_and_limited():
    many = "\n".join(f"{n}. step {n}" for n in range(1, 30))
    assert len(steps(many)) == 20
    got = steps("1. do\x1b[31mit\x07 now")
    assert len(got) == 1 and got[0].startswith("do [31mit") and "\x1b" not in got[0] and "\x07" not in got[0]


def test_the_first_step_starts_in_progress():
    items = plan_items(PLAN)
    assert [i.status for i in items] == ["in_progress", "pending", "pending"] and plan_items("no numbered steps here") == []


def test_a_plan_is_named_by_its_first_heading_or_line():
    assert title_of("# Fix the cart\n1. x") == "Fix the cart" and title_of("\n\nGoal: do it\n") == "Goal: do it" and title_of("") == "plan"
    assert slug("Fix the Cart!! now") == "fix-the-cart-now" and slug("???") == "plan" and len(slug("x" * 100)) == 40


def test_plans_are_saved_in_the_given_folder_and_the_newest_is_found(tmp_path):
    first = save_plan(tmp_path / "plans", "# One\n1. a\n2. b")
    os.utime(first, (1, 1))
    second = save_plan(tmp_path / "plans", "# Two\n1. c\n2. d")
    path, body = latest_plan(tmp_path / "plans")
    assert path in (first, second) and body.endswith("\n") and latest_plan(tmp_path / "none") is None
    assert first.name.endswith("-one.md") and (second.name.endswith("-two.md"))


# --- the tool is there only in plan mode ------------------------------------------------------------------------------

def test_a_tool_can_be_shown_only_while_something_is_true():
    on = {"yes": False}

    @tool(read_only=True, enabled=lambda: on["yes"])
    def sometimes() -> str:
        """Only sometimes."""
        return "ran"

    registry = ToolRegistry([sometimes])
    assert registry.schemas() == []
    found, error = registry.resolve(ToolCall("1", "sometimes", {}))
    assert found is None and "isn't available right now" in error
    on["yes"] = True
    assert [s["name"] for s in registry.schemas()] == ["sometimes"] and registry.resolve(ToolCall("1", "sometimes", {}))[0] is sometimes


def test_unknown_tool_errors_list_only_the_available_ones():
    @tool(read_only=True, enabled=lambda: False)
    def hidden() -> str:
        """Hidden."""
        return ""

    @tool(read_only=True)
    def shown() -> str:
        """Shown."""
        return ""
    _, error = ToolRegistry([hidden, shown]).resolve(ToolCall("1", "nope", {}))
    assert "shown" in error and "hidden" not in error


def test_a_broken_switch_hides_the_tool():
    def broken():
        raise RuntimeError("x")

    @tool(read_only=True, enabled=broken)
    def t() -> str:
        """T."""
        return ""
    assert not t.is_enabled() and ToolRegistry([t]).schemas() == []


def test_the_plan_tool_is_read_only_so_plan_mode_allows_it():
    t = make_plan_tools(lambda p: "ok", lambda: True)[0]
    assert t.name == "exit_plan_mode" and t.is_read_only({}) and t.parameters["required"] == ["plan"] and "numbered steps" in t.description


# --- the session ---------------------------------------------------------------------------------------------------------

class Quiet(PlainUI):
    def __init__(self):
        super().__init__()
        self.answers, self.texts, self.questions, self.plans, self.warnings = [], [], [], [], []

    def __call__(self, kind, data):
        pass

    def ask_choice(self, question, options):
        self.questions.append((question, options))
        return self.answers.pop(0) if self.answers else ""

    def ask_text(self, question):
        return self.texts.pop(0) if self.texts else ""

    def show_plan(self, plan):
        self.plans.append(plan)

    def warn(self, text_):
        self.warnings.append(text_)

    def info(self, text_):
        pass


class NoApprover:
    pause = None

    def __call__(self, call, tool, decision=None):
        return True


def make_session(tmp_path, monkeypatch, mode="default", files=None, ui=None, **settings):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    for name, content in (files or {}).items():
        (root / name).write_text(content, encoding="utf-8")
    from harness.security.trust import set_trusted
    set_trusted(root, config.USER_DIR, True)
    base = {"save_chats": False, "auto_memory": "off", "journal": "off", "file_history": False, "permission_mode": mode, "plan_steps": True}  # the split-and-prove build; stage H's default has its own tests
    s = Session(Settings(**(base | settings)), Workspace(root), ui or Quiet(), NoApprover())
    s.agent.stream = False
    return s


def run(session, line):
    command, args = load_commands(session.ws.root).parse(line)
    return command.run(session, args)


def tool_names(s):
    return [t["name"] for t in s.agent.tools.schemas()]


def propose(s, plan=PLAN, *more):
    # (spare answers: an approved plan starts a todo list, and a list with open items is nudged before the model may finish)
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("p", "exit_plan_mode", {"plan": plan})), *(more or (text("ok"),) * 3)])
    return s.agent.run("plan it")


def test_the_tool_and_the_rule_exist_only_in_plan_mode(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert "exit_plan_mode" not in tool_names(s) and "plan mode" not in [p.name for p in s.prompt.parts]
    s.set_mode("plan")
    assert "exit_plan_mode" in tool_names(s) and PLAN_RULE in s.prompt.text and PLAN_RULE in s.agent.messages[0].content
    s.set_mode("default")
    assert "exit_plan_mode" not in tool_names(s) and PLAN_RULE not in s.agent.messages[0].content


def test_starting_in_plan_mode_has_both(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    assert "exit_plan_mode" in tool_names(s) and PLAN_RULE in s.prompt.text


def test_switching_between_other_modes_leaves_the_prompt_alone(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    before = s.prompt.text
    s.set_mode("accept-edits")
    assert s.prompt.text == before


def test_in_plan_mode_nothing_can_change_however_the_model_is_persuaded(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", files={"a.txt": "one\n"})
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("1", "write_file", {"path": "b.txt", "content": "x"}),
                                                   ToolCall("2", "run_shell", {"command": "echo hi > c.txt"})), text("ok")])
    s.agent.run("just do it")
    assert not (s.ws.root / "b.txt").exists() and not (s.ws.root / "c.txt").exists()
    results = [m.content for m in s.agent.messages if m.role == "tool"]
    assert all("plan mode is on" in r for r in results)


@pytest.mark.parametrize("key,mode", [("y", "default"), ("a", "accept-edits")])
def test_a_yes_from_the_user_changes_the_mode_and_the_prompt(tmp_path, monkeypatch, key, mode):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = [key]
    propose(s)
    assert s.permissions.mode == mode and s.ui.plans == [PLAN.strip()] and "exit_plan_mode" not in tool_names(s)
    result = [m.content for m in s.agent.messages if m.role == "tool"][0]
    assert f"permission mode is now '{mode}'" in result and "one at a time" in result
    assert s.ui.questions[0][1] == {k: v for k, v in CHOICES.items() if k != "e"} and PLAN_RULE not in s.agent.messages[0].content   # no editing in a terminal


def test_the_approved_plan_is_saved_and_shown_again_with_plan_show(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["y"]
    propose(s)
    saved = list(s.plans_dir.glob("*.md"))
    assert len(saved) == 1 and "Edit shop/cart.py" in saved[0].read_text(encoding="utf-8") and not saved[0].is_relative_to(s.ws.root)
    assert run(s, "/plan show") == PLAN.strip()
    again = make_session(tmp_path, monkeypatch)
    assert "saved" in run(again, "/plan show") and "Edit shop/cart.py" in run(again, "/plan show")


def test_an_approved_plan_starts_the_todo_list(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["a"]
    propose(s)
    assert [(i.content[:12], i.status) for i in s.todos.items] == [("Edit shop/ca", "in_progress"), ("Add a test i", "pending"), ("Run the test", "pending")]
    assert "its 3 steps one at a time" in [m.content for m in s.agent.messages if m.role == "tool"][0]


def test_a_plan_with_one_step_or_none_starts_no_list(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["y"]
    propose(s, "Goal: do the thing.\n1. just one step in the plan")
    assert s.todos.items == []


def test_the_list_is_not_started_when_the_todo_setting_is_off(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", todo=False)
    s.ui.answers = ["y"]
    propose(s)
    assert s.todos.items == [] and s.permissions.mode == "default"


@pytest.mark.parametrize("key", ["k", ""])
def test_no_or_no_answer_keeps_plan_mode(tmp_path, monkeypatch, key):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = [key]
    propose(s)
    assert s.permissions.mode == "plan" and "exit_plan_mode" in tool_names(s)
    result = [m.content for m in s.agent.messages if m.role == "tool"][0]
    assert "did not approve" in result and "still in plan mode" in result and not list(s.plans_dir.glob("*.md"))


def test_feedback_goes_back_to_the_model_in_the_users_words(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers, s.ui.texts = ["r"], ['use a "guard clause" instead']
    propose(s)
    result = [m.content for m in s.agent.messages if m.role == "tool"][0]
    assert "use a 'guard clause' instead" in result and "revise the plan" in result and s.permissions.mode == "plan"


def test_asking_for_feedback_but_saying_nothing_is_a_plain_no(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers, s.ui.texts = ["r"], [""]
    propose(s)
    assert "did not approve" in [m.content for m in s.agent.messages if m.role == "tool"][0]


def test_a_plan_the_user_cant_be_asked_about_is_an_error_not_an_approval(tmp_path, monkeypatch):
    class Mute(Quiet):
        """An interface with no way to ask."""
        ask_choice = None
        ask_text = None
        show_plan = None
    s = make_session(tmp_path, monkeypatch, mode="plan", ui=Mute())
    propose(s)
    assert s.permissions.mode == "plan" and "can't be shown to the user" in [m.content for m in s.agent.messages if m.role == "tool"][0]


def test_a_plan_that_is_too_short_or_too_long(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    propose(s, "ok")
    assert "too short to review" in [m.content for m in s.agent.messages if m.role == "tool"][0] and s.ui.plans == []
    s2 = make_session(tmp_path, monkeypatch, mode="plan")
    s2.ui.answers = ["k"]
    propose(s2, "1. step\n" * 2000)
    assert len(s2.ui.plans[0]) <= MAX_PLAN_CHARS + 60 and "the rest was cut" in s2.ui.plans[0]


def test_the_model_cannot_leave_plan_mode_by_itself(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["k"]                                         # the user says keep planning
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("1", "exit_plan_mode", {"plan": PLAN})), tool_calls(ToolCall("2", "write_file", {"path": "x.txt", "content": "y"})), text("ok")])
    s.agent.run("go")
    assert s.permissions.mode == "plan" and not (s.ws.root / "x.txt").exists()


def test_after_a_yes_changes_ask_as_the_new_mode_says(tmp_path, monkeypatch):
    asked = []
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.agent.approve = lambda call, tool, decision=None: asked.append(call.name) or True
    s.ui.answers = ["y"]
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("1", "exit_plan_mode", {"plan": PLAN})),
                                         tool_calls(ToolCall("2", "write_file", {"path": "x.txt", "content": "y"})), text("done"), text("done"), text("done")])
    s.agent.run("plan and do it")
    assert asked == ["write_file"] and (s.ws.root / "x.txt").exists()                  # default mode: it asked, and the (scripted) user said yes


def test_after_a_for_file_edits_run_without_asking(tmp_path, monkeypatch):
    asked = []
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.agent.approve = lambda call, tool, decision=None: asked.append(call.name) or True
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("1", "exit_plan_mode", {"plan": PLAN})),
                                         tool_calls(ToolCall("2", "write_file", {"path": "x.txt", "content": "y"})), text("done"), text("done"), text("done")])
    s.agent.run("plan and do it")
    assert asked == [] and (s.ws.root / "x.txt").exists()


def test_a_chat_that_read_untrusted_content_warns_before_the_approval(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.permissions.taint.sources.append("web_fetch http://example.com")
    s.ui.answers = ["k"]
    propose(s)
    assert any("may not trust" in w and "example.com" in w for w in s.ui.warnings)


def test_the_approval_is_in_the_audit_log(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", audit_log=True)
    s.ui.answers = ["y"]
    propose(s)
    entries = [line for line in s.audit_log.path.read_text(encoding="utf-8").splitlines() if '"plan"' in line or '"mode"' in line]
    assert any('"answer":"y"' in e.replace(" ", "") for e in entries) and any('"after":"default"' in e.replace(" ", "") for e in entries)


# --- a plan written as the answer (Lesson 58) --------------------------------------------------------------------------------

ANSWER = "Goal: fix the cart.\n\n1. Edit shop/cart.py: multiply by quantity\n2. Add a test for quantity 0\n3. Run the tests"


def plan_answer(s, answer=ANSWER):
    """Plan mode, and a model that writes its plan as its answer instead of calling exit_plan_mode."""
    s.agent.provider = ScriptedProvider([text(answer)])
    return s.agent.run("plan the fix")


@pytest.mark.parametrize("key,mode", [("y", "default"), ("a", "accept-edits")])
def test_a_plan_in_the_answer_is_offered_and_a_yes_asks_for_it_to_be_carried_out(tmp_path, monkeypatch, key, mode):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = [key]
    follow = s.after_plan(plan_answer(s))
    assert follow.startswith("Step 1 of 3") and "Edit shop/cart.py" in follow and "Add a test" not in follow and s.permissions.mode == mode and s.ui.plans == [ANSWER]
    assert [i.content for i in s.todos.items] == ["Edit shop/cart.py: multiply by quantity", "Add a test for quantity 0", "Run the tests"]
    assert len(list(s.plans_dir.glob("*.md"))) == 1


def test_revise_sends_the_users_words_back_in_plan_mode_and_keep_does_nothing(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers, s.ui.texts = ["r"], ["use a guard clause"]
    assert s.after_plan(plan_answer(s)) == "Revise your plan: use a guard clause" and s.permissions.mode == "plan"
    s.ui.answers = ["k"]
    assert s.after_plan(plan_answer(s)) is None and s.permissions.mode == "plan"
    s.ui.answers, s.ui.texts = ["r"], [""]                         # revise, then say nothing: nothing to send
    assert s.after_plan(plan_answer(s)) is None


def test_no_offer_outside_plan_mode_for_a_short_answer_or_after_exit_plan_mode(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert s.after_plan(plan_answer(s)) is None and s.ui.questions == []
    s.set_mode("plan")
    assert s.after_plan(plan_answer(s, "Which file do you mean?")) is None and s.ui.questions == []
    s.ui.answers = ["k"]
    propose(s, PLAN, text(ANSWER))                                   # it did call exit_plan_mode, then wrote the plan again
    assert s.after_plan(ANSWER) is None and len(s.ui.questions) == 1


def test_no_offer_when_the_request_did_not_finish(tmp_path, monkeypatch):
    """Stopped by you (Esc, Stop), by a limit or by an error: half a plan isn't offered for approval."""
    s = make_session(tmp_path, monkeypatch, mode="plan")
    for reason in ("interrupted", "max_steps", "error"):
        answer = plan_answer(s)
        s.agent.stop_reason = reason
        assert s.after_plan(answer) is None and s.ui.questions == []


class Editor(Quiet):
    """An interface that can edit text in place, as the web page can."""

    def ask_text(self, question, default=""):
        self.defaults = getattr(self, "defaults", []) + [default]
        return self.texts.pop(0) if self.texts else default


def test_the_plan_can_be_edited_where_the_interface_can_edit_text(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", ui=Editor())
    edited = ANSWER.replace("Add a test for quantity 0", "Add a test for a negative price")
    s.ui.answers, s.ui.texts = ["e", "y"], [edited]
    follow = s.after_plan(plan_answer(s))
    assert "e" in s.ui.questions[0][1] and s.ui.defaults == [ANSWER] and s.ui.plans == [ANSWER, edited]      # shown again after the edit
    assert follow.startswith("I edited your plan") and "negative price" in follow and s.permissions.mode == "default"
    assert "negative price" in next(s.plans_dir.glob("*.md")).read_text(encoding="utf-8")


def test_the_terminal_runs_the_follow_up_at_once(tmp_path, monkeypatch):
    """cli.run_turn: the plan is offered when the request ends, and "accept" carries it out in the same breath."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan", files={"cart.py": "x = 1\n"})
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([text(ANSWER), tool_calls(ToolCall("w", "write_file", {"path": "done.txt", "content": "ok"})),
                                         *(text("Done.") for _ in range(16))])
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan the fix")
    users = [m.content for m in s.agent.messages if m.role == "user" and m.checkpoint]
    assert users[0] == "plan the fix" and users[1].startswith("Step 1 of 3") and (s.ws.root / "done.txt").exists()


# --- the commands ----------------------------------------------------------------------------------------------------------

def test_plan_turns_plan_mode_on_and_off_and_remembers_where_it_came_from(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="accept-edits")
    said = run(s, "/plan")
    assert s.permissions.mode == "plan" and "plan mode on" in said
    assert "already on" in run(s, "/plan")
    assert run(s, "/plan off") == "plan mode is off: permission mode accept-edits" and s.permissions.mode == "accept-edits"
    assert run(s, "/plan off") == "plan mode isn't on"


def test_plan_off_without_a_mode_before_goes_to_default(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    assert run(s, "/plan exit") == "plan mode is off: permission mode default"


def test_plan_with_a_task_turns_it_on_and_sends_the_task(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    out = run(s, "/plan fix the cart bug")
    assert isinstance(out, Send) and str(out) == "fix the cart bug" and "plan mode on" in out.notice and s.permissions.mode == "plan"


def test_plan_show_with_nothing_says_how_to_start(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert "no plan yet" in run(s, "/plan show")


def test_the_mode_command_also_remembers_for_plan_off(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="accept-edits")
    run(s, "/mode plan")
    assert run(s, "/plan off").endswith("accept-edits")


def test_the_terminal_sends_what_the_command_returns(tmp_path, monkeypatch):
    from harness import cli
    s = make_session(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(cli, "run_turn", lambda session, watcher, message: sent.append(message))
    out = run(s, "/plan fix it")
    assert isinstance(out, cli.Send)                       # the loop in main() checks this type
    assert sent == []                                      # (main() itself is exercised by the manual check in the lesson)


def test_the_ui_shows_a_plan_and_asks_for_text(capsys, monkeypatch):
    ui = PlainUI()
    ui.show_plan("1. a\n2. b")
    assert "Proposed plan" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda prompt="": "  hello ")
    assert ui.ask_text("What?") == "hello"
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    assert ui.ask_text("What?") == ""


# --- plan mode for something new: look it up, then plan ------------------------------------------------------------------------

def test_the_web_asks_in_plan_mode_as_everywhere_and_changes_are_still_refused(tmp_path, monkeypatch):
    """The prompt said "you can read and search" and the permissions refused web_search: the model stalled, twice in one chat."""
    s = make_session(tmp_path, monkeypatch, mode="plan")
    tools = s.agent.tools

    def decide(name, **arguments):
        return s.permissions.decide(ToolCall("1", name, arguments), tools.get(name))
    for name, arguments in (("web_search", {"query": "how git stores objects"}), ("web_fetch", {"url": "https://git-scm.com/book"})):
        assert decide(name, **arguments).action == "ask"
    assert any("DuckDuckGo" in n for n in decide("web_search", query="x").notes)
    for name, arguments in (("write_file", {"path": "a.py", "content": "x"}), ("run_shell", {"command": "touch a"}), ("run_shell", {"command": "curl http://x.com"})):
        assert decide(name, **arguments).action == "deny", name
    s.permissions.taint.sources.append("a page")
    assert "carries data" in decide("web_fetch", url="https://x.com/?q=secret").reason              # a hidden instruction's way out stays watched


@pytest.mark.parametrize("plan", ["### Step 1: Make objects.py\ntext\n### Step 2: Make refs.py", "**1. Make objects.py**\n- detail\n\n**2. Make refs.py**",
                                  "Step 1. Make objects.py\nStep 2. Make refs.py", "1. **Make objects.py**\n2. **Make refs.py**", "## 1) Make objects.py\n## 2) Make refs.py"])
def test_steps_are_found_however_a_model_numbers_them(plan):
    assert steps(plan) == ["Make objects.py", "Make refs.py"]


IDEA = "I'll propose an idea for enhancing the current project. I suggest developing a smart course recommendation system. " * 3


def test_a_statement_is_not_offered_as_a_plan_the_model_is_asked_for_one(tmp_path, monkeypatch):
    """614 characters of "I'll propose an idea ..." were offered for approval as if they were a plan."""
    s = make_session(tmp_path, monkeypatch, mode="plan", todo=False)
    s.agent.provider = ScriptedProvider([text(IDEA), text(ANSWER)])
    s.ui.answers = ["k"]
    answer = s.agent.run("build a mini github, make a plan")
    assert answer == ANSWER and sum("isn't a plan yet" in m.content for m in s.agent.messages) == 1
    s.after_plan(answer)
    assert s.ui.plans == [ANSWER]
    s.agent.provider = ScriptedProvider([text(IDEA), text(IDEA)])                              # asked once, then left alone
    assert s.after_plan(s.agent.run("build a mini github, make a plan")) is None and s.ui.plans == [ANSWER]


def test_a_question_in_plan_mode_gets_an_answer_not_a_plan(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan", todo=False)
    for request, said in (("how does the cart work?", IDEA), ("build a shop", "Should it keep its data in a file or a database?")):
        s.agent.provider = ScriptedProvider([text(said)])
        assert s.agent.run(request) == said


def test_the_rule_says_what_to_do_for_something_new():
    assert "new" in PLAN_RULE and "web_search" in PLAN_RULE and "own folder" in PLAN_RULE and len(PLAN_RULE) < 900


def test_a_plan_sent_on_one_line_gets_its_lines_back(tmp_path, monkeypatch):
    r"""The model typed \n as two characters: eight steps were one."""
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["y"]
    propose(s, "1. Make objects.py\\n2. Make refs.py\\n3. Run the tests")
    assert s.ui.plans == ["1. Make objects.py\n2. Make refs.py\n3. Run the tests"] and len(s.todos.items) == 3


# --- one step per request (ADR 0068) --------------------------------------------------------------------------------------------

BUILD = "Goal: a tiny git.\n\n1. Write store.py\n   - objects are zlib files\n2. Write log.py\n\nUnsure: nothing."


SPLIT_PLAN = Session.split_plan


@pytest.fixture(autouse=True)
def plans_keep_their_own_steps(monkeypatch):
    """The split asks the model once more; the tests that aren't about it have no reply for that."""
    monkeypatch.setattr(Session, "split_plan", lambda self, plan: [])


def carry_out(tmp_path, monkeypatch, *replies, key="a", **settings):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan", **settings)
    s.ui.answers = [key]
    s.agent.provider = ScriptedProvider(list(replies))
    s.agent.approve = lambda call, tool, decision=None: True
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "build a tiny git")
    return s, [m.content for m in s.agent.messages if m.role == "user" and m.checkpoint]


def test_an_approved_plan_is_sent_a_step_at_a_time_then_checked_as_a_whole(tmp_path, monkeypatch):
    """Asked for a whole plan at once, the model wrote 5,000 tokens in one go, ran nothing and said it was "implemented and tested": 1 of 10 checks."""
    s, asked = carry_out(tmp_path, monkeypatch, text(BUILD), *ran("a.py"), *ran("b.py"), text("All checked."))
    assert len(asked) == 4 and asked[1].startswith("Step 1 of 2") and asked[2].startswith("Step 2 of 2") and asked[3].startswith("All 2 steps are done")
    assert "objects are zlib files" in asked[1] and "Unsure" not in asked[2] and "run_shell" in asked[1]            # a step keeps its details
    assert "Read the files from the earlier steps" in asked[2] and "Read the files" not in asked[1]
    assert s.next_step() is None and s.plan_size == 0


def test_the_tool_waits_for_the_steps_too(tmp_path, monkeypatch):
    s, asked = carry_out(tmp_path, monkeypatch, tool_calls(ToolCall("p", "exit_plan_mode", {"plan": BUILD})), text("Ready."), *ran("a.py"), *ran("b.py"), text("Checked."))
    told = next(m.content for m in s.agent.messages if m.role == "tool")
    assert "one at a time" in told and "Ready" in told and [a[:11] for a in asked[1:]] == ["Step 1 of 2", "Step 2 of 2", "All 2 steps"]


def test_a_step_must_run_what_it_changed(tmp_path, monkeypatch):
    s, _ = carry_out(tmp_path, monkeypatch, text(BUILD), tool_calls(ToolCall("w", "write_file", {"path": "store.py", "content": "x = 1\n"})),
                     text("Done and tested."), text("I can't."), *ran(), *ran("b.py"), text("Checked."))
    assert sum("didn't run them" in m.content for m in s.agent.messages) == 1


def test_a_refused_or_stopped_step_ends_the_plan(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers, infos = ["y"], []
    s.ui.info = infos.append
    assert s.after_plan(plan_answer(s)).startswith("Step 1 of 3") and [i.status for i in s.todos.items] == ["in_progress", "pending", "pending"]
    s.proved = lambda: True
    assert s.next_step().startswith("Step 2 of 3") and [i.status for i in s.todos.items] == ["completed", "in_progress", "pending"]
    s.agent.stop_reason, s.agent.denied = "completed", True
    assert s.next_step() is None and s.next_step() is None and s.plan_steps == [] and any("stopped at step 2 of 3" in i for i in infos)
    s.agent.provider = ScriptedProvider([text("hi")])
    s.agent.run("something else")
    assert s.next_step() is None                                        # your next message is yours


def test_an_edited_plan_without_steps_is_still_carried_out(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers, s.ui.texts = ["e", "y"], ["Just write hello.txt with a greeting in it."]
    follow = s.after_plan(plan_answer(s))
    assert follow.startswith("I edited your plan") and follow.endswith(IMPLEMENT) and s.next_step() is None


# --- small steps that can be proved ----------------------------------------------------------------------------------------------

SPLIT = """Here are the steps:
minigit.py | add the init command, which makes .minigit/objects | `python minigit.py init`
1. minigit.py | add hash-object with SHA-1 | python minigit.py hash-object a.txt | head -1
FILE | store.py | add compression | python store.py
minigit.py | a line without a command
FILE | add something to no file in particular | python x.py"""


def test_the_models_lines_become_steps_and_the_rest_is_left_out():
    got = proven_steps(SPLIT)
    assert [line for line, _ in got] == ["minigit.py: add the init command, which makes .minigit/objects", "minigit.py: add hash-object with SHA-1", "store.py: add compression"]
    assert got[0][1] == "File: minigit.py\nAdd: add the init command, which makes .minigit/objects\nProve it with: python minigit.py init"
    assert got[1][1].endswith("python minigit.py hash-object a.txt | head -1")


def ran(path="store.py"):
    """One step done properly: a file written, then a command that succeeds."""
    return [tool_calls(ToolCall("w" + path, "write_file", {"path": path, "content": "x = 1\n"})), tool_calls(ToolCall("r" + path, "run_shell", {"command": "true"})), text("Done.")]


def test_topics_are_split_into_steps_that_are_proved(tmp_path, monkeypatch):
    """"2. Object types", "4. Data structures": five steps, "I need to implement ..." five times, and no file at the end."""
    monkeypatch.setattr(Session, "split_plan", SPLIT_PLAN)
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["a"]
    s.agent.approve = lambda call, tool, decision=None: True
    s.agent.provider = ScriptedProvider([text(BUILD), text(SPLIT), *ran("minigit.py"), *ran("minigit.py"), *ran("store.py"), text("All checked.")])
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "build a tiny git")
    asked = [m.content for m in s.agent.messages if m.role == "user" and m.checkpoint]
    assert [a[:11] for a in asked[1:]] == ["Step 1 of 3", "Step 2 of 3", "Step 3 of 3", "All 3 steps"] and "Prove it with: python minigit.py init" in asked[1]


def test_a_step_without_proof_comes_back_once(tmp_path, monkeypatch):
    s, asked = carry_out(tmp_path, monkeypatch, text(BUILD), text("I need to implement this."), text("It is done."),          # nothing written, nothing run: told once
                         text("Still nothing."), *ran(), *ran("b.py"), text("All checked."))
    assert sum("nothing happened in this step" in m.content for m in s.agent.messages) == 2              # in the step, and in its second try
    assert asked[1].startswith("Step 1 of 2") and asked[2].startswith("Step 1 of 2 isn't proved yet") and asked[3].startswith("Step 2 of 2") and len(asked) == 5


def test_the_split_is_used_only_when_it_is_better(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    for said in ("I can't do that.", "a.py | one thing | python a.py"):
        s.agent.provider = ScriptedProvider([text(said)])
        assert SPLIT_PLAN(s, BUILD) == []
    s.agent.provider = ScriptedProvider([])               # the model server is gone
    assert SPLIT_PLAN(s, BUILD) == []


# --- S8: "accept file edits" for the plan only ---------------------------------------------------------------------------

def watch_modes(s):
    """The permission mode at the start of every request the agent runs."""
    seen, real = [], s.agent.run

    def run_(message, *a, **k):
        seen.append(s.permissions.mode)
        return real(message, *a, **k)
    s.agent.run = run_
    return seen


def test_after_the_plan_ends_the_mode_goes_back_to_default_but_every_step_ran_with_the_approved_one(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan")
    seen = watch_modes(s)
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([text(ANSWER), *(text("Done.") for _ in range(16))])
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan the fix")
    assert seen[0] == "plan" and set(seen[1:]) == {"accept-edits"} and len(seen) >= 3         # the steps and the last check
    assert s.permissions.mode == "default" and s.settings.permission_mode == "default"


def test_a_plan_with_no_steps_still_runs_its_implement_request_with_the_approved_mode(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan")
    seen = watch_modes(s)
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([text("Goal: tidy up\n\n- delete the old file\n- rename the folder\n- fix the imports"), text("Done.")])
    monkeypatch.setattr("harness.session.looks_like_plan", lambda answer: True)
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan it")
    assert seen == ["plan", "accept-edits"] and s.permissions.mode == "default"


def test_a_plan_approved_inside_a_turn_with_exit_plan_mode_also_ends(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("p", "exit_plan_mode", {"plan": PLAN})), *(text("ok") for _ in range(16))])
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan it")
    assert s.permissions.mode == "default"


@pytest.mark.parametrize("before, after", [("accept-edits", "accept-edits"), ("bypass", "accept-edits"), ("default", "default")])
def test_it_never_goes_to_a_looser_mode_than_the_one_before_the_plan(tmp_path, monkeypatch, before, after):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode=before)
    s.enter_plan()
    s.ui.answers = ["a"]
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("p", "exit_plan_mode", {"plan": PLAN})), *(text("ok") for _ in range(16))])
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan it")
    assert s.permissions.mode == after


def test_a_mode_the_user_chose_meanwhile_stays(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.approve_plan(PLAN, "a")
    s.set_mode("bypass")
    s.end_plan()
    assert s.permissions.mode == "bypass"


@pytest.mark.parametrize("how", ["escape", "error", "refusal"])
def test_stopping_the_plan_also_goes_back(tmp_path, monkeypatch, how):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from harness import cli
    s = make_session(tmp_path, monkeypatch, mode="plan")
    s.ui.answers = ["a"]
    calls = []
    real = s.agent.run

    def run_(message, *a, **k):
        calls.append(message)
        if len(calls) == 1:
            return real(message, *a, **k)
        if how == "escape":
            raise KeyboardInterrupt
        if how == "refusal":
            answer = real(message, *a, **k)
            s.agent.denied = True
            return answer
        return real(message, *a, **k)                                  # the provider has no reply left: a ProviderError
    s.agent.run = run_
    s.agent.provider = ScriptedProvider([text(ANSWER)] + ([text("Done.")] if how == "refusal" else []))
    cli.run_turn(s, SimpleNamespace(watching=nullcontext), "plan the fix")
    assert len(calls) >= 2 and s.permissions.mode == "default"
