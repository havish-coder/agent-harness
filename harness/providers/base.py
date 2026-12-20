"""Lessons 05 and 16: the provider interface. Every LLM backend the harness can use implements this.

Tool schemas passed to a provider use a neutral shape:
    {"name": "read_file", "description": "...", "parameters": {<JSON Schema>}}
Each provider wraps them in its own vendor format.

Streaming (Lesson 16) is optional: a provider that has `stream()` yields text as it is
generated, then the complete Reply as its last item.
"""
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from harness.messages import Message, Reply

# What servers say when the prompt doesn't fit the window (upgrade U2): the agent makes room and asks again.
OVERFLOW = re.compile(r"prompt is too long|context length|context_length_exceeded|maximum context|too many tokens|context window|available context size", re.I)
# What servers say when a quota or rate limit is used up (a 429, or a 400/403 with one of these words in the body)
QUOTA = re.compile(r"RESOURCE_EXHAUSTED|quota|rate.?limit|insufficient_quota|billing", re.I)
LOOP_MARK = "[repetitive output stopped by the harness]"      # what stays in the history in place of a loop


def is_overflow(status: int, text: str) -> bool:
    """Only a 400/413 is a too-long prompt; a 429 "too many tokens per minute" just needs a wait."""
    return status in (400, 413) and bool(OVERFLOW.search(text))


def is_quota(status: int, text: str) -> bool:
    """A quota or rate limit that is used up: any 429, or a 400/403 whose body says so (a too-long prompt is not one)."""
    return status == 429 or (status in (400, 403) and bool(QUOTA.search(text)) and not is_overflow(status, text))


def looping(text: str) -> bool:
    """Has the end of this text been written over and over? A short piece five times, or a long one four times (a whole function, again and again).
    ponytail: exact repeats only; a loop that changes a number each time runs on to the output limit."""
    return any(len(text) >= window and text[-window:].count(text[-piece:]) >= times for piece, window, times in ((120, 2_400, 5), (200, 8_000, 4)))


def loop_stop(stop: str, text: str, calls: list) -> str:
    """The stop reason of a finished reply: "loop" when it ended (or hit the limit) with text that repeats, so a reply that wasn't streamed is caught too."""
    return "loop" if not calls and stop in ("end", "max_tokens") and looping(text) else stop


def unloop(text: str) -> str:
    """The text up to where the repetition starts, then a marker: later turns copy what they find in the history, so the loop itself must not stay.
    ponytail: the first place the last 120 characters occur; at worst one partial copy of the repeated piece stays."""
    return text[:text.find(text[-120:])] + LOOP_MARK if looping(text) else text


class ProviderError(Exception):
    """The model backend failed: unreachable, unknown model, bad request, timeout..."""

    def __init__(self, message: str, status: int | None = None, retryable: bool = False,
                 retry_after: float | None = None, overflow: bool = False, quota: bool = False):
        # redacted here, not at each caller: the text may carry what a server echoed back, a key included (stage I)
        from harness.security.redact import redacted
        super().__init__(redacted(message))
        self.status = status            # HTTP status, if there was one
        self.retryable = retryable      # worth trying again? (Lesson 19)
        self.retry_after = retry_after  # seconds the server asked us to wait, if it said
        self.overflow = overflow        # the prompt was too long for the window (upgrade U2)
        self.quota = quota              # the provider's quota or rate limit is used up


@dataclass
class TextDelta:
    """A piece of the answer, as soon as the model produced it."""
    text: str


@dataclass
class ThinkingDelta:
    """A piece of the model's reasoning, for models that think before answering."""
    text: str


StreamItem = TextDelta | ThinkingDelta | Reply


class Provider(Protocol):
    model: str

    def chat(self, messages: list[Message], tools: list[dict]) -> Reply:
        """Send the whole conversation plus tool schemas; return the model's next message."""
        ...


@runtime_checkable
class StreamingProvider(Provider, Protocol):
    def stream(self, messages: list[Message], tools: list[dict]) -> Iterator[StreamItem]:
        """Like chat(), but yield TextDelta/ThinkingDelta items while generating, then the Reply."""
        ...
