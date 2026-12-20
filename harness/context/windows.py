"""Lessons 36 and 59: how big is the model's context window?

Ollama's window is whatever `num_ctx` we ask for (the `context_window` setting). Cloud models have
fixed windows, which this table lists by model-name prefix. It is a starting point, not an authority:
a model not listed gets a cautious default, and the `context_window` setting overrides everything.
"""
import os
from urllib.parse import urlsplit

from harness.context import bench
from harness.context.hardware import FLOOR, auto_window, model_facts, usable_memory
from harness.usage import LOCAL_PROVIDERS

CLOUD_BUDGET = 128_000               # what a cloud model's conversation is planned against: the cost of a call and a free tier's tokens a minute grow with
                                     # every token sent again, and caching does not help the free tier's limit
UNKNOWN_CLOUD_WINDOW = 32_000        # unknown model: assume little, so that we compact early rather than overflow

WINDOWS = [                           # (model name prefix, tokens), most specific first
    ("claude-", 200_000),
    ("gpt-4.1", 1_000_000), ("gpt-4o", 128_000), ("gpt-4-turbo", 128_000), ("gpt-5", 400_000), ("o1", 200_000), ("o3", 200_000),
    ("o4", 200_000), ("gemini-1.5-pro", 2_000_000), ("gemini-", 1_000_000),
    ("llama-3.1", 128_000), ("llama-3.3", 128_000), ("llama3", 8_192), ("llama-3", 8_192), ("mixtral", 32_000),
    ("qwen", 32_000), ("deepseek", 64_000),
]


def scale(window: int) -> float:
    """How much bigger than the 8K baseline the tools' size limits may be: 1 at 8K, 4 at 32K and above (scale S1)."""
    return min(max(window / 8192, 1), 4)


def planning_budget(provider: str, window: int, setting="auto") -> tuple[int, str]:
    """(budget, why): the size clearing and summarising are planned against. "auto": the whole window for a local provider, at most
    CLOUD_BUDGET for a cloud one; a number: that, never above the window. The window itself is still what is asked of the provider."""
    budget = min(window, setting if setting != "auto" else window if provider in LOCAL_PROVIDERS else CLOUD_BUDGET)
    return budget, f"budget {budget:,} of a {window:,}-token window (context_budget)" if budget < window else ""


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def kv_cache_type() -> str:
    """The KV cache type this process's environment names: Ollama uses a quantized one only with flash attention on."""
    flash = os.environ.get("OLLAMA_FLASH_ATTENTION", "").strip().lower() in ("1", "true")
    return os.environ.get("OLLAMA_KV_CACHE_TYPE", "f16").strip().lower() if flash else "f16"


def resolve_window(provider: str, model: str | None, setting, base_url: str | None = None, min_speed: float = 25.0,
                   fresh: bool = False, direct: bool = False, held: int = 0) -> tuple[int, str]:
    """(window, why), Lesson 59. A number is the user's; "auto" (the default) uses, for a local Ollama model, the saved benchmark
    (harness/context/bench.py, scale S2) or else an estimate from the GPU's memory (harness/context/hardware.py), and the table for a
    cloud model. `fresh` measures again instead of using the saved answer. `direct`: the direct engine runs the model (ADR 0066), so the
    benchmark, which measures Ollama, says nothing about it; `held` is the GPU memory that engine has now and would give back."""
    if setting != "auto":
        return setting, f"set to {setting:,}"
    if provider == "ollama":
        if urlsplit(base_url or "http://localhost").hostname not in LOCAL_HOSTS:
            return FLOOR, "auto: 8,192 (the Ollama server is on another computer: its GPU can't be measured from here)"
        model = model or "qwen3:4b-instruct"
        if direct:
            memory = usable_memory(base_url)
            window, why = auto_window(model_facts(model, base_url), memory and (min(memory[0] + held, memory[1]), memory[1]), kv_cache_type())
            return window, why + "; a bigger one keeps part of the model in RAM (/window 65536)"
        saved = bench.lookup(model, base_url, min_speed)
        if saved and not fresh:
            speed = f" at {saved['tok_s']:g} tokens a second" if saved.get("tok_s") else ""
            return saved["window"], f"auto: {saved['window']:,}, measured on {saved.get('measured', '?')}{speed} ({saved.get('cache_type', 'f16')} cache)"
        cache = (saved or {}).get("cache_type") or kv_cache_type()      # what the server runs with, not this process's environment
        if fresh:
            window, why, _ = bench.tune(model, base_url, min_speed, cache)
            return window, why
        window, why = auto_window(model_facts(model, base_url), usable_memory(base_url), cache)
        return window, why + "; an estimate: /window auto measures it"
    if provider in ("lmstudio", "ollama-openai"):
        return FLOOR, "auto: 8,192 (this server doesn't say how big its model is)"
    size = window_for(provider, model, FLOOR, False)
    return size, f"auto: {size:,} " + ("(unknown model: set context_window)" if size == UNKNOWN_CLOUD_WINDOW else "(the model's window)")


def window_for(provider: str, model: str | None, configured: int, configured_explicitly: bool) -> int:
    """The window to plan for. An explicit `context_window` setting always wins; Ollama uses the setting
    (its default is 8192); a cloud model uses the table."""
    if configured_explicitly or provider in ("ollama", "lmstudio", "ollama-openai"):
        return configured
    name = (model or "").lower()
    return next((size for prefix, size in WINDOWS if name.startswith(prefix)), UNKNOWN_CLOUD_WINDOW)
