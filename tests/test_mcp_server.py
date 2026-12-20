"""H4: `harness mcp-serve`, run as a subprocess with a scripted model and our own MCP client (harness/mcp.py) on the other end."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

from harness import __version__
from harness.mcp import Server, ServerError
from harness.messages import reply_to_dict
from tests.fakes import call, calls, final

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "tests" / "serve_fake.py")


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start(replies, *flags) -> (client, workspace): `harness mcp-serve` in an empty workspace, its user folder inside tmp_path."""
    home, ws, running = tmp_path / "home", tmp_path / "ws", []
    ws.mkdir()
    for var in ("HARNESS_HOME", "HOME", "USERPROFILE"):          # never the real ~/.harness or a real home
        monkeypatch.setenv(var, str(home))

    def start_(replies, *flags, delays=()):
        items = [reply_to_dict(r) | ({"delay": delays[i]} if i < len(delays) else {}) for i, r in enumerate(replies)]
        (tmp_path / "replies.json").write_text(json.dumps(items), encoding="utf-8")
        monkeypatch.setenv("HARNESS_FAKE_REPLIES", str(tmp_path / "replies.json"))
        client = Server("harness", sys.executable, [LAUNCHER, "mcp-serve", "--workspace", str(ws), "--no-stream", *flags], cwd=ROOT)
        client.start(60)
        running.append(client)
        return client, ws
    yield start_
    for client in running:
        client.close()


def run_task(client, prompt, **args) -> tuple[str, bool]:
    result = client.request("tools/call", {"name": "run_task", "arguments": {"prompt": prompt, **args}}, 60)
    return result["content"][0]["text"], result["isError"]


def test_initialize_and_tools_list(start):
    client, _ = start([final("x")])
    assert client.info["protocolVersion"] == "2025-06-18"
    assert client.info["serverInfo"] == {"name": "agent-harness", "version": __version__} and "tools" in client.info["capabilities"]
    assert [t["name"] for t in client.tools] == ["run_task", "list_chats"]
    assert client.request("ping", {}, 10) == {}


def test_run_task_returns_the_answer_and_a_footer_with_the_chat_id(start):
    client, _ = start([final("all done")])
    text, error = run_task(client, "do it")
    assert not error and text.startswith("all done\n\n---\n")
    assert "model calls: 1" in text and "files changed: none" in text and "chat id: " in text


def test_list_chats_and_continuing_one(start):
    client, _ = start([final("first"), final("second")])
    text, _ = run_task(client, "hello there")
    chat_id = text.split("chat id: ")[1].split(" ")[0]
    listed = client.request("tools/call", {"name": "list_chats", "arguments": {}}, 30)["content"][0]["text"]
    assert chat_id in listed and "hello there" in listed
    again, error = run_task(client, "and more", chat_id=chat_id)
    assert not error and f"chat id: {chat_id}" in again
    assert run_task(client, "x", chat_id="nope-no-such")[1] is True


def test_a_second_task_while_one_runs_is_busy(start):
    client, _ = start([final("slow one")], delays=[1.5])
    first = []
    t = threading.Thread(target=lambda: first.append(run_task(client, "slow")))
    t.start()
    time.sleep(0.5)
    text, error = run_task(client, "quick")
    assert error and text.startswith("busy")
    t.join(30)
    assert first[0][0].startswith("slow one") and not first[0][1]


def test_a_change_is_refused_without_accept_edits(start):
    replies = [calls(call("write_file", path="x.txt", content="hi")), final("could not write")]
    client, ws = start(replies)
    text, _ = run_task(client, "write it")
    assert not (ws / "x.txt").exists() and "files changed: none" in text


def test_accept_edits_lets_the_change_through_and_names_the_file(start):
    replies = [calls(call("write_file", path="x.txt", content="hi")), final("written")]
    client, ws = start(replies, "--mode", "accept-edits")
    text, _ = run_task(client, "write it")
    assert (ws / "x.txt").read_text(encoding="utf-8") == "hi" and "files changed: x.txt" in text


def test_a_slash_command_is_a_request_not_a_command(start):
    client, _ = start([final("the model answered")])
    text, _ = run_task(client, "/mode bypass")
    assert text.startswith("the model answered")


def test_bad_calls(start):
    client, _ = start([final("x")])
    with pytest.raises(ServerError, match="-32602"):
        client.request("tools/call", {"name": "rm_rf", "arguments": {}}, 10)
    with pytest.raises(ServerError, match="-32601"):
        client.request("resources/list", {}, 10)
    assert run_task(client, "  ")[1] is True
