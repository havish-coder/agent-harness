"""Stage G-e: a reply cut off while thinking is continued from a summary of its reasoning, not from nothing."""
from types import SimpleNamespace

import pytest

from harness.agent import CALL_NOW, CUT_NOTE, THOUGHT_NOTE, Agent
from harness.messages import Message, Reply, Usage
from harness.providers.base import ProviderError, TextDelta, ThinkingDelta
from harness.providers.fake import text
from harness.tools import base
from tests.test_proof_flow import Rec, make_session
from tests.test_stuck import audited

LONG = "I should first check the file. " * 30       # 930 chars of reasoning


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test, or a later test file sees this one's."""
    monkeypatch.setattr(base, "SCALE", base.SCALE)


class Streamer:
    """A streaming model: each script entry is (thinking, reply)."""

    def __init__(self, script):
        self.model, self.script, self.requests = "m", list(script), []

    def chat(self, messages, tools):
        raise AssertionError("the agent should stream")

    def stream(self, messages, tools):
        self.requests.append(list(messages))
        thought, reply = self.script.pop(0)
        if thought:
            yield ThinkingDelta(thought[:10])
            yield ThinkingDelta(thought[10:])
        yield TextDelta(reply.message.content or "")
        yield reply


def cut(content="", usage=None):
    return Reply(Message("assistant", content), "max_tokens", usage or Usage())


def agent_with(script, summarise="DEFAULT", **kw):
    got = []
    agent = Agent(Streamer(script), [], "system", **kw)
    if summarise == "DEFAULT":
        summarise = lambda t: got.append(t) or "it decided to read a.py"    # noqa: E731
    agent.summarise_thinking = summarise
    return agent, got


def notes(agent):
    return [m.content for m in agent.messages if m.role == "user" and m.content.startswith("[Note from the harness")]


def test_reply_thinking_is_filled_from_the_deltas_and_old_constructors_work():
    agent, _ = agent_with([("abc" * 10, text("ok"))])
    assert agent.call_model([]).thinking == "abc" * 10
    assert Reply(Message("assistant", "x"), "end", Usage()).thinking == ""
    assert text("x").thinking == ""


def test_a_cut_off_with_long_reasoning_gets_the_summary_once():
    agent, got = agent_with([(LONG, cut()), ("", text("the answer"))])
    assert agent.run("hi") == "the answer" and got == [LONG]
    assert notes(agent) == [THOUGHT_NOTE.format(summary="it decided to read a.py")] and agent.continues == 1


def test_short_reasoning_or_no_hook_keeps_the_plain_note():
    agent, got = agent_with([("short thought", cut()), ("", text("ok"))])
    agent.run("hi")
    assert notes(agent) == [CUT_NOTE] and got == []
    agent, _ = agent_with([(LONG, cut()), ("", text("ok"))], summarise=None)
    agent.run("hi")
    assert notes(agent) == [CUT_NOTE]


def test_a_plan_steps_retry_gets_the_summary_and_call_one_tool_now():
    agent, got = agent_with([(LONG, cut()), ("", text("ok"))])
    agent.no_continue = True
    agent.run("hi")
    [note] = notes(agent)
    assert "it decided to read a.py" in note and note.endswith("Call one tool now.") and len(got) == 1
    agent, _ = agent_with([("short", cut()), ("", text("ok"))])
    agent.no_continue = True
    agent.run("hi")
    assert notes(agent) == [CALL_NOW]


def test_the_summary_still_counts_as_a_continue():
    agent, got = agent_with([(LONG, cut()), (LONG, cut()), (LONG, cut())])
    assert "reply cut off" in agent.run("hi") and agent.continues == 2 and len(got) == 2


# --- the session's summary ---------------------------------------------------------------------------------------------------------

class Summariser:
    def __init__(self, *replies, error=None):
        self.model, self.replies, self.error, self.requests = "summ", list(replies), error, []

    def chat(self, messages, tools):
        self.requests.append((list(messages), tools))
        if self.error:
            raise self.error
        return self.replies.pop(0)


def session(tmp_path, monkeypatch, summariser, **settings):
    s = make_session(tmp_path, monkeypatch, ui=Rec(), **({"model": "instruct", "summary_model": "summ"} | settings))
    s.agent.messages[:] = [Message("system", "s"), Message.user("T" * 3000)]
    s.agent.turn_start = 1
    built = []
    s.make_provider = lambda model, main=False: built.append((model, main)) or summariser
    s.built, s.used = built, []
    s.use_model = lambda *a, **k: s.used.append(a)
    s.got = audited(s)
    return s


def answer(content, stop="end"):
    return Reply(Message("assistant", content), stop, Usage(7, 3))


def test_the_summary_comes_from_its_own_provider_and_is_accounted(tmp_path, monkeypatch):
    summ = Summariser(answer("  decided: read a.py  "), answer("again"))
    s = session(tmp_path, monkeypatch, summ)
    before = s.limits.tokens
    assert s.summarise_thinking("R" * 30000) == "decided: read a.py"
    [(messages, tools)] = summ.requests
    assert tools == [] and messages[0].role == "system" and "at most 8 short lines" in messages[0].content
    user = messages[1].content
    assert user.count("T") == 1501 and user.count("R") == 24001                             # the task and the reasoning are clipped
    assert s.limits.tokens == before + 10                                                    # side_reply: the call counts against the limits
    [(kind, kw)] = [x for x in s.got if x[0] == "thinking_summary"]
    assert kw["model"] == "summ" and kw["chars_in"] == 24000 and kw["chars_out"] == 18 and kw["fallback"] is False and "seconds" in kw
    assert any("summ summarises" in i for i in s.ui.infos)
    s.summarise_thinking("again")
    assert s.built == [("summ", True)] and s.used == []                                       # built once and kept; use_model never called
    s.settings.summary_model = "other"
    s.summarise_thinking("again")
    assert s.built == [("summ", True), ("other", True)]                                      # rebuilt when the model changes


def test_the_summary_is_clipped(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, Summariser(answer("x" * 5000)))
    assert s.summarise_thinking("R") == "x" * 1200


@pytest.mark.parametrize("summ", [Summariser(error=ProviderError("down")), Summariser(error=ValueError("odd")), Summariser(answer("  ")),
                                  Summariser(answer("", "max_tokens"))])
def test_a_failed_empty_or_cut_summary_gives_the_tail(tmp_path, monkeypatch, summ):
    s = session(tmp_path, monkeypatch, summ)
    out = s.summarise_thinking("a" * 3000 + "END")
    assert out == "(the end of your reasoning, not summarised)\n" + ("a" * 3000 + "END")[-2000:]
    assert [kw["fallback"] for k, kw in s.got if k == "thinking_summary"] == [True]


def test_esc_during_the_summary_is_not_swallowed(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, Summariser(error=KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        s.summarise_thinking("R")


def test_without_a_summary_model_the_tail_is_used_when_model_is_in_use(tmp_path, monkeypatch):
    summ = Summariser()
    s = session(tmp_path, monkeypatch, summ, summary_model="")
    s.provider = SimpleNamespace(model="instruct")                                            # the model in use is `model`: nobody else to ask
    assert s.summarise_thinking("R" * 3000) == "(the end of your reasoning, not summarised)\n" + "R" * 2000
    assert summ.requests == [] and s.built == [] and s.got == [] and s.ui.infos == []


def test_settings_model_summarises_while_a_plan_model_is_in_use(tmp_path, monkeypatch):
    summ = Summariser(answer("fine"))
    s = session(tmp_path, monkeypatch, summ, summary_model="")
    s.provider = SimpleNamespace(model="thinker")                                             # plan mode runs the thinking model
    assert s.summarise_thinking("R" * 600) == "fine" and s.built == [("instruct", True)] and s.used == []


def test_utility_model_summarises_unless_summary_model_is_set_and_is_dropped_on_a_provider_switch(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, Summariser(answer("fine"), answer("fine")), summary_model="", utility_model="util")
    s.provider = SimpleNamespace(model="thinker")
    assert s.summarise_thinking("R" * 600) == "fine" and s.built == [("util", True)]
    s.settings.summary_model = "summ"                                                         # summary_model still wins
    s.summarise_thinking("R")
    assert s.built[-1] == ("summ", True)
    s.make_provider = lambda model, main=False: SimpleNamespace(model=model or "m")
    s.switch_provider("gemini", "gemini-x")
    assert s.settings.utility_model == "" and s.settings.summary_model == ""


def test_the_hook_is_wired_and_the_setting_loads(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    assert s.agent.summarise_thinking == s.summarise_thinking and s.settings.summary_model == ""
    from harness import config
    assert config.TYPES["summary_model"] == (str,)


def test_a_whole_cut_off_request_uses_the_session_summary(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, Summariser(answer("it was reading a.py")))
    s.agent.messages[:] = [Message("system", "s")]
    s.agent.turn_start = 1
    s.agent.provider = Streamer([(LONG, cut()), ("", text("done"))])
    s.agent.stream = True
    assert s.agent.run("go") == "done"
    assert "it was reading a.py" in notes(s.agent)[0]
