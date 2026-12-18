"""Lessons 06-09: the loop, its stop reasons, rollback, and approval of tools that change things."""
import pytest

from harness.agent import DENIED, NO_APPROVER, Agent
from harness.tools.base import tool
from tests.fakes import ScriptedProvider, call, calls, final

log: list[str] = []


@tool(read_only=True)
def look(path: str) -> str:
    """Look at a file."""
    return f"contents of {path}"


@tool
def change(path: str) -> str:
    """Change a file."""
    log.append(path)
    return f"changed {path}"


@pytest.fixture(autouse=True)
def clear_log():
    log.clear()


def make(replies, approve=None, **kw):
    events = []
    agent = Agent(ScriptedProvider(replies), [look, change], "system",
                  on_event=lambda k, d: events.append((k, d)), approve=approve, **kw)
    return agent, events


def tool_results(agent):
    return [m.content for m in agent.messages if m.role == "tool"]


def test_completed():
    agent, _ = make([calls(call("look", path="a")), final("done")])
    assert agent.run("hi") == "done"
    assert agent.stop_reason == "completed"
    assert tool_results(agent) == ["contents of a"]
    assert [m.role for m in agent.messages] == ["system", "user", "assistant", "tool", "assistant"]
    assert (agent.usage.input_tokens, agent.usage.output_tokens) == (20, 10)


def test_max_steps():
    agent, _ = make([calls(call("look", path="a"))] * 3, max_steps=3)
    assert "limit of 3 steps" in agent.run("hi")
    assert agent.stop_reason == "max_steps"


def test_read_only_tools_never_ask():
    asked = []
    agent, _ = make([calls(call("look", path="a")), final("ok")], approve=lambda c, t: asked.append(c) or True)
    agent.run("hi")
    assert asked == []


def test_changing_tools_ask_and_respect_the_answer():
    agent, events = make([calls(call("change", path="a")), final("ok")], approve=lambda c, t: False)
    agent.run("hi")
    assert log == []                                  # never ran
    assert tool_results(agent) == [DENIED]
    assert ("tool_denied", agent.messages[2].tool_calls[0]) in events

    agent, _ = make([calls(call("change", path="b")), final("ok")], approve=lambda c, t: True)
    agent.run("hi")
    assert log == ["b"]


def test_a_no_can_carry_a_reason_for_the_model():
    """upgrade U11: ("no", why) is truthy as a tuple, so it must be read before the plain yes/no test."""
    agent, events = make([calls(call("change", path="a")), final("ok")], approve=lambda c, t: ("no", "  use the test db  "))
    agent.run("hi")
    assert log == [] and tool_results(agent) == [DENIED + " The user said: use the test db"]
    assert agent.denied and ("tool_denied", agent.messages[2].tool_calls[0]) in events

    agent, _ = make([calls(call("change", path="a")), final("ok")], approve=lambda c, t: ("no", ""))
    agent.run("hi")
    assert log == [] and tool_results(agent) == [DENIED] and agent.denied

    agent, _ = make([calls(call("change", path="a")), final("ok")], approve=lambda c, t: ("no", "x" * 900))
    agent.run("hi")
    assert tool_results(agent) == [DENIED + " The user said: " + "x" * 500]


def test_no_approver_means_deny():
    agent, _ = make([calls(call("change", path="a")), final("ok")])
    agent.run("hi")
    assert log == [] and tool_results(agent) == [NO_APPROVER]


def test_invalid_calls_never_reach_approval():
    asked = []
    agent, _ = make([calls(call("change", file="a")), final("ok")], approve=lambda c, t: asked.append(c) or True)
    agent.run("hi")
    assert asked == [] and tool_results(agent)[0].startswith("Error: invalid arguments for change")


def test_rollback_on_error_and_cancel():
    class Exploding:
        model = "x"
        def __init__(self, exc):
            self.exc, self.n = exc, 0
        def chat(self, messages, tools):
            self.n += 1
            if self.n == 2:
                raise self.exc
            return calls(call("look", path="a"))

    for exc, reason in [(RuntimeError("server died"), "error"), (KeyboardInterrupt(), "cancelled")]:
        agent = Agent(Exploding(exc), [look], "system")
        with pytest.raises(type(exc)):
            agent.run("hi")
        assert [m.role for m in agent.messages] == ["system"]
        assert agent.stop_reason == reason


def test_repeated_identical_calls_get_a_note():
    @tool(read_only=True)
    def fail() -> str:
        """Always the same error."""
        raise RuntimeError("nope")

    provider = ScriptedProvider([calls(call("fail", id=str(i))) for i in range(3)] + [final("done")])
    agent = Agent(provider, [fail], "s")
    agent.run("go")
    results = [m.content for m in agent.messages if m.role == "tool"]
    assert "[note:" not in results[0]
    assert "exactly this call 2 times" in results[1] and "exactly this call 3 times" in results[2]


# --- an interrupted turn keeps the changes that really happened (upgrade B2) ---------------------

class Interrupted:
    """Answers with the scripted replies; an exception in the script is raised instead."""
    model = "x"

    def __init__(self, *script):
        self.script = list(script)

    def chat(self, messages, tools):
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def test_interrupt_after_a_change_keeps_history(tmp_path):
    @tool
    def write(path: str) -> str:
        """Write a file."""
        (tmp_path / path).write_text("x")
        return f"wrote {path}"

    for exc, reason in [(KeyboardInterrupt(), "cancelled"), (RuntimeError("server died"), "error")]:
        events = []
        agent = Agent(Interrupted(calls(call("write", path="a.txt")), exc), [write], "system",
                      on_event=lambda k, d, events=events: events.append((k, d)), approve=lambda c, t: True)
        with pytest.raises(type(exc)):
            agent.run("hi")
        assert (tmp_path / "a.txt").exists()
        assert [m.role for m in agent.messages] == ["system", "user", "assistant", "tool", "user"]
        assert agent.messages[3].content == "wrote a.txt" and "stopped part-way" in agent.messages[4].content
        assert agent.stop_reason == reason
        assert ("interrupted", 0) in events and not [k for k, _ in events if k == "rolled_back"]
        (tmp_path / "a.txt").unlink()


def test_interrupt_during_a_change_closes_the_call():
    @tool
    def slow(path: str) -> str:
        """Takes long enough to be interrupted."""
        raise KeyboardInterrupt

    events = []
    agent = Agent(Interrupted(calls(call("slow", path="a"), call("slow", path="b"))), [slow], "system",
                  on_event=lambda k, d: events.append((k, d)), approve=lambda c, t: True)
    with pytest.raises(KeyboardInterrupt):
        agent.run("hi")
    answers = [m for m in agent.messages if m.role == "tool"]
    assert len(answers) == 2 and all("may or may not have run" in m.content for m in answers)
    assert ("interrupted", 2) in events and agent.messages[-1].role == "user"


def test_interrupt_with_only_reads_still_rolls_back_after_a_refused_change():
    agent = Agent(Interrupted(calls(call("change", path="a")), KeyboardInterrupt()), [look, change], "system")
    with pytest.raises(KeyboardInterrupt):
        agent.run("hi")                       # the change was refused (no approver): nothing ran
    assert [m.role for m in agent.messages] == ["system"]


# --- carrying on after the output-token limit (upgrade U3) -----------------------------------

def cut(content: str):
    from harness.messages import Message, Reply, Usage
    return Reply(Message("assistant", content), "max_tokens", Usage(10, 5))


def test_a_reply_cut_off_by_the_output_limit_is_continued_and_joined():
    agent, events = make([cut("The answer "), cut("is cut "), final("in three.")])
    assert agent.run("hi") == "The answer is cut in three."
    assert agent.stop_reason == "completed" and len(agent.provider.requests) == 3
    notes = [m.content for m in agent.messages if m.role == "user" and "cut off by the output limit" in m.content]
    assert len(notes) == 2 and [d for k, d in events if k == "continue"] == [1, 2]


def test_a_continued_reply_that_ends_in_a_tool_call_is_not_part_of_the_answer():
    agent, _ = make([cut("Let me look "), calls(call("look", path="a")), final("It says hi.")])
    assert agent.run("hi") == "It says hi."            # the cut-off text was a preamble to the call, not the answer
    assert agent.stop_reason == "completed" and agent.continues == 1


def test_after_the_continues_run_out_the_reply_is_cut_off_as_before():
    agent, _ = make([cut("a "), cut("b "), cut("c")])
    out = agent.run("hi")
    assert out == "a b c\n\n(reply cut off: output token limit reached)" and agent.stop_reason == "max_tokens"
    assert len(agent.provider.requests) == 3


def test_continues_start_again_with_each_request():
    agent, _ = make([cut("a"), final("b"), cut("c"), final("d")])
    assert agent.run("one") == "ab" and agent.run("two") == "cd"


# --- more interruptions: after a summary, and inside a batch (upgrade B2) -------------------------

def unanswered(agent):
    """Tool call ids that have no result, and result ids answered more than once."""
    asked = [c.id for m in agent.messages if m.role == "assistant" for c in m.tool_calls]
    answered = [m.tool_call_id for m in agent.messages if m.role == "tool"]
    return [i for i in asked if i not in answered], sorted({i for i in answered if answered.count(i) > 1})


def test_interrupt_in_a_turn_that_was_summarised_after_a_change_keeps_a_valid_history(tmp_path):
    from harness.context.tokens import ContextBudget
    from harness.messages import Message, Reply, Usage

    @tool
    def write(path: str) -> str:
        """Write a file."""
        (tmp_path / path).write_text("x")
        return f"wrote {path}"

    @tool(read_only=True)
    def big(n: str) -> str:
        """A lot of text."""
        return "\n".join(f"row {i:03}: value {(i * 7919 + int(n)) % 100000:05} status ok" for i in range(120))

    summary = Reply(Message("assistant", "Request: go.\nDone: wrote a.txt, read three big files."), "end", Usage(10, 5))
    script = [calls(call("write", id="w", path="a.txt"))] + [calls(call("big", id=f"b{n}", n=str(n))) for n in range(3)] + [summary, KeyboardInterrupt()]
    events = []
    agent = Agent(Interrupted(*script), [write, big], "system", stream=False, context=ContextBudget(8_192, 2_048), auto_compact=True,
                  approve=lambda c, t: True, on_event=lambda k, d: events.append(k))
    with pytest.raises(KeyboardInterrupt):
        agent.run("go")
    assert agent.compactions == 1 and (tmp_path / "a.txt").exists()
    roles = [m.role for m in agent.messages]
    assert roles[0] == "system" and roles[1] == "user" and roles[-1] == "user"
    assert agent.messages[1].content.startswith("[Summary") and "stopped part-way" in agent.messages[-1].content
    assert unanswered(agent) == ([], [])                                      # nothing dangling, nothing answered twice
    # the write ran before the summary and was summarised away: its result is in the summary, not kept as a message
    assert "wrote a.txt" in agent.messages[1].content and not any(m.tool_call_id == "w" for m in agent.messages if m.role == "tool")
    assert 2 <= agent.turn_start <= len(agent.messages)
    assert agent.stop_reason == "cancelled" and "interrupted" in events and "rolled_back" not in events


def test_interrupt_in_a_later_batch_answers_every_call_once():
    @tool(read_only=True, concurrency_safe=True)
    def peek(path: str) -> str:
        """Read-only, so these calls share one parallel batch."""
        return f"saw {path}"

    @tool
    def slow(path: str) -> str:
        """Gets interrupted."""
        raise KeyboardInterrupt

    reply = calls(call("peek", id="r1", path="a"), call("peek", id="r2", path="b"), call("peek", id="r3", path="c"),
                  call("slow", id="w1", path="d"), call("slow", id="w2", path="e"))
    agent = Agent(Interrupted(reply), [peek, slow], "system", approve=lambda c, t: True)
    assert [[c.id for c in b] for b in agent.batches(reply.message.tool_calls)] == [["r1", "r2", "r3"], ["w1"], ["w2"]]
    with pytest.raises(KeyboardInterrupt):
        agent.run("hi")
    assert unanswered(agent) == ([], [])
    by_id = {m.tool_call_id: m.content for m in agent.messages if m.role == "tool"}
    assert [by_id[i] for i in ("r1", "r2", "r3")] == ["saw a", "saw b", "saw c"]          # finished reads are kept
    assert all("may or may not have run" in by_id[i] for i in ("w1", "w2"))
    assert agent.messages[-1].role == "user" and agent.changes_started


def test_no_continue_sends_one_call_now_note_then_stops():
    from harness.agent import CALL_NOW
    agent, events = make([cut("You're absolutely right "), cut("I see "), cut("never reached")])
    agent.no_continue = True
    out = agent.run("hi")
    assert agent.stop_reason == "max_tokens" and len(agent.provider.requests) == 2 and "cut off" in out
    assert [m.content for m in agent.messages if m.role == "user"].count(CALL_NOW) == 1
    assert not any("cut off by the output limit" in m.content for m in agent.messages if m.role == "user")


def test_no_continue_leaves_a_cut_reply_with_a_tool_call_alone():
    agent, _ = make([calls(call("look", path="a")), final("done")])
    agent.no_continue = True
    assert agent.run("hi") == "done" and agent.stop_reason == "completed"


def test_the_third_repeat_says_the_next_one_ends_the_request():
    @tool(read_only=True)
    def fail() -> str:
        """Always the same error."""
        raise RuntimeError("nope")

    agent = Agent(ScriptedProvider([calls(call("fail", id=str(i))) for i in range(3)] + [final("done")]), [fail], "s")
    agent.run("go")
    results = [m.content for m in agent.messages if m.role == "tool"]
    assert "ends this request" not in results[1] and "ends this request" in results[2] and "exactly this call 3 times with the same result" in results[2]


def test_a_known_error_gets_a_next_step_and_one_that_has_advice_does_not():
    from harness.agent import next_hint
    assert next_hint("read_file", "Error: no file named 'a.py'.").endswith("\nNext: list_dir the parent folder or glob for the name, then use the exact path.")
    assert next_hint("run_shell", "exit code 1 (failure)\nfoo: command not found").endswith("or use another tool.")
    assert next_hint("edit_file", "Error: no file named 'a'. To create a new file, use write_file") == "Error: no file named 'a'. To create a new file, use write_file"
    assert next_hint("read_file", "fine") == "fine"
    agent, _ = make([calls(call("nothing")), final("x")])
    agent.run("go")
    assert "Next: call one of the available tools" in tool_results(agent)[0]
