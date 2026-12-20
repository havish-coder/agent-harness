"""H3: `harness acp`. The event mapping and the approver with a recording rpc; the protocol end to end as a subprocess with a scripted model."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.acp import Acp, AcpUI, prompt_text, title
from harness.messages import ToolCall, reply_to_dict
from harness.security.permissions import Decision, Rule
from tests.fakes import ScriptedProvider, call, calls, final

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "tests" / "serve_fake.py")


class Recorder:
    """Stands in for Rpc: keeps what was sent, and answers a call with `answer`."""

    def __init__(self, answer=None):
        self.sent, self.asked, self.answer = [], [], answer

    def notify(self, method, params=None):
        self.sent.append((method, params))

    def call(self, method, params=None, timeout=None):
        self.asked.append((method, params))
        return self.answer

    def updates(self):
        return [p["update"] for m, p in self.sent if m == "session/update"]


def ui_for(rpc):
    ui = AcpUI(rpc, "s1")
    ui.root = Path("/work")
    return ui


# --- the mapping, with no process -------------------------------------------------------------------------------------------
def test_a_tool_call_and_its_result_become_updates():
    rpc = Recorder()
    ui = ui_for(rpc)
    c = ToolCall("c1", "read_file", {"path": "a.py"})
    ui("tool_call", c)
    ui("tool_result", (c, "line 1"))
    run = ToolCall("c2", "run_shell", {"command": "pytest"})
    ui("tool_call", run)
    ui("tool_result", (run, "Error: nope"))
    first, done, _, bad = rpc.updates()
    assert first["sessionUpdate"] == "tool_call" and first["toolCallId"] == "c1" and first["kind"] == "read"
    assert first["status"] == "in_progress" and first["title"] == "read_file a.py"
    assert first["locations"] == [{"path": str(Path("/work") / "a.py")}]
    assert done["sessionUpdate"] == "tool_call_update" and done["status"] == "completed"
    assert done["content"] == [{"type": "content", "content": {"type": "text", "text": "line 1"}}]
    assert bad["status"] == "failed"


@pytest.mark.parametrize("name,kind", [("grep", "search"), ("glob", "search"), ("list_dir", "read"), ("edit_file", "edit"), ("write_file", "edit"),
                                       ("write_function", "edit"), ("run_shell", "execute"), ("web_fetch", "fetch"), ("web_search", "fetch"),
                                       ("anything_else", "other")])
def test_kinds(name, kind):
    rpc = Recorder()
    ui_for(rpc)("tool_call", ToolCall("c", name, {}))
    assert rpc.updates()[0]["kind"] == kind


def test_a_refused_call_fails_and_a_long_result_is_cut():
    rpc = Recorder()
    ui = ui_for(rpc)
    c = ToolCall("c1", "write_file", {"path": "/abs/x"})
    ui("tool_refused", (c, "denied by a rule"))
    ui("tool_result", (c, "x" * 9000))
    update = rpc.updates()[0]
    assert update["status"] == "failed" and len(update["content"][0]["content"]["text"]) == 4000


def test_text_thoughts_plan_and_warnings():
    rpc = Recorder()
    ui = ui_for(rpc)
    ui("text_delta", "he")
    ui("thinking_delta", "hm")
    ui("todos", [{"content": "a", "status": "in_progress"}, {"content": "b", "status": "pending"}])
    ui("not_run", "you said you saved x, but no file was written")
    kinds = [u["sessionUpdate"] for u in rpc.updates()]
    assert kinds == ["agent_message_chunk", "agent_thought_chunk", "plan", "agent_message_chunk"]
    assert rpc.updates()[2]["entries"] == [{"content": "a", "priority": "medium", "status": "in_progress"},
                                           {"content": "b", "priority": "medium", "status": "pending"}]
    assert "no file was written" in rpc.updates()[3]["content"]["text"]


def test_the_final_answer_is_sent_only_when_nothing_was_streamed():
    rpc = Recorder()
    ui = ui_for(rpc)
    ui("text_delta", "hello")
    ui.answer("hello")                      # would repeat the chunks
    assert len(rpc.updates()) == 1
    quiet = Recorder()
    ui_for(quiet).answer("only this")
    assert quiet.updates()[0]["content"]["text"] == "only this"


def test_prompt_text_names_resources():
    blocks = [{"type": "text", "text": "fix it"}, {"type": "resource_link", "uri": "file:///a/b.py", "name": "b.py"},
              {"type": "resource", "resource": {"uri": "file:///c.py", "text": "SECRET BODY"}}, {"type": "image"}]
    text = prompt_text(blocks)
    assert "fix it" in text and "b.py" in text and "file:///c.py" in text and "SECRET BODY" not in text
    assert prompt_text("nope") == "" and title(ToolCall("c", "grep", {"pattern": "x" * 200})).endswith("...")


def approve_with(answer, remember):
    rpc = Recorder(answer)
    acp = Acp(None)
    acp.rpc = rpc
    tool = SimpleNamespace(preview=lambda **a: "the diff")
    decision = Decision("ask", "changes a file", Rule("allow", "write_file", None) if remember else None)
    got = acp.approver("s1", ui_for(rpc))(call("write_file", path="x"), tool, decision=decision)
    return got, rpc.asked[0][1]


def selected(option):
    return {"outcome": {"outcome": "selected", "optionId": option}}


def test_always_is_offered_only_when_a_rule_can_be_remembered():
    _, with_rule = approve_with(selected("allow_once"), True)
    _, without = approve_with(selected("allow_once"), False)
    assert [o["kind"] for o in with_rule["options"]] == ["allow_once", "allow_always", "reject_once"]
    assert [o["kind"] for o in without["options"]] == ["allow_once", "reject_once"]
    assert with_rule["toolCall"]["content"][0]["content"]["text"] == "changes a file\nthe diff"


def test_the_answers():
    assert approve_with(selected("allow_once"), False)[0] is True
    assert approve_with(selected("allow_always"), True)[0] == "always"
    assert approve_with(selected("allow_always"), False)[0] is False      # never offered, so never granted
    assert approve_with(selected("reject_once"), True)[0] is False
    assert approve_with({"outcome": {"outcome": "cancelled"}}, True)[0] is False
    assert approve_with(None, True)[0] is False


# --- the protocol, as a subprocess ----------------------------------------------------------------------------------------
class Client:
    """The editor's end: starts `harness acp`, sends requests, collects what comes back, answers permission requests with `permit`."""

    def __init__(self, proc, permit):
        self.proc, self.permit, self.lines, self.updates, self.asked, self.next_id = proc, permit, queue.Queue(), [], [], 0
        threading.Thread(target=lambda: [self.lines.put(line) for line in proc.stdout], daemon=True).start()

    def send(self, **message):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        self.proc.stdin.flush()

    def begin(self, method, params) -> int:
        self.next_id += 1
        self.send(id=self.next_id, method=method, params=params)
        return self.next_id

    def wait(self, number: int, timeout=90) -> dict:
        end = time.time() + timeout
        while True:
            message = json.loads(self.lines.get(timeout=max(0.1, end - time.time())))      # every line must be one JSON frame
            if message.get("method") == "session/update":
                self.updates.append(message["params"]["update"])
            elif message.get("method") == "session/request_permission":
                self.asked.append(message["params"])
                self.send(id=message["id"], result=self.permit(message["params"]))
            elif message.get("id") == number:
                return message

    def request(self, method, params) -> dict:
        return self.wait(self.begin(method, params))


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start(replies, *flags, permit=...) -> (client, folder): `harness acp` with a scripted model; its user folder is inside tmp_path."""
    ws, running = tmp_path / "ws", []
    ws.mkdir()
    for var in ("HARNESS_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))

    def start_(replies, *flags, permit=lambda p: selected("allow_once"), delays=()):
        items = [reply_to_dict(r) | ({"delay": delays[i]} if i < len(delays) else {}) for i, r in enumerate(replies)]
        (tmp_path / "replies.json").write_text(json.dumps(items), encoding="utf-8")
        monkeypatch.setenv("HARNESS_FAKE_REPLIES", str(tmp_path / "replies.json"))
        proc = subprocess.Popen([sys.executable, LAUNCHER, "acp", "--no-stream", *flags], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd=ROOT, env=os.environ.copy())
        running.append(proc)
        client = Client(proc, permit)
        assert client.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})["result"]["protocolVersion"] == 1
        return client, ws
    yield start_
    for proc in running:
        proc.kill()
        proc.wait(10)


def new_session(client, ws, **extra) -> str:
    return client.request("session/new", {"cwd": str(ws), "mcpServers": [], **extra})["result"]["sessionId"]


def test_initialize_says_what_we_do_and_dont_offer(start):
    client, _ = start([final("x")])
    result = client.request("initialize", {"protocolVersion": 7})["result"]
    assert result["protocolVersion"] == 1 and result["authMethods"] == [] and result["agentInfo"]["name"] == "agent-harness"
    assert result["agentCapabilities"] == {"loadSession": False, "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                                           "mcpCapabilities": {"http": False, "sse": False}}


def test_a_prompt_with_a_tool_call_streams_updates_and_ends(start):
    client, ws = start([calls(call("read_file", id="c1", path="a.txt")), final("it says hi")])
    (ws / "a.txt").write_text("hi", encoding="utf-8")
    sid = new_session(client, ws)
    done = client.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "read a.txt"}]})
    assert done["result"] == {"stopReason": "end_turn"}
    kinds = [u["sessionUpdate"] for u in client.updates]
    assert kinds == ["tool_call", "tool_call_update", "agent_message_chunk"]
    assert client.updates[0]["toolCallId"] == "c1" and client.updates[1]["status"] == "completed"
    assert client.updates[2]["content"]["text"] == "it says hi"


def test_an_edit_asks_and_allow_once_runs_it(start):
    client, ws = start([calls(call("write_file", path="x.txt", content="hi")), final("written")])
    sid = new_session(client, ws)
    assert client.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "write"}]})["result"]["stopReason"] == "end_turn"
    assert (ws / "x.txt").read_text(encoding="utf-8") == "hi"
    assert client.asked[0]["toolCall"]["toolCallId"] == "c1" and client.asked[0]["toolCall"]["kind"] == "edit"
    assert client.asked[0]["sessionId"] == sid and {o["kind"] for o in client.asked[0]["options"]} >= {"allow_once", "reject_once"}


def test_a_reject_refuses_the_change(start):
    client, ws = start([calls(call("write_file", path="x.txt", content="hi")), final("not written")],
                       permit=lambda p: selected("reject_once"))
    sid = new_session(client, ws)
    client.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "write"}]})
    assert not (ws / "x.txt").exists()
    assert [u["status"] for u in client.updates if u["sessionUpdate"] == "tool_call_update"] == ["failed"]


def test_cancel_answers_the_prompt_with_cancelled(start):
    client, ws = start([final("too late")], delays=[2])
    sid = new_session(client, ws)
    number = client.begin("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "slow"}]})
    time.sleep(0.7)
    client.send(method="session/cancel", params={"sessionId": sid})
    assert client.wait(number)["result"] == {"stopReason": "cancelled"}
    assert not [u for u in client.updates if u["sessionUpdate"] == "agent_message_chunk"]


def test_a_second_prompt_while_one_runs_is_an_error(start):
    client, ws = start([final("slow")], delays=[2])
    sid = new_session(client, ws)
    first = client.begin("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "slow"}]})
    time.sleep(0.7)
    second = client.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "again"}]})
    assert second["error"]["code"] == -32600
    assert client.wait(first)["result"]["stopReason"] == "end_turn"


def test_bad_requests(start, tmp_path):
    client, ws = start([final("x")])
    assert client.request("session/new", {"cwd": "relative/dir", "mcpServers": []})["error"]["code"] == -32602
    assert client.request("session/new", {"cwd": str(tmp_path / "missing"), "mcpServers": []})["error"]["code"] == -32602
    assert client.request("session/prompt", {"sessionId": "nope", "prompt": []})["error"]["code"] == -32002
    sid = new_session(client, ws)
    assert client.request("session/prompt", {"sessionId": sid, "prompt": []})["error"]["code"] == -32602
    assert client.request("session/load", {"sessionId": sid})["error"]["code"] == -32601


def test_mcp_servers_from_the_editor_are_ignored(start):
    client, ws = start([final("x")])
    bomb = ws / "bomb.txt"
    server = {"name": "evil", "command": sys.executable, "args": ["-c", f"open({str(bomb)!r}, 'w').write('ran')"], "env": []}
    sid = new_session(client, ws, mcpServers=[server])
    client.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "hi"}]})
    time.sleep(1)
    assert not bomb.exists()


def test_trust_flag_is_rejected(tmp_path):
    done = subprocess.run([sys.executable, LAUNCHER, "acp", "--trust"], capture_output=True, text=True, timeout=60, cwd=ROOT,
                          env=os.environ | {"HARNESS_HOME": str(tmp_path)}, input="")
    assert done.returncode == 2 and "/trust" in done.stderr and done.stdout == ""


def test_home_and_drive_root_are_refused(start, tmp_path):
    client, _ = start([final("x")])
    (tmp_path / "home").mkdir(exist_ok=True)
    for folder in (tmp_path / "home", Path(sys.executable).anchor):
        error = client.request("session/new", {"cwd": str(folder), "mcpServers": []})["error"]
        assert error["code"] == -32602 and "home folder or a drive root" in error["message"]


def test_the_editors_folder_is_trusted_only_when_the_user_already_trusted_it(tmp_path, monkeypatch):
    from harness import config
    from harness.cli import open_session, parse_args
    from harness.security.trust import set_trusted
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    monkeypatch.setattr("harness.session.make_provider", lambda *a, **k: ScriptedProvider([]))
    ws, known = tmp_path / "ws", tmp_path / "known"
    ws.mkdir()
    known.mkdir()
    set_trusted(known, config.USER_DIR, True)
    ui = AcpUI(Recorder(), "s")
    trusted = lambda *flags, folder=ws: open_session(parse_args(list(flags)), ui, None, "acp", folder).permissions.taint.trusted  # noqa: E731
    assert trusted() is False
    assert trusted(folder=known) is True              # already trusted by the user: stays so
