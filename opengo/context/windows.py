"""Lessons 36 and 59: how big is the model's context window?

Ollama's window is whatever `num_ctx` we ask for (the `context_window` setting). Cloud models have
fixed windows, which this table lists by model-name prefix. It is a starting point, not an authority:
a model not listed gets a cautious default, and the `context_window` setting overrides everything.
"""
import os
from difflib import get_close_matches
from functools import cache
from urllib.parse import urlsplit

import httpx

from opengo.context import bench
from opengo.context.hardware import FLOOR, auto_window, model_facts, usable_memory

UNKNOWN_CLOUD_WINDOW = 128_000       # a cloud model nobody could tell us the size of. Too big a guess is caught: the provider refuses the prompt, and the
                                     # agent makes room and asks again (Agent.make_room)

WINDOWS = [                           # (model name prefix without the maker, tokens), most specific first
    ("claude-opus-4-6", 1_000_000), ("claude-opus-4-7", 1_000_000), ("claude-opus-4-8", 1_000_000), ("claude-sonnet-4-6", 1_000_000),
    ("claude-opus-5", 1_000_000), ("claude-sonnet-5", 1_000_000), ("claude-haiku-5", 1_000_000), ("claude-fable-", 1_000_000), ("claude-mythos-", 1_000_000),
    ("claude-", 200_000),
    ("gpt-4.1", 1_000_000), ("gpt-4o", 128_000), ("gpt-4-turbo", 128_000), ("gpt-5.4-mini", 400_000), ("gpt-5.4-nano", 400_000), ("gpt-5.4", 1_000_000),
    ("gpt-5.5", 1_000_000), ("gpt-5.6-cyber", 400_000), ("gpt-5.6", 1_000_000), ("gpt-5", 400_000), ("gpt-6", 1_000_000),
    ("o1", 200_000), ("o3", 200_000), ("o4", 200_000), ("gemini-1.5-pro", 2_000_000), ("gemini-", 1_000_000),
    ("llama-3.1", 128_000), ("llama-3.3", 128_000), ("llama-4", 128_000), ("llama3", 8_192), ("llama-3", 8_192), ("mixtral", 32_000),
    ("nemotron-3.5-super", 1_000_000), ("nemotron-3", 256_000), ("kimi-k3", 1_000_000), ("kimi-k2", 256_000), ("glm-5.2", 1_000_000), ("glm-5.3", 1_000_000),
    ("glm-5.4", 1_000_000), ("qwen4", 1_000_000), ("qwen3.", 256_000), ("qwen3-coder", 256_000), ("qwen", 32_000), ("deepseek-v4", 1_000_000), ("deepseek", 128_000),
]
# Services whose public model list says how big each model is: provider -> (address, field). Read without a key, and without saying which model is meant.
LISTS = {"openrouter": ("https://openrouter.ai/api/v1/models", "context_length"), "nvidia": ("https://integrate.api.nvidia.com/v1/models", "context_window")}


@cache
def listed_models(provider: str) -> dict[str, tuple[str, int | None]]:
    """{name in small letters: (name, tokens or None)} from the service's own list; {} when it has none or can't be reached (tried once per
    run). NVIDIA gives no size for many of its models: those are in here too, since the names are used as well."""
    if provider not in LISTS:
        return {}
    url, field = LISTS[provider]
    try:
        r = httpx.get(url, timeout=5)
        return {m["id"].lower(): (m["id"], size if isinstance(size := m.get(field), int) and size > 0 else None) for m in r.raise_for_status().json()["data"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def full_name(provider: str, model: str | None, base_url: str | None = None) -> str | None:
    """The model's name as the service wants it: `nemotron-x` becomes `nvidia/nemotron-x` when exactly one name on the service's list ends that
    way. Anything else stays as typed: a service also runs models it doesn't list."""
    if not model or "/" in model or base_url:
        return model
    found = [name for low, (name, _) in listed_models(provider).items() if low.endswith("/" + model.lower())]
    return found[0] if len(found) == 1 else model


def name_note(provider: str, model: str | None, base_url: str | None = None) -> str:
    """What to say about a model that isn't on the service's list, with the names most like it; "" when it is there or nobody can tell."""
    known = {} if base_url or not model else listed_models(provider)
    if not known or model.lower() in known or model.lower().split(":")[0] in known:      # (OpenRouter takes `:nitro` and the like after any name)
        return ""
    ends = {low.rsplit("/", 1)[-1]: name for low, (name, _) in known.items()}
    near = [ends[e] for e in get_close_matches(model.lower().rsplit("/", 1)[-1], ends, n=3, cutoff=0.6)]
    return f"'{model}' isn't on {provider}'s public list of models. " + (f"Did you mean {' or '.join(near)}?" if near else f"/models {provider} shows the names.")


def cloud_window(provider: str, model: str | None, base_url: str | None = None) -> int | None:
    """What the service says about the model, else the table; None when neither knows it."""
    name = (model or "").lower()
    found = listed_models(provider).get(name, ("", None))[1] if not base_url else None
    return found or next((size for prefix, size in WINDOWS if name.rsplit("/", 1)[-1].startswith(prefix)), None)


def scale(window: int) -> float:
    """How much bigger than the 8K baseline the tools' size limits may be: 1 at 8K, 4 at 32K and above (scale S1)."""
    return min(max(window / 8192, 1), 4)


def planning_budget(window: int, setting="auto") -> tuple[int, str]:
    """(budget, why): the size clearing and summarising are planned against. "auto": the whole window; a number: that, never above the window (for a free
    tier that counts tokens per minute, or to spend less). The window itself is still what is asked of the provider."""
    budget = window if setting == "auto" else min(window, setting)
    return budget, f"budget {budget:,} of a {window:,}-token window (context_budget)" if budget < window else ""


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def kv_cache_type() -> str:
    """The KV cache type this process's environment names: Ollama uses a quantized one only with flash attention on."""
    flash = os.environ.get("OLLAMA_FLASH_ATTENTION", "").strip().lower() in ("1", "true")
    return os.environ.get("OLLAMA_KV_CACHE_TYPE", "f16").strip().lower() if flash else "f16"


def resolve_window(provider: str, model: str | None, setting, base_url: str | None = None, min_speed: float = 25.0,
                   fresh: bool = False, direct: bool = False, held: int = 0) -> tuple[int, str]:
    """(window, why), Lesson 59. A number is the user's; "auto" (the default) uses, for a local Ollama model, the saved benchmark
    (opengo/context/bench.py, scale S2) or else an estimate from the GPU's memory (opengo/context/hardware.py), and the table for a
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
    size = cloud_window(provider, model, base_url)
    return (size, f"auto: {size:,} (the model's window)") if size else (UNKNOWN_CLOUD_WINDOW, f"auto: {UNKNOWN_CLOUD_WINDOW:,} (unknown model: set context_window)")


def window_for(provider: str, model: str | None, configured: int, configured_explicitly: bool) -> int:
    """The window to plan for. An explicit `context_window` setting always wins; Ollama uses the setting
    (its default is 8192); a cloud model uses the table."""
    if configured_explicitly or provider in ("ollama", "lmstudio", "ollama-openai"):
        return configured
    return cloud_window(provider, model) or UNKNOWN_CLOUD_WINDOW
