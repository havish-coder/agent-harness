"""NVIDIA's API catalog is a provider like the other OpenAI-compatible ones: its own key, sent only to its own server."""
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

from harness.context.windows import resolve_window
from harness.headless import HeadlessUI
from harness.messages import Message
from harness.providers.base import ProviderError, TextDelta, ThinkingDelta
from harness.providers.factory import KEY_NAMES, KeyHostError, list_models, make_provider
from harness.providers.openai_compat import OpenAICompatProvider
from harness.providers.retry import RetryNotice

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import model_speed  # noqa: E402

MODEL = "qwen/qwen4-35b-a3b"


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-not-real")


def test_it_needs_a_key_and_says_how_to_give_one(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="/key nvidia"):
        make_provider("nvidia", MODEL)
    assert "NVIDIA_API_KEY" in KEY_NAMES                      # so /key and a project's .env may set it


def test_a_request_goes_to_nvidia_with_the_key_and_the_tools(key):
    seen = []

    def server(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "1", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}]}, "finish_reason": "tool_calls"}]})

    provider = make_provider("nvidia", MODEL)
    provider.http = httpx.Client(base_url=provider.base_url, headers=provider.http.headers, transport=httpx.MockTransport(server))
    reply = provider.chat([Message.user("read a.py")], [{"name": "read_file", "description": "", "parameters": {}}])
    assert str(seen[0].url) == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer dummy-not-real" and json.loads(seen[0].content)["model"] == MODEL
    assert reply.message.tool_calls[0].arguments == {"path": "a.py"}


def test_a_used_up_limit_is_a_quota_error(key):
    provider = make_provider("nvidia", MODEL)
    provider.http = httpx.Client(base_url=provider.base_url, transport=httpx.MockTransport(lambda r: httpx.Response(429, json={"detail": "Too Many Requests"})))
    with pytest.raises(ProviderError) as e:
        provider.chat([Message.user("hi")], [])
    assert e.value.quota and e.value.status == 429


def test_the_model_list_and_the_key_stays_with_nvidia(key):
    answer = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": "b/two"}, {"id": "a/one"}]}))
    assert list_models("nvidia", transport=answer) == ["a/one", "b/two"]
    with pytest.raises(KeyHostError):
        make_provider("nvidia", MODEL, "https://elsewhere.example/v1")


def test_an_unknown_window_says_to_set_it():
    assert resolve_window("nvidia", "nvidia/some-model", "auto") == (128_000, "auto: 128,000 (unknown model: set context_window)")


def test_a_silent_stream_is_given_up_after_90_seconds_and_can_be_tried_again(key):
    provider = make_provider("nvidia", MODEL)
    seen = []

    def silent(request):
        seen.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("quiet")
    provider.http = httpx.Client(base_url=provider.base_url, transport=httpx.MockTransport(silent))
    with pytest.raises(ProviderError, match="sent nothing for 90 seconds") as e:
        list(provider.stream([Message.user("hi")], []))
    assert e.value.retryable and seen[0]["read"] == 90 and seen[0]["connect"] == 10
    assert OpenAICompatProvider("m").stall == 300                                    # a server that hides its thinking is silent for long


def test_a_line_kept_open_with_comments_only_is_silent_too():
    provider = OpenAICompatProvider("m", stall=0.05)

    class Pings(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(100):
                time.sleep(0.02)
                yield b": ping\n\n"
    provider.http = httpx.Client(base_url=provider.base_url, transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Pings())))
    with pytest.raises(ProviderError, match="sent nothing"):
        list(provider.stream([Message.user("hi")], []))


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
def test_thinking_is_read_under_either_name(field):
    provider = OpenAICompatProvider("m")
    body = "".join(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n" for d in ({field: "hmm"}, {"content": "ok"})) + "data: [DONE]\n\n"
    provider.http = httpx.Client(base_url=provider.base_url, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
    items = list(provider.stream([Message.user("hi")], []))
    assert items[:2] == [ThinkingDelta("hmm"), TextDelta("ok")]


def test_a_retry_is_said_in_words(capsys):
    HeadlessUI().retry(RetryNotice(3, 2.47, ProviderError("the model's server sent nothing for 90 seconds")))
    assert capsys.readouterr().err == "the model's server sent nothing for 90 seconds: trying again in 2 s\n"


def test_the_speed_check_lists_the_models_that_answer_first(key, monkeypatch, capsys):
    def server(request):
        model = json.loads(request.content)["model"]
        if model == "a/silent":
            raise httpx.ReadTimeout("quiet")
        call = {"tool_calls": [{"index": 0, "id": "1", "function": {"name": "read_file", "arguments": "{}"}}]} if model == "b/tools" else {"content": "Sure!"}
        return httpx.Response(200, text=f"data: {json.dumps({'choices': [{'delta': call}]})}\n\ndata: [DONE]\n\n")

    def make(name, model, **kw):
        p = OpenAICompatProvider(model)
        p.http = httpx.Client(base_url=p.base_url, transport=httpx.MockTransport(server))
        return p
    monkeypatch.setattr(model_speed, "make_provider", make)
    monkeypatch.setattr(model_speed, "load_dotenv", lambda root: None)
    assert model_speed.main(["nvidia", "a/silent", "c/talks", "b/tools", "--wait", "5"]) == 0
    first, *rest = capsys.readouterr().out.splitlines()
    assert "b/tools" in first and "ok, called" in first and any("did NOT call" in x for x in rest) and any("sent nothing for 5 seconds" in x for x in rest)
