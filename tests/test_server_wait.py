"""A server's own wait time is used: the Retry-After header, or Gemini's body ("retryDelay": "34s"); a wait longer than the budget isn't waited for."""
import random

import httpx
import pytest

from harness.messages import Message
from harness.providers.base import ProviderError
from harness.providers.openai_compat import http_error, server_wait
from harness.providers.retry import RetryingProvider

GEMINI_429 = """[{
  "error": {
    "code": 429,
    "message": "You exceeded your current quota, please check your plan and billing details. Please retry in 34.123s.",
    "status": "RESOURCE_EXHAUSTED",
    "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}]
  }
}]"""


def response(status, text, headers=None):
    return httpx.Response(status, text=text, headers=headers or {})


def test_gemini_list_body_gives_its_message_and_its_wait():
    e = http_error(response(429, GEMINI_429))
    assert e.retryable and e.retry_after == pytest.approx(35.123)      # "retry in 34.123s" (the finer of the two), plus a second
    assert server_wait(response(429, GEMINI_429.replace("Please retry in 34.123s.", ""))) == 35.0     # retryDelay alone
    assert "You exceeded your current quota" in str(e) and "[{" not in str(e)


@pytest.mark.parametrize(("text", "headers", "wait"), [
    ('{"error": {"message": "slow down"}}', {"retry-after": "12"}, 12.0),
    ("Please retry in 7.5s.", {}, 8.5),
    ('{"error": {"message": "busy"}}', {}, None),
    ("", {"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}, None),       # a date isn't read: the usual backoff then
])
def test_server_wait(text, headers, wait):
    assert server_wait(response(429, text, headers)) == wait


class Quota:
    model = "m"

    def __init__(self, wait):
        self.wait, self.calls = wait, 0

    def chat(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            raise ProviderError("HTTP 429 (rate limited)", status=429, retryable=True, retry_after=self.wait)
        return "ok"


def test_a_per_minute_quota_is_waited_out_then_the_call_goes_on():
    sleeps = []
    provider = RetryingProvider(Quota(35.0), sleep=sleeps.append, rng=random.Random(0))
    assert provider.chat([Message.user("hi")], []) == "ok" and sleeps == [35.0]


def test_a_wait_longer_than_the_budget_fails_at_once_without_waiting():
    sleeps, inner = [], Quota(3600.0)                                  # e.g. a daily quota
    provider = RetryingProvider(inner, sleep=sleeps.append, budget=90.0, rng=random.Random(0))
    with pytest.raises(ProviderError, match="rate limited"):
        provider.chat([Message.user("hi")], [])
    assert sleeps == [] and inner.calls == 1


class Busy:
    model = "m"

    def __init__(self, status, fails):
        self.status, self.fails, self.calls = status, fails, 0

    def chat(self, messages, tools):
        self.calls += 1
        if self.calls <= self.fails:
            raise ProviderError("HTTP busy", status=self.status, retryable=True)
        return "ok"


def test_an_overloaded_server_gets_longer_waits_than_a_dropped_connection():
    sleeps = []
    provider = RetryingProvider(Busy(503, 4), sleep=sleeps.append, rng=random.Random(0))
    assert provider.chat([Message.user("hi")], []) == "ok"
    assert len(sleeps) == 4 and 3.7 < sleeps[0] < 6.3 and 30 < sleeps[3] < 50 and sum(sleeps) <= 90      # about 5, 10, 20, 40 s
    quick = []
    RetryingProvider(Busy(500, 1), sleep=quick.append, rng=random.Random(0)).chat([Message.user("hi")], [])
    assert quick[0] < 1                                                                                   # a 500 keeps the short backoff
