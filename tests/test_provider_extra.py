"""A tool call's fields OpenAI's format doesn't have (Gemini's thought signature) go back exactly as they came."""
import json

import httpx

from harness.messages import Message, ToolCall, message_from_dict, message_to_dict
from harness.providers.openai_compat import OpenAICompatProvider

SIG = {"google": {"thought_signature": "abc=="}}


def server(handler):
    seen = []

    def wrapped(request):
        seen.append(json.loads(request.content))
        return handler(request)

    return OpenAICompatProvider("m", base_url="https://api.example/v1", transport=httpx.MockTransport(wrapped)), seen


def reply_with(call: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [call]},
                                                  "finish_reason": "tool_calls"}]})


def echo(provider, seen, reply) -> dict:
    """The tool call of the second request's assistant message."""
    history = [Message.user("hi"), reply.message, Message.tool_result(reply.message.tool_calls[0], "ok")]
    return provider.body(history, [], stream=False)["messages"][1]["tool_calls"][0]


def test_signature_round_trip():
    call = {"id": "c1", "type": "function", "extra_content": SIG, "function": {"name": "t", "arguments": "{}"}}
    provider, seen = server(lambda r: reply_with(call))
    reply = provider.chat([Message.user("hi")], [])
    assert reply.message.tool_calls[0].extra == {"extra_content": SIG}
    assert echo(provider, seen, reply) == call


def test_function_level_key():
    call = {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}", "sig": "x"}}
    provider, seen = server(lambda r: reply_with(call))
    reply = provider.chat([Message.user("hi")], [])
    assert reply.message.tool_calls[0].extra == {"function": {"sig": "x"}}
    assert echo(provider, seen, reply) == call


def test_streaming_field_in_a_later_chunk():
    def chunk(tc):
        return {"choices": [{"delta": {"tool_calls": [tc]}}]}
    chunks = [chunk({"index": 0, "id": "c1", "function": {"name": "t", "arguments": "{"}}),
              chunk({"index": 0, "function": {"arguments": "}"}, "extra_content": {"google": {}}}),
              chunk({"index": 0, "extra_content": SIG}),
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    provider, seen = server(lambda r: httpx.Response(200, content=body.encode()))
    reply = list(provider.stream([Message.user("hi")], []))[-1]
    assert reply.message.tool_calls[0].extra == {"extra_content": SIG}
    assert echo(provider, seen, reply)["extra_content"] == SIG


def test_no_extra_body_unchanged():
    provider, seen = server(lambda r: reply_with({"id": "c1", "function": {"name": "t", "arguments": "{}"}}))
    reply = provider.chat([Message.user("hi")], [])
    assert reply.message.tool_calls[0] == ToolCall("c1", "t", {})
    assert echo(provider, seen, reply) == {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}


def test_saved_round_trip_and_old_chat():
    m = Message("assistant", "", tool_calls=[ToolCall("c1", "t", {}, {"extra_content": SIG})])
    assert message_from_dict(json.loads(json.dumps(message_to_dict(m)))) == m
    old = {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "t", "arguments": {}}]}
    assert message_from_dict(old).tool_calls[0].extra == {}
    assert "extra" not in message_to_dict(message_from_dict(old))["tool_calls"][0]
