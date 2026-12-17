"""A small model that starts repeating itself wrote 6,000 tokens into one edit, for minutes, with nothing on the screen (ADR 0068)."""
import json

import httpx

from harness.agent import LOOP_NOTE, MAX_LOOPS, Agent
from harness.messages import Message, Reply, Usage
from harness.providers.base import TextDelta, looping
from harness.providers.fake import ScriptedProvider, text
from harness.providers.ollama import OllamaProvider
from harness.providers.openai_compat import OpenAICompatProvider

FUNCTION = "".join(f"    step_{i} = load(objects, {i})\n" for i in range(40))          # 1,200 characters, none of it a repeat


def test_what_counts_as_repeating():
    assert looping(FUNCTION + "I'll try a different approach to this. " * 70) and looping("x" * 3000) and looping(FUNCTION * 9)
    assert not looping(FUNCTION * 2) and not looping("".join(f"row {i}: {i * 7}\n" for i in range(900))) and not looping("short " * 20)


def sse(*deltas):
    return "".join("data: " + json.dumps({"choices": [{"delta": d, "finish_reason": None}]}) + "\n\n" for d in deltas) + "data: [DONE]\n\n"


def test_the_stream_is_cut_in_text_and_inside_a_tool_call():
    said = [{"content": "Let me see.\n"}, *[{"content": "I'll try a different approach to this. "}] * 900]
    *_, reply = OpenAICompatProvider("m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=sse(*said)))).stream([Message.user("x")], [])
    assert reply.stop_reason == "loop" and reply.message.content.startswith("Let me see.") and len(reply.message.content) < 5000
    call = [{"tool_calls": [{"index": 0, "id": "c", "function": {"name": "edit_file", "arguments": '{"new_string": "'}}]},
            *[{"tool_calls": [{"index": 0, "function": {"arguments": "    data = data + data  # and again, and again\\n"}}]}] * 900]
    *_, reply = OpenAICompatProvider("m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=sse(*call)))).stream([Message.user("x")], [])
    assert reply.stop_reason == "loop" and reply.message.tool_calls == []
    lines = "".join(json.dumps({"message": {"content": "I'll try a different approach to this. "}}) + "\n" for _ in range(900))
    *_, reply = OllamaProvider(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=lines))).stream([Message.user("x")], [])
    assert reply.stop_reason == "loop"


def test_the_model_is_told_and_goes_on_but_not_forever():
    loop = Reply(Message("assistant", "again and again " * 200), "loop", Usage())
    a = Agent(ScriptedProvider([loop, text("One small step: done.")]), [], "sys", stream=False)
    assert a.run("go") == "One small step: done." and sum(m.content == LOOP_NOTE for m in a.messages) == 1
    assert len(a.messages[2].content) <= 600                         # or it would copy its own loop
    loop = Reply(Message("assistant", "again and again " * 200), "loop", Usage())
    a = Agent(ScriptedProvider([loop] * (MAX_LOOPS + 1)), [], "sys", stream=False)
    assert "repeating itself" in a.run("go") and a.stop_reason == "loop"


def test_a_normal_stream_is_untouched():
    parts = [{"content": line} for line in FUNCTION.splitlines(keepends=True)]
    *deltas, reply = OpenAICompatProvider("m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=sse(*parts)))).stream([Message.user("x")], [])
    assert reply.stop_reason == "end" and reply.message.content == FUNCTION and all(isinstance(d, TextDelta) for d in deltas)


def test_the_same_call_four_times_ends_the_request():
    from harness.messages import ToolCall
    from harness.providers.fake import tool_calls
    from harness.tools.base import tool

    @tool(read_only=True)
    def look(path: str) -> str:
        """Look."""
        return "nothing new"
    same = [tool_calls(ToolCall(f"c{i}", "look", {"path": "a"})) for i in range(6)]
    a = Agent(ScriptedProvider(same), [look], "sys", stream=False)
    assert "the same call 4 times" in a.run("go") and a.stop_reason == "stuck" and len([m for m in a.messages if m.role == "tool"]) == 4
