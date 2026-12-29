"""ADR 0084: sub-agents that work at the same time on a cloud model. The model here answers by what it is asked, not in the order of the calls."""
import json
import threading
import time

import pytest

from opengo import commands, config
from opengo.audit import verify
from opengo.config import ConfigError
from opengo.messages import Reply, ToolCall, Usage
from opengo.providers.base import ProviderError
from opengo.providers.factory import is_remote
from opengo.providers.fake import text, tool_calls
from opengo.session import TOGETHER_LINE
from tests.test_agents import FILES, make_session


class Cloud:
    """The main agent follows `parent`; a sub-agent does what `child(task, step, messages)` says. Counts how many calls overlap."""
    model = "cloud"

    def __init__(self, parent, child):
        self.parent, self.child, self.lock = list(parent), child, threading.Lock()
        self.now = self.most = 0
        self.asked = []

    def chat(self, messages, tools):
        task = messages[1].content
        if task.startswith("go"):
            return self.parent.pop(0)
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.asked.append(task)
        try:
            return self.child(task, sum(m.role == "assistant" for m in messages), messages)
        finally:
            with self.lock:
                self.now -= 1


def delegates(*tasks, agent="explore"):
    return tool_calls(*(ToolCall(f"d{i}", "delegate", {"agent": agent, "task": t}) for i, t in enumerate(tasks)))


def cloud(tmp_path, monkeypatch, parent, child, width=3, **kw):
    s = make_session(tmp_path, monkeypatch, files=FILES, **kw)
    s.settings.parallel_subagents, s.settings.engine = width, "ollama"
    s.provider.inner = model = Cloud(parent, child)
    s.describe_agents()
    return s, model


def results(s):
    return [m.content for m in s.agent.messages if m.role == "tool"]


# --- they overlap, and the answers come back in order --------------------------------------------------------------------

def test_delegate_calls_of_one_reply_wait_for_the_model_at_the_same_time(tmp_path, monkeypatch):
    meet = threading.Barrier(3, timeout=10)            # one after another, nobody would ever meet here

    def child(task, step, messages):
        meet.wait()
        time.sleep({"a": 0.2, "b": 0.1, "c": 0}[task])       # the last one is ready first
        return text(f"report {task}")
    s, model = cloud(tmp_path, monkeypatch, [delegates("a", "b", "c"), text("done")], child)
    assert s.agent.run("go") == "done" and model.most == 3
    assert [r.split("\n")[0] for r in results(s)] == ["report a", "report b", "report c"]
    assert s.actor is None and s.side is None


def test_a_batch_works_at_the_same_time_and_a_retry_stays_with_its_job(tmp_path, monkeypatch):
    meet = threading.Barrier(2, timeout=10)
    schema = {"type": "object", "required": ["n"]}

    def child(task, step, messages):
        if "rejected" in task:
            return text('{"n": 1}')
        meet.wait()
        return text("no json" if task.startswith("a") else "plain")
    jobs = [{"agent": "explore", "task": "a", "schema": schema}, {"agent": "explore", "task": "b"}]
    s, model = cloud(tmp_path, monkeypatch, [tool_calls(ToolCall("x", "delegate_batch", {"jobs": jobs})), text("done")], child)
    s.agent.run("go")
    assert [e["result"] for e in json.loads(results(s)[0])] == [{"n": 1}, "plain"] and s.batch_spawns["n"] == 3


def test_no_more_than_the_setting_at_once(tmp_path, monkeypatch):
    def child(task, step, messages):
        time.sleep(0.05)
        return text(task)
    s, model = cloud(tmp_path, monkeypatch, [delegates(*"abcdef"), text("done")], child, width=2)
    s.agent.run("go")
    assert model.most == 2 and [r[0] for r in results(s)] == list("abcdef")


def test_a_failed_agent_does_not_take_the_others_with_it(tmp_path, monkeypatch):
    def child(task, step, messages):
        if task == "b":
            raise ProviderError("HTTP 400: no")
        return text("fine")
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b"), text("done")], child)
    assert s.agent.run("go") == "done"
    assert results(s)[0].startswith("fine") and results(s)[1].startswith("Error") and "HTTP 400" in results(s)[1]


def test_a_retry_notice_and_its_wait_do_not_hold_up_the_others(tmp_path, monkeypatch):
    seen, b_done = {"a": 0}, threading.Event()

    def child(task, step, messages):
        if task == "a":
            seen["a"] += 1
            if seen["a"] == 1:
                raise ProviderError("HTTP 429", status=429, retryable=True, retry_after=0.2)
            assert b_done.wait(5)
            return text("a at last")
        b_done.set()
        return text("b")
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b"), text("done")], child)
    s.agent.run("go")
    assert results(s)[0].startswith("a at last") and results(s)[1].startswith("b")


# --- what they share stays right --------------------------------------------------------------------------------------------

def reader(path):
    def child(task, step, messages):
        time.sleep(0.02)
        return tool_calls(ToolCall(f"{task}{step}", "read_file", {"path": path})) if step < 2 else text(f"read by {task}")
    return child


def test_tools_events_and_questions_run_on_the_requests_thread_with_the_right_agent(tmp_path, monkeypatch):
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b", "c"), text("done")], reader("shop.py"))
    seen, old_ui = [], s.ui

    class Spy:
        def __call__(self, kind, data):
            seen.append((threading.current_thread(), kind, data, s.actor))
            old_ui(kind, data)

        def __getattr__(self, name):
            return getattr(old_ui, name)
    s.ui = Spy()
    s.agent.run("go")
    assert {t for t, *_ in seen} == {threading.current_thread()}
    calls = [(data[0], actor) for _, kind, data, actor in seen if kind == "subagent" and data[1] == "tool_call"]
    assert len(calls) == 6 and all(name == actor for name, actor in calls) and {n for n, _ in calls} == {"explore 1", "explore 2", "explore 3"}


def test_the_count_the_costs_and_the_audit_log_add_up(tmp_path, monkeypatch):
    def child(task, step, messages):
        reply = reader("shop.py")(task, step, messages)
        return Reply(reply.message, reply.stop_reason, Usage(100, 10), model="cloud")
    s, _ = cloud(tmp_path, monkeypatch, [delegates(*"abc"), text("done")], child)
    s.agent.run("go")
    assert s.limits.tool_calls == 3 + 6 and s.limits.tokens >= 9 * 110
    ok, n, why = verify(s.audit_log.path)
    assert ok and n > 20, why


def test_what_a_sub_agent_read_the_main_agent_and_the_others_have_not(tmp_path, monkeypatch):
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b"), tool_calls(ToolCall("e", "edit_file", {"path": "shop.py", "old_string": "def", "new_string": "DEF"})), text("done")],
                 reader("shop.py"))
    before = s.ws.reads
    s.agent.run("go")
    assert "hadn't read" in results(s)[-1] and s.ws.reads is before


def test_two_agents_that_change_the_same_file_can_not_overwrite_each_other(tmp_path, monkeypatch):
    both_read = threading.Barrier(2, timeout=10)

    def child(task, step, messages):
        if step == 0:
            return tool_calls(ToolCall(task + "r", "read_file", {"path": "shared.txt"}))
        if step == 1:
            both_read.wait()
            return tool_calls(ToolCall(task + "w", "edit_file", {"path": "shared.txt", "old_string": "x", "new_string": task}))
        return text(messages[-1].content[:120])
    s, _ = cloud(tmp_path, monkeypatch, [delegates("one", "two", agent="worker"), text("done")], child, permission_mode="accept-edits")
    (s.ws.root / "shared.txt").write_text("x\n", encoding="utf-8")
    s.agent.run("go")
    said = "\n".join(results(s))
    assert said.count("Edited shared.txt") == 1 and "changed since you read it" in said
    assert (s.ws.root / "shared.txt").read_text(encoding="utf-8").strip() in ("one", "two")


def test_questions_come_one_at_a_time_and_say_who_asks(tmp_path, monkeypatch):
    asked, inside = [], threading.Lock()

    def approve(call, tool, decision=None):
        assert inside.acquire(blocking=False) and threading.current_thread() is main
        time.sleep(0.05)
        asked.append(decision.notes[-1])
        inside.release()
        return True

    def child(task, step, messages):
        return tool_calls(ToolCall(task, "write_file", {"path": f"{task}.txt", "content": task})) if step == 0 else text("ok")
    main = threading.current_thread()
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b", agent="worker"), text("done")], child, approver=approve)
    s.agent.run("go")
    assert sorted(asked) == ["asked by the sub-agent 'worker 1'", "asked by the sub-agent 'worker 2'"]
    assert (s.ws.root / "a.txt").exists() and (s.ws.root / "b.txt").exists()


def test_only_the_report_of_the_one_that_read_something_untrusted_is_fenced(tmp_path, monkeypatch):
    def child(task, step, messages):
        if task == "a" and step == 0:
            return tool_calls(ToolCall("r", "read_file", {"path": "shop.py"}))
        time.sleep(0.1)
        return text("report " + task)
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b"), text("done")], child)
    s.permissions.taint.trusted = False
    s.agent.run("go")
    assert "<untrusted" in results(s)[0] and "<untrusted" not in results(s)[1]


# --- Esc -----------------------------------------------------------------------------------------------------------------------

def test_esc_ends_the_request_at_once_and_nothing_runs_afterwards(tmp_path, monkeypatch):
    release, waiting = threading.Event(), threading.Barrier(3, timeout=10)

    def child(task, step, messages):
        waiting.wait()                       # both are at the model, and the test knows it
        release.wait(10)
        return tool_calls(ToolCall(task, "write_file", {"path": f"{task}.txt", "content": "late"}))
    s, _ = cloud(tmp_path, monkeypatch, [delegates("a", "b", agent="worker"), text("done")], child, permission_mode="accept-edits")
    reads, real, armed = s.ws.reads, s.ui, threading.Event()

    def ui(kind, data):
        if kind == "progress":               # what the page's Stop and the terminal's Esc do, on this thread
            armed.set()
            raise KeyboardInterrupt
        return real(kind, data)
    ui.info = ui.warn = ui.retry = lambda *a, **k: None
    s.ui = ui
    threading.Thread(target=waiting.wait, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        s.agent.run("go")
    assert armed.is_set() and time.monotonic() - started < 5          # it didn't wait for the replies
    release.set()
    time.sleep(0.4)                                                    # the late replies come in, and are dropped
    assert not list(s.ws.root.glob("?.txt")) and s.actor is None and s.ws.reads is reads and s.side is None
    s.ui, s.provider.inner = real, Cloud([text("still fine")], None)
    assert s.agent.run("go on") == "still fine"


# --- when ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("provider, url, remote", [
    ("nvidia", None, True), ("anthropic", None, True), ("openrouter", None, True), ("openai", "https://gateway.example/v1", True), ("ollama", None, False),
    ("lmstudio", None, False), ("ollama-openai", None, False), ("openai", "http://localhost:8000/v1", False), ("openai", "http://127.0.0.1:1234", False),
    ("openai", "http://[::1]:80", False), ("openai", "http://192.168.1.20:8000/v1", False), ("openai", "http://gpu-box:8000", False), ("openai", "http://gpu.local", False),
])
def test_a_cloud_model_is_told_by_its_address(provider, url, remote):
    assert is_remote(provider, url) is remote


def test_auto_follows_the_provider_and_a_local_model_keeps_one_at_a_time(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    batch, one = s.agent.tools.get("delegate_batch"), s.agent.tools.get("delegate")
    assert s.subagent_width() == 1 and "one after another" in batch.description and "same time" not in one.description and TOGETHER_LINE not in s.agent.messages[0].content
    was = batch.description, one.description
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-not-real")
    s.switch_provider("nvidia", "org/model")
    assert s.subagent_width() == 3 and "at the same time" in batch.description and "same time" in one.description and TOGETHER_LINE in s.agent.messages[0].content
    assert "up to 3 work at the same time" in commands._agents(s, "")
    s.reload_agents()
    assert one.description.count("same time") == 1
    s.switch_provider("ollama", "m")
    assert s.subagent_width() == 1 and (batch.description, one.description) == was
    s.settings.parallel_subagents, s.settings.engine = 4, "direct"
    assert s.subagent_width() == 1                          # the direct engine has room for one model on the GPU


@pytest.mark.parametrize("value", [0, 7, "on", True, -1])
def test_a_wrong_setting_is_refused(value):
    with pytest.raises(ConfigError, match="parallel_subagents"):
        config.check_layer({"parallel_subagents": value}, "user")
