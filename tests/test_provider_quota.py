"""A used-up quota or rate limit is said plainly, and every provider error is written to the audit log."""
import httpx

from harness.providers import anthropic, ollama, openai_compat
from harness.providers.base import ProviderError
from harness.providers.retry import RetryingProvider
from tests.test_retry import Flaky

KEY = "AIzaSyD-secret-key-0123456789abcdefghijk"


def response(status, body, headers=None):
    return httpx.Response(status, text=body, headers=headers or {})


def wrap(inner, **kw):
    log = []
    return RetryingProvider(inner, sleep=lambda s: None, name="gemini", audit=lambda kind, **f: log.append((kind, f)), **kw), log


def test_a_429_with_retry_after_gives_the_message_and_the_audit_entry():
    e = openai_compat.http_error(response(429, f'{{"error": {{"message": "slow down {KEY}"}}}}', {"retry-after": "60"}))
    assert e.quota and e.retryable
    provider, log = wrap(Flaky(e, e, e, e, e), max_retries=0)
    try:
        provider.chat([], [])
        raise AssertionError("should have raised")
    except ProviderError as raised:
        message = str(raised)
    assert "gemini's quota or rate limit is used up (429)" in message
    assert "about 60 s" in message and "/provider" in message and "/key gemini" in message
    assert KEY not in message and "slow down" not in message
    assert log == [("provider_error", {"provider": "gemini", "model": "flaky", "status": 429, "retry_after": 60.0, "quota": True, "outcome": "ended"})]


def test_a_403_resource_exhausted_body_is_a_quota():
    body = '{"error": {"code": 403, "message": "denied", "status": "RESOURCE_EXHAUSTED"}}'
    for module_error in (openai_compat.http_error(response(403, body)), anthropic.http_error(response(403, body)), ollama.http_error(403, body)):
        assert module_error.quota and not module_error.retryable
    provider, log = wrap(Flaky(openai_compat.http_error(response(403, body))))
    try:
        provider.chat([], [])
    except ProviderError as e:
        assert "quota or rate limit is used up (403)" in str(e) and "wait a minute" in str(e)
    assert log[0][1]["quota"] is True and log[0][1]["outcome"] == "ended"


def test_a_500_is_an_ordinary_error_audited_as_retried_then_ended():
    e = openai_compat.http_error(response(500, "boom"))
    assert not e.quota
    provider, log = wrap(Flaky(e, e), max_retries=1)
    try:
        provider.chat([], [])
    except ProviderError as raised:
        assert "quota" not in str(raised) and "HTTP 500" in str(raised)
    assert [(f["status"], f["quota"], f["outcome"]) for _, f in log] == [(500, False, "retried"), (500, False, "ended")]


def test_a_too_long_prompt_or_a_plain_400_is_not_a_quota():
    assert not openai_compat.http_error(response(400, "prompt is too long: quota of tokens")).quota
    assert not openai_compat.http_error(response(400, "bad request")).quota


def test_falling_back_is_audited_with_both_models():
    e = openai_compat.http_error(response(429, "limit"))
    other = Flaky(answer="from the fallback")
    other.model = "backup"
    provider, log = wrap(Flaky(e, e), max_retries=1, fallback=other)
    assert provider.chat([], []).message.content == "from the fallback"
    assert [f["outcome"] for _, f in log] == ["retried", "fell_back"]
