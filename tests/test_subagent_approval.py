"""`subagent_approval: "parent"`: the main agent's model answers a sub-agent's routine permission questions."""
import pytest

from harness import config
from harness.agents import REVIEW_SYSTEM
from harness.config import Settings, check_layer
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.security.trust import set_trusted
from harness.session import Session
from harness.tui.plain import PlainUI
from harness.web.server import event_json
from harness.workspace import Workspace


class Quiet(PlainUI):
    def __init__(self):
        super().__init__()
        self.events = []

    def __call__(self, kind, data):
        self.events.append((kind, data))

    def info(self, text_):
        pass


class Human:
    pause = None

    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def __call__(self, call, tool, decision=None):
        self.asked.append(call.name)
        return self.answer


def make(tmp_path, monkeypatch, human="default", **settings):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    set_trusted(root, config.USER_DIR, True)
    base = {"save_chats": False, "auto_memory": "off", "journal": "off", "todo": False, "subagent_approval": "parent"}
    human = Human() if human == "default" else human
    s = Session(Settings(**(base | settings)), Workspace(root), Quiet(), human)
    s.agent.stream = False
    return s, human


def run(s, *replies):
    """Parent, sub-agent and reviewer take replies from one script, in the order they ask."""
    model = s.provider.inner = ScriptedProvider(list(replies))
    s.agent.run("go")
    return model


DELEGATE = tool_calls(ToolCall("d", "delegate", {"agent": "worker", "task": "write app.js"}))


def write(path="app.js"):
    return tool_calls(ToolCall("w", "write_file", {"path": path, "content": "let x = 1;\n"}))


def reviews(model):
    return sum(1 for messages, _ in model.requests if messages[0].content == REVIEW_SYSTEM)


def test_a_routine_write_is_approved_by_the_main_agent_and_the_human_is_not_asked(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch)
    model = run(s, DELEGATE, write(), text("APPROVE"), text("done"), text("ok"))
    assert (s.ws.root / "app.js").read_text() == "let x = 1;\n" and human.asked == [] and reviews(model) == 1
    prompt = next(m[0][1].content for m in model.requests if m[0][0].content == REVIEW_SYSTEM)
    assert "worker" in prompt and "write app.js" in prompt and "write_file" in prompt and "let x = 1;" in prompt
    assert ("subagent_approval", (True, "main agent approved write_file(app.js) for worker")) in s.ui.events


def test_a_denial_reaches_the_sub_agent_as_the_main_agents_words_and_nothing_is_written(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch)
    model = run(s, DELEGATE, write(), text("DENY: use const, not let"), text("done"), text("ok"))
    assert not (s.ws.root / "app.js").exists() and human.asked == []
    result = [m.content for m in model.requests[3][0] if m.role == "tool"][-1]
    assert "main agent" in result and "The main agent said: use const, not let" in result and "The user" not in result
    assert not any(k in ("tool_denied", "tool_refused") for k, _ in s.ui.events)      # a sub-agent's refusals never reach the screen as "you said no"


def test_a_protected_path_goes_to_the_human_and_the_main_agent_is_not_asked(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch)
    model = run(s, DELEGATE, write(".git/hooks/x"), text("done"), text("ok"))
    assert human.asked == ["write_file"] and reviews(model) == 0


def test_after_untrusted_content_the_human_is_asked(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch)
    s.permissions.taint.add("web", "https://example.com")
    model = run(s, DELEGATE, write(), text("done"), text("ok"))
    assert human.asked == ["write_file"] and reviews(model) == 0


def test_a_parent_approval_adds_no_rule(tmp_path, monkeypatch):
    s, _ = make(tmp_path, monkeypatch)
    before = list(s.permissions.rules)
    run(s, DELEGATE, write(), text("APPROVE"), text("done"), text("ok"))
    assert s.permissions.rules == before


def test_an_unclear_answer_falls_back_to_the_human(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch)
    model = run(s, DELEGATE, write(), text("Hmm, maybe? APPROVE"), text("done"), text("ok"))
    assert human.asked == ["write_file"] and reviews(model) == 1 and (s.ws.root / "app.js").exists()


def test_a_failing_review_falls_back_to_the_human(tmp_path, monkeypatch):
    class Down(ScriptedProvider):
        def chat(self, messages, tools):
            if messages[0].content == REVIEW_SYSTEM:
                raise RuntimeError("down")
            return super().chat(messages, tools)
    s, human = make(tmp_path, monkeypatch)
    s.provider.inner = Down([DELEGATE, write(), text("done"), text("ok")])
    s.agent.run("go")
    assert human.asked == ["write_file"] and (s.ws.root / "app.js").exists()


def test_without_a_human_a_protected_write_is_refused_as_before(tmp_path, monkeypatch):
    s, _ = make(tmp_path, monkeypatch, human=None)
    model = run(s, DELEGATE, write(".git/hooks/x"), text("done"), text("ok"))
    assert not (s.ws.root / ".git" / "hooks" / "x").exists() and reviews(model) == 0
    assert "approval isn't possible" in [m.content for m in model.requests[2][0] if m.role == "tool"][-1]


def test_without_a_human_a_routine_write_is_refused_and_the_main_agent_is_not_asked(tmp_path, monkeypatch):
    s, _ = make(tmp_path, monkeypatch, human=None)
    model = run(s, DELEGATE, write(), text("done"), text("ok"))
    assert not (s.ws.root / "app.js").exists() and reviews(model) == 0


def test_in_user_mode_the_human_is_asked_and_the_main_agent_is_not(tmp_path, monkeypatch):
    s, human = make(tmp_path, monkeypatch, subagent_approval="user")
    model = run(s, DELEGATE, write(), text("done"), text("ok"))
    assert human.asked == ["write_file"] and reviews(model) == 0


def test_the_setting_is_validated_and_never_comes_from_a_project(tmp_path):
    assert check_layer({"subagent_approval": "parent"}, "x") == []
    with pytest.raises(config.ConfigError, match="subagent_approval"):
        check_layer({"subagent_approval": "nobody"}, "x")
    assert "subagent_approval" in config.NOT_FROM_PROJECT


def test_the_review_goes_to_the_main_agents_model_not_the_sub_agents(tmp_path, monkeypatch):
    s, _ = make(tmp_path, monkeypatch)
    s.agents["worker"].model = "small"
    small = ScriptedProvider([write(), text("done")], model="small")
    monkeypatch.setattr(s, "make_provider", lambda model: small)
    main = run(s, DELEGATE, text("APPROVE"), text("ok"))
    assert reviews(main) == 1 and reviews(small) == 0 and (s.ws.root / "app.js").exists()


def test_the_line_shows_in_the_terminal_and_on_the_web_page(capsys):
    PlainUI()("subagent_approval", (False, "main agent refused write_file(a.js) for worker: why"))
    assert "✗ main agent refused write_file(a.js) for worker: why" in capsys.readouterr().out
    assert event_json("subagent_approval", (True, "main agent approved x"))["text"] == "✓ main agent approved x"
