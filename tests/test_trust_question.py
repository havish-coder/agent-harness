"""The once-per-folder question: is this your own project? Terminal, page and headless."""
import json
import threading
from pathlib import Path

import httpx
import pytest

from harness import config
from harness.agent import NO_APPROVER, Agent
from harness.cli import ask_trust, trust_question
from harness.commands import load_commands
from harness.config import Settings
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.security.permissions import Permissions
from harness.security.trust import is_answered, is_trusted
from harness.session import Session
from harness.tools import default_tools
from harness.tui.plain import PlainApprover, PlainUI
from harness.web.server import Hub, WebApprover, WebUI, start
from harness.workspace import Workspace

OFF = {"save_chats": False, "auto_memory": "off", "journal": "off", "file_history": False, "todo": False}


class Asker(PlainUI):
    """A terminal that answers the question with `answers` in turn, and remembers what it was asked."""
    def __init__(self, *answers):
        super().__init__()
        self.answers, self.asked = list(answers), []

    def ask_choice(self, question, options):
        self.asked.append((question, options))
        return self.answers.pop(0)

    def info(self, text): pass
    def warn(self, text): self.asked.append(("warn", text))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "README.md").write_text("hello", encoding="utf-8")
    return root


@pytest.fixture
def tty(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)


def make(project, *answers):
    return Session(Settings(**OFF), Workspace(project), Asker(*answers), PlainApprover())


def test_yes_trusts_the_folder_and_reading_a_file_no_longer_taints(project, tty):
    s = make(project, "y")
    ask_trust(s)
    assert s.permissions.taint.trusted and is_trusted(project, config.USER_DIR)
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("c1", "read_file", {"path": "README.md"})), text("ok")])
    s.agent.run("go")
    assert not s.permissions.taint.active
    ui = s.ui
    assert ui.asked[0][0] == f"Is {project.resolve()} your own project? Files and command output here will be treated as yours."
    assert ui.asked[0][1] == {"y": "yes, trust it", "n": "no, treat it as someone else's"}
    assert make(project, "y").permissions.taint.trusted               # remembered: the next session starts trusted
    assert trust_question(make(project)) is None


def test_no_is_remembered_and_not_asked_again(project, tty):
    s = make(project, "n")
    ask_trust(s)
    assert not s.permissions.taint.trusted and is_answered(project, config.USER_DIR)
    again = make(project)                                                # no answers left: asking would raise
    ask_trust(again)
    assert again.ui.asked == [] and trust_question(again) is None


def test_enter_answers_nothing_so_it_is_asked_next_time(project, tty):
    ask_trust(make(project, ""))
    assert not is_answered(project, config.USER_DIR) and not is_trusted(project, config.USER_DIR)
    assert trust_question(make(project)) is not None


def test_the_home_folder_warns_and_defaults_to_no(project, tty, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: project))
    s = make(project, "")
    ask_trust(s)
    assert s.ui.asked[0][0] == "warn" and "whole home folder" in s.ui.asked[0][1]
    assert "(default)" in s.ui.asked[1][1]["n"] and "(default)" not in s.ui.asked[1][1]["y"]
    assert not s.permissions.taint.trusted


def test_a_script_is_not_asked(project, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    s = make(project)
    ask_trust(s)
    assert s.ui.asked == [] and not s.permissions.taint.trusted


def test_a_trust_file_without_the_untrusted_list_still_loads(project, tty):
    config.USER_DIR.mkdir(parents=True)
    (config.USER_DIR / "trusted-folders.json").write_text(json.dumps({"folders": [str(project.resolve()).casefold()]}), encoding="utf-8")
    assert is_trusted(project, config.USER_DIR) and not is_answered(project, config.USER_DIR)
    assert trust_question(make(project)) is None


def test_untrust_command_is_an_answer_too(project):
    s = make(project)
    command, rest = load_commands(project).parse("/untrust")
    command.run(s, rest)
    assert is_answered(project, config.USER_DIR) and trust_question(s) is None


def test_trust_flag_helper_does_not_save(project):
    from harness.commands import apply_trust
    s = make(project)
    apply_trust(s, True, save=False)
    assert s.permissions.taint.trusted and not is_trusted(project, config.USER_DIR)


# --- the page -----------------------------------------------------------------------------------

@pytest.fixture
def page(project):
    ui = WebUI(Hub())
    session = Session(Settings(**OFF), Workspace(project), ui, WebApprover(ui), interface="web")
    server = start(session, load_commands(project), port=0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", timeout=10)
    assert client.get(server.url).status_code == 303
    yield session, client, server
    server.closing = True
    server.shutdown()
    server.server_close()


def test_the_page_asks_once_and_needs_the_key(page):
    session, client, server = page
    assert client.get("/api/state").json()["trust"]["question"].startswith("Is ")
    stranger = httpx.Client(base_url=client.base_url, timeout=10)
    assert stranger.post("/api/trust", json={"trust": True}).status_code == 401
    assert not session.permissions.taint.trusted
    assert client.post("/api/trust", json={"trust": "yes"}).status_code == 400
    assert client.post("/api/trust", json={"trust": True}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/trust", json={"trust": True}).json() == {"ok": True}
    assert session.permissions.taint.trusted and client.get("/api/state").json()["trust"] is None
    assert client.post("/api/trust", json={"trust": False}).status_code == 400          # answered: nothing is waiting


def test_no_on_the_page_is_remembered(page, project):
    session, client, _ = page
    assert client.post("/api/trust", json={"trust": False}).status_code == 200
    assert is_answered(project, config.USER_DIR) and client.get("/api/state").json()["trust"] is None


# --- headless -----------------------------------------------------------------------------------

def test_the_refusal_without_an_approver_says_how_to_fix_it(project):
    ws = Workspace(project)
    perms = Permissions(ws, mode="bypass")
    provider = ScriptedProvider([tool_calls(ToolCall("c1", "read_file", {"path": "README.md"})),
                                 tool_calls(ToolCall("c2", "run_shell", {"command": "touch x"})), text("done")])
    agent = Agent(provider, default_tools(ws), "s", approve=None, stream=False, permissions=perms, fence_untrusted=True)
    agent.run("go")
    results = [m.content for m in agent.messages if m.role == "tool"]
    assert results[-1].startswith(NO_APPROVER) and "run /trust in this folder (or harness --trust)" in results[-1]
