"""Lesson 17: a provider for any server that speaks OpenAI's Chat Completions API.

That's OpenAI itself and most of the ecosystem: Groq, OpenRouter, Together, Mistral, DeepSeek,
Gemini's compatibility endpoint, LM Studio, vLLM, llama.cpp's server, and Ollama's /v1.

Differences from Ollama's native API that this adapter handles:
- tool-call arguments are a JSON *string*, not an object, in both directions;
- tool results are linked to calls by `tool_call_id`;
- streaming uses server-sent events (`data: {...}` lines, then `data: [DONE]`), and a tool
  call's arguments arrive in fragments that must be joined by the call's `index`;
- token counts in a stream only come if asked for (`stream_options.include_usage`).
"""
import json
import re
import time
import uuid
from collections.abc import Iterator

import httpx

from opengo.messages import Message, Reply, ToolCall, Usage
from opengo.providers.base import (
    ProviderError,
    StreamItem,
    TextDelta,
    ThinkingDelta,
    is_overflow,
    is_quota,
    loop_stop,
    looping,
)

FINISH = {"stop": "end", "tool_calls": "tool_calls", "function_call": "tool_calls", "length": "max_tokens", "loop": "loop"}


class OpenAICompatProvider:
    def __init__(self, model: str, base_url: str = "https://api.openai.com/v1", api_key: str | None = None,
                 temperature: float | None = None, max_tokens: int | None = None, timeout: float = 300,
                 extra: dict | None = None, transport: httpx.BaseTransport | None = None, stall: float | None = None,
                 service: str = ""):
        self.model = model
        self.service = service                 # the provider's name when this is its own server: a 404 is then checked against its list of models
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.stall = stall or timeout          # seconds a stream may send nothing before it counts as lost
        self.wait = httpx.Timeout(timeout, connect=10, read=self.stall)
        self.extra = extra or {}               # more request fields, for a server that knows them (the direct engine's sampling)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(base_url=self.base_url, headers=headers, transport=transport,
                                 timeout=httpx.Timeout(timeout, connect=10))

    def __repr__(self):   # never show the key, even in a debugger or a log line
        return f"OpenAICompatProvider(model={self.model!r}, base_url={self.base_url!r})"

    def refused(self, r: httpx.Response) -> ProviderError:
        """The error for a refused request. A 404 says little ("404 page not found"), so the service's list says whether the name is wrong."""
        from opengo.context.windows import name_note
        error, note = http_error(r), name_note(self.service, self.model) if r.status_code == 404 else ""
        return ProviderError(f"{error}\n{note} (/model NAME changes it)", status=404) if note else error

    def body(self, messages: list[Message], tools: list[dict], stream: bool) -> dict:
        body: dict = {"model": self.model, "messages": [to_openai(m) for m in messages]} | self.extra
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.max_tokens is not None:
            body["max_tokens"] = self.max_tokens
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return body

    def chat(self, messages: list[Message], tools: list[dict]) -> Reply:
        try:
            r = self.http.post("/chat/completions", json=self.body(messages, tools, stream=False))
        except httpx.ConnectError:
            raise ProviderError(f"cannot connect to {self.base_url}", retryable=True) from None
        except httpx.TimeoutException:
            raise ProviderError("the model took too long to respond", retryable=True) from None
        except httpx.TransportError as e:            # the connection dropped, perhaps in the middle of the answer
            raise ProviderError(f"the connection to the model was lost ({type(e).__name__})", retryable=True) from None
        if r.is_error:
            raise self.refused(r)
        try:
            return from_openai(r.json())
        except ValueError:
            raise ProviderError("the model's reply isn't JSON", retryable=True) from None

    def stream(self, messages: list[Message], tools: list[dict]) -> Iterator[StreamItem]:
        text, finish, usage, timings = "", None, {}, {}
        heard = time.monotonic()               # when the last data came: a server may keep the line open with comments and send nothing
        seen = 0                               # chunks since the last look for a loop
        calls: dict[int, dict] = {}            # index → {"id", "name", "arguments" (joined fragments), "extra"}
        try:
            with self.http.stream("POST", "/chat/completions", json=self.body(messages, tools, stream=True), timeout=self.wait) as r:
                if r.is_error:
                    r.read()
                    raise self.refused(r)
                for line in r.iter_lines():
                    data = next(sse_data([line]), None)
                    if data is None:
                        if time.monotonic() - heard > self.stall:
                            raise httpx.ReadTimeout("only comments")
                        continue
                    heard = time.monotonic()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        raise ProviderError("the model's stream sent a line that isn't JSON", retryable=True) from None
                    if "error" in chunk:
                        raise ProviderError(f"error mid-stream: {chunk['error']}", retryable=True)
                    usage, timings = chunk.get("usage") or usage, chunk.get("timings") or timings
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        if thought := delta.get("reasoning_content") or delta.get("reasoning"):      # the name depends on the server
                            yield ThinkingDelta(thought)
                        if delta.get("content"):
                            text += delta["content"]
                            yield TextDelta(delta["content"])
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": "", "extra": {}})
                            slot["id"] = tc.get("id") or slot["id"]
                            merge(slot["extra"], unknown(tc))      # a thought signature may come in any chunk
                            fn = tc.get("function") or {}
                            slot["name"] += fn.get("name") or ""
                            slot["arguments"] += fn.get("arguments") or ""
                        finish = choice.get("finish_reason") or finish
                    seen += 1
                    if seen % 50 == 0:             # it repeats itself: leaving the `with` stops the server writing
                        last = max(calls, default=None)
                        if last is not None and looping(calls[last]["arguments"]):
                            del calls[last]
                            finish = "loop"
                            break
                        if looping(text):
                            finish = "loop"
                            break
        except httpx.ConnectError:
            raise ProviderError(f"cannot connect to {self.base_url}", retryable=True) from None
        except httpx.TimeoutException:
            raise ProviderError(f"the model's server sent nothing for {self.stall:.0f} seconds", retryable=True) from None
        except httpx.TransportError as e:            # the connection dropped, perhaps in the middle of the answer
            raise ProviderError(f"the connection to the model was lost ({type(e).__name__})", retryable=True) from None
        message = {"content": text, "tool_calls": [
            merge({"id": c["id"], "function": {"name": c["name"], "arguments": c["arguments"]}}, c["extra"])
            for _, c in sorted(calls.items())]}
        yield from_openai({"choices": [{"message": message, "finish_reason": finish}], "usage": usage,
                           "timings": timings, "model": self.model})


def unknown(c: dict) -> dict:
    """The fields of a tool call OpenAI's format doesn't have (Gemini's extra_content.google.thought_signature): kept to be sent back as they came."""
    extra = {k: v for k, v in c.items() if k not in ("id", "type", "function", "index")}
    if fn := {k: v for k, v in (c.get("function") or {}).items() if k not in ("name", "arguments")}:
        extra["function"] = fn
    return extra


def merge(dst: dict, src: dict) -> dict:
    """src into dst: dicts recursively, any other value the last one wins."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def sse_data(lines) -> Iterator[str]:
    """Server-sent events → the payload of each `data:` field (comments and other fields skipped)."""
    for line in lines:
        if line.startswith("data:"):
            yield line[5:].strip()


def http_error(r: httpx.Response) -> ProviderError:
    try:
        body = r.json()
        body = body[0] if isinstance(body, list) and body else body      # Gemini sends [{"error": ...}]
        detail = body.get("error", r.text)
        detail = detail.get("message", detail) if isinstance(detail, dict) else detail
    except (ValueError, AttributeError, KeyError):
        detail = r.text
    hint = {401: " (check the API key)", 403: " (the key isn't allowed to do this)",
            404: " (unknown model or wrong base URL?)", 429: " (rate limited)"}.get(r.status_code, "")
    if "thought_signature" in r.text:      # Gemini 3 wants the signatures of its own earlier tool calls: another provider's calls have none
        hint += " (tool calls from before a provider switch have no thought signature: /compact or /reset)"
    return ProviderError(f"HTTP {r.status_code}{hint}: {str(detail)[:300]}", status=r.status_code,
                         retryable=r.status_code in (408, 409, 429) or r.status_code >= 500,
                         overflow=is_overflow(r.status_code, r.text),       # the whole body: some servers put it in `code`, not `message` (upgrade U2)
                         retry_after=server_wait(r), quota=is_quota(r.status_code, r.text))


def server_wait(r: httpx.Response) -> float | None:
    """How long the server asked us to wait: the Retry-After header, or in the body (Gemini: "retryDelay": "34s", "Please retry in 34.1s")."""
    header = r.headers.get("retry-after", "")
    if header.replace(".", "", 1).isdigit():
        return float(header)
    found = re.search(r'"retryDelay"\s*:\s*"([\d.]+)s"|retry in ([\d.]+)\s*s', r.text, re.I)
    return float(found[1] or found[2]) + 1 if found else None        # a second more: the quota resets just after


def to_openai(m: Message) -> dict:
    """Harness Message → OpenAI JSON."""
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    out: dict = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["content"] = m.content or None    # some servers reject "" alongside tool calls
        out["tool_calls"] = [merge({"id": c.id, "type": "function",
                                    "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}, c.extra)
                             for c in m.tool_calls]
    return out


def from_openai(data: dict) -> Reply:
    """OpenAI JSON → harness Reply."""
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls, looped = [], False
    for c in msg.get("tool_calls") or []:
        raw = c["function"].get("arguments") or "{}"
        if isinstance(raw, str) and looping(raw.rstrip('"}] ')):      # never run a call that repeats itself, nor keep it in the history (minus the closing brackets)
            looped = True
            continue
        try:
            args = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            args = {"_unparsed": raw}   # the tool then fails with a clear error the model can read
        calls.append(ToolCall(c.get("id") or uuid.uuid4().hex[:12], c["function"]["name"], args, unknown(c)))
    stop = FINISH.get(choice.get("finish_reason"), "tool_calls" if calls else "end")
    if calls and stop == "end":
        stop = "tool_calls"
    stop = "loop" if looped else loop_stop(stop, msg.get("content") or "", calls)
    u =data.get("usage") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    return Reply(Message("assistant", msg.get("content") or "", tool_calls=calls), stop,
                 Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), cache_read_tokens=cached or 0,
                       output_seconds=(data.get("timings") or {}).get("predicted_ms", 0) / 1000),      # llama-server says how long it wrote
                 model=data.get("model"))
