"""The stdio JSON-RPC server side (harness/stdio_rpc.py), over in-memory pipes, plus the rule that a child never inherits our stdin."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from harness.stdio_rpc import INVALID_PARAMS, Closed, Rpc, RpcError
from tests.test_shell_tool import py

ROOT = Path(__file__).resolve().parent.parent


class Wire:
    """A client's end of two pipes, with a server on the other end running in a thread."""

    def __init__(self, handlers, threaded=()):
        to_server_r, self.to_server_w = os.pipe()
        from_server_r, from_server_w = os.pipe()
        self.out = os.fdopen(self.to_server_w, "wb")
        self.back = os.fdopen(from_server_r, "rb")
        self.rpc = Rpc(handlers, os.fdopen(to_server_r, "rb"), os.fdopen(from_server_w, "wb"), threaded)
        self.thread = threading.Thread(target=self.rpc.serve, daemon=True)
        self.thread.start()

    def write(self, raw: bytes) -> None:
        self.out.write(raw)
        self.out.flush()

    def send(self, **message) -> None:
        self.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    def read(self) -> dict:
        return json.loads(self.back.readline())

    def close(self) -> None:
        self.out.close()
        self.thread.join(5)


@pytest.fixture
def wire():
    made = []

    def make(handlers, threaded=()):
        made.append(Wire(handlers, threaded))
        return made[-1]
    yield make
    for w in made:
        w.close()


def test_a_request_gets_its_result_and_every_frame_is_one_utf8_line(wire):
    w = wire({"echo": lambda p: {"text": p["text"]}})
    w.send(id=1, method="echo", params={"text": "héllo\nworld ✓"})
    raw = w.back.readline()
    assert raw.endswith(b"\n") and not raw.endswith(b"\r\n") and raw.count(b"\n") == 1
    assert json.loads(raw) == {"jsonrpc": "2.0", "id": 1, "result": {"text": "héllo\nworld ✓"}}


def test_errors_have_their_codes(wire):
    def bad_params(p):
        raise RpcError(INVALID_PARAMS, "need x")

    def bug(p):
        raise KeyError("boom")
    w = wire({"params": bad_params, "bug": bug})
    w.write(b"{not json\n")
    assert w.read()["error"]["code"] == -32700
    w.write(b"[1, 2]\n")
    assert w.read()["error"]["code"] == -32600
    w.send(id=2, method=5)
    assert w.read()["error"]["code"] == -32600
    w.send(id=3, method="nope")
    assert w.read() | {} == {"jsonrpc": "2.0", "id": 3, "error": {"code": -32601, "message": "method not found: nope"}}
    w.send(id=4, method="params")
    assert w.read()["error"]["code"] == -32602
    w.send(id=5, method="params", params=[1])
    assert w.read()["error"]["code"] == -32602
    w.send(id=6, method="bug")
    assert w.read()["error"]["code"] == -32603
    w.send(id=7, method="params", params={})        # still alive after all of that
    assert w.read()["id"] == 7


def test_a_notification_is_handled_and_never_answered(wire):
    seen = threading.Event()
    w = wire({"note": lambda p: seen.set(), "ping": lambda p: {}})
    w.send(method="note", params={})
    w.send(method="unknown")                        # no answer, not even an error
    w.send(id=9, method="ping")
    assert w.read()["id"] == 9 and seen.is_set()


def test_a_call_to_the_client_waits_for_its_answer(wire):
    got = {}

    def ask(params):                                # runs on its own thread: the reader stays free to bring the answer
        got["result"] = w.rpc.call("session/request_permission", {"x": 1}, timeout=5)
        return {"asked": True}
    w = wire({"ask": ask}, threaded=("ask",))
    w.send(id=1, method="ask")
    asked = w.read()
    assert asked["method"] == "session/request_permission" and asked["params"] == {"x": 1}
    w.send(id=asked["id"], result={"outcome": "yes"})
    assert w.read() == {"jsonrpc": "2.0", "id": 1, "result": {"asked": True}} and got["result"] == {"outcome": "yes"}


def test_a_call_gets_the_clients_error_a_timeout_or_the_end(wire):
    w = wire({})
    errors = []
    t = threading.Thread(target=lambda: errors.append(pytest.raises(RpcError, w.rpc.call, "a", None, 5)))
    t.start()
    first = w.read()
    w.send(id=first["id"], error={"code": -32000, "message": "no"})
    t.join(5)
    assert errors[0].value.code == -32000
    with pytest.raises(TimeoutError):
        w.rpc.call("b", None, timeout=0.05)
    waiter = []
    t = threading.Thread(target=lambda: waiter.append(pytest.raises(Closed, w.rpc.call, "c")))
    t.start()
    w.read(), w.read()                              # b and c
    w.close()
    t.join(5)
    assert waiter
    with pytest.raises(Closed):
        w.rpc.call("d")


def test_notifications_from_two_threads_never_interleave(wire):
    w = wire({})
    threads = [threading.Thread(target=lambda n=n: [w.rpc.notify("n", {"n": n, "pad": "x" * 500}) for _ in range(50)]) for n in range(4)]
    [t.start() for t in threads]
    frames = [w.read() for _ in range(200)]         # each line parses whole
    assert all(f["method"] == "n" for f in frames)


def test_a_child_of_run_shell_does_not_inherit_stdin(tmp_path):
    """Run in a process whose stdin holds a message: the shell child must see none of it, and the parent must still be able to read all of it."""
    code = ("import sys\n"
            "from harness.tools.shell import make_shell_tools\n"
            "from harness.workspace import Workspace\n"
            "run = {t.name: t for t in make_shell_tools(Workspace(sys.argv[1]))}['run_shell'].fn\n"
            "out = run(command=sys.argv[2])\n"
            "print('CHILD', 'MESSAGE' in out)\n"
            "print('PARENT', sys.stdin.readline().strip())\n")
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path), py("import sys; print(repr(sys.stdin.read()))")], input="MESSAGE\n", capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert "CHILD False" in done.stdout and "PARENT MESSAGE" in done.stdout, done.stdout + done.stderr
