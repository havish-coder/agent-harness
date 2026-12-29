"""Lesson 17: build a provider from a name and settings, so interfaces don't import adapters.

API keys come from environment variables, never from command-line flags (which end up in
shell history and process listings) or committed files. Lesson 20 adds config files.
"""
import ipaddress
import os
from urllib.parse import urlsplit

import httpx

from opengo.providers.base import Provider, ProviderError

# Known OpenAI-compatible services: name → (base URL, environment variable holding the key)
OPENAI_COMPATIBLE = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "lmstudio": ("http://localhost:1234/v1", None),
    "ollama-openai": ("http://localhost:11434/v1", None),   # Ollama's compatibility endpoint
}
STALL = {"nvidia": 90}             # seconds without a word before a stream is given up and tried again (the others: 300). Only where thinking is streamed: a server
                                   # that hides it is silent while the model thinks
PROVIDERS = ["ollama", "anthropic", *OPENAI_COMPATIBLE]
ANTHROPIC_URL = "https://api.anthropic.com"
DEFAULT_MODELS = {"ollama": "qwen3:4b-instruct", "anthropic": "claude-sonnet-5-5"}      # the others have none: --model, or /provider NAME MODEL
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def key_var(provider: str) -> str | None:
    """The environment variable that holds this provider's API key (None: it needs none)."""
    return "ANTHROPIC_API_KEY" if provider == "anthropic" else OPENAI_COMPATIBLE.get(provider, (None, None))[1]


SEARCH_KEYS = {"exa": "EXA_API_KEY", "parallel": "PARALLEL_API_KEY"}      # the web search services: they work without a key, one raises their limit
KEY_NAMES = {v for p in PROVIDERS if (v := key_var(p))} | set(SEARCH_KEYS.values())      # the only names ~/.harness/.env may be given a key for (stage I)


class KeyHostError(ProviderError):
    """The key would go to a server that isn't the provider's own: it is sent only after the user confirmed that host."""

    def __init__(self, var: str, host: str):
        super().__init__(f"your {var} is not sent to {host}: it isn't this provider's own server (confirm that host to send it)")
        self.host = host


def is_remote(provider: str, base_url: str | None) -> bool:
    """Whether the model runs on someone else's servers, by the address and not the provider's name: LM Studio and an OpenAI-compatible server
    on this computer or your network have one GPU, which gains nothing from several requests at once."""
    url = base_url or (ANTHROPIC_URL if provider == "anthropic" else OPENAI_COMPATIBLE.get(provider, ("",))[0])
    host = urlsplit(url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:                       # a name: `gpu-box` and `gpu.local` are yours
        return "." in host and not host.endswith((".local", ".lan", ".internal", ".home", ".localhost"))


def key_host(provider: str, base_url: str | None) -> str | None:
    """The host a key would go to when it is not the provider's own or this computer's; None when it is fine to send."""
    if not base_url:
        return None
    host = urlsplit(base_url).hostname          # (parsed, not matched as text: `http://localhost@evil.example` is evil.example)
    own = urlsplit(ANTHROPIC_URL if provider == "anthropic" else OPENAI_COMPATIBLE.get(provider, ("",))[0]).hostname
    return None if host and host in {own, *LOOPBACK} else host or "(no host)"


def api_key(provider: str, base_url: str | None, confirmed=()) -> str | None:
    """The provider's key from the environment, only if its host is the right one (or confirmed). KeyHostError otherwise."""
    var = key_var(provider)
    key = os.environ.get(var) if var else None
    host = key_host(provider, base_url) if key else None
    if host and host not in confirmed:
        raise KeyHostError(var, host)
    return key


def make_provider(name: str = "ollama", model: str | None = None, base_url: str | None = None, *, confirmed=(),
                  temperature: float | None = None, think: bool | None = None,
                  context_window: int | None = None, max_output_tokens: int | None = None,
                  keep_alive: str | None = None, options: dict | None = None) -> Provider:
    """Create a provider. Options a backend doesn't support are ignored."""
    if name == "ollama":
        from opengo.providers.ollama import OllamaProvider
        kwargs = {"url": base_url} if base_url else {}
        if context_window:
            kwargs["num_ctx"] = context_window
        return OllamaProvider(model=model or DEFAULT_MODELS["ollama"], temperature=temperature, think=think,
                              num_predict=max_output_tokens, keep_alive=keep_alive, options=options, **kwargs)
    if name == "anthropic":
        from opengo.providers.anthropic import AnthropicProvider
        kwargs = {"base_url": base_url} if base_url else {}
        if max_output_tokens:
            kwargs["max_tokens"] = max_output_tokens
        return AnthropicProvider(model=model or DEFAULT_MODELS["anthropic"], api_key=api_key(name, base_url, confirmed),
                                 temperature=temperature, **kwargs)
    if name in OPENAI_COMPATIBLE:
        from opengo.providers.openai_compat import OpenAICompatProvider
        default_url, key_var = OPENAI_COMPATIBLE[name]
        key = api_key(name, base_url, confirmed)
        if key_var and not key:
            raise ProviderError(f"provider '{name}' needs an API key: /key {name}, or set the {key_var} environment variable")
        if not model:
            raise ProviderError(f"provider '{name}' needs a model name (--model, or /provider {name} MODEL)")
        from opengo.context.windows import full_name
        return OpenAICompatProvider(full_name(name, model, base_url), base_url=base_url or default_url, api_key=key, temperature=temperature,
                                    max_tokens=max_output_tokens, stall=STALL.get(name), service="" if base_url else name)
    raise ProviderError(f"unknown provider '{name}'. Known: {', '.join(PROVIDERS)}")


def list_models(provider: str, base_url: str | None = None, confirmed=(), transport=None) -> list[str]:
    """The model names a provider's server offers, for /models and the settings drawer. The key goes only where `api_key` allows. Failures
    say why in a few words (never the server's reply, which could echo what was sent). ProviderError."""
    if provider not in PROVIDERS:
        raise ProviderError(f"unknown provider '{provider}'")
    headers, key = {}, api_key(provider, base_url, confirmed)
    if key_var(provider) and not key:
        raise ProviderError(f"couldn't list models: {provider} needs an API key first (/key {provider})")
    if provider == "ollama":
        url, path = base_url or "http://localhost:11434", "/api/tags"
    elif provider == "anthropic":
        url, path, headers = base_url or ANTHROPIC_URL, "/v1/models", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        url, path = base_url or OPENAI_COMPATIBLE[provider][0], "/models"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=10, transport=transport) as http:    # redirects aren't followed: the key stays put
            r = http.get(path)
        if r.is_error:
            raise ProviderError(f"couldn't list models: HTTP {r.status_code}")
        data = r.json()
        names = [m["name"] if provider == "ollama" else m["id"] for m in data["models" if provider == "ollama" else "data"]]
    except httpx.HTTPError as e:
        raise ProviderError(f"couldn't list models: {type(e).__name__}") from None
    except (ValueError, KeyError, TypeError):
        raise ProviderError("couldn't list models: the server's answer isn't a model list") from None
    return sorted(set(names))[:500]
