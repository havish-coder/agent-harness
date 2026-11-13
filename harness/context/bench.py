"""Scale S2: measure how big a window this computer can run fast, instead of estimating from memory alone.

`hardware.auto_window` keeps the whole model on the GPU, which on a 4 GB card means 8,192 tokens. A bigger window still works when part of
the model spills into system RAM: it just writes more slowly. How much slower depends on the machine, so we ask it:

1. `measure` loads the model at a window size, generates 64 tokens and reads Ollama's own timings (tokens a second), then asks `/api/ps` how
   much of the model sits in GPU memory.
2. `search` tries windows in steps of 8,192 and binary-searches the largest one that still writes at least `min_speed` tokens a second. The
   memory arithmetic (weights + cache + buffers against GPU + free RAM, with 3 GB left for the system) only drops candidates that could never
   load. Speed falls as the window grows, which is what makes a binary search valid.
3. The winner is measured again with a prompt that fills 40% of the window, because decoding gets slower as the cache fills; it steps down
   while that is too slow. Never below 8,192, and a model that fails to load counts as too slow.

A measurement takes minutes, so the answer is cached in `~/.harness/cache/hardware.json`, keyed by what could change it: Ollama's version, the
model's digest, the GPU's size and `min_speed`. Change any of them and the next start measures again.
"""
import json
from dataclasses import dataclass
from datetime import date

import httpx

from harness import config
from harness.context import hardware
from harness.context.hardware import BUFFERS, FLOOR, STEP

RAM_RESERVE = 3 * 2**30             # left for Windows and the other programs; spilling into the last of the RAM makes everything swap
FILLER = "The quick brown fox jumps over the lazy dog. "      # about 9 tokens
CONFIRM_FILL = 0.4                  # the confirming run reads a prompt this share of the window
PROBE_TIMEOUT, CONFIRM_TIMEOUT = 180, 900      # seconds: a load plus a prompt on a model that is partly on the CPU is slow


@dataclass
class Probe:
    tok_s: float = 0.0
    prompt_tok_s: float = 0.0
    size: int = 0                   # bytes the loaded model holds, from /api/ps
    size_vram: int = 0              # ... of which in GPU memory
    ok: bool = False
    error: str = ""


def measure(model: str, num_ctx: int, base_url: str | None = None, fill_tokens: int = 512, timeout: float = PROBE_TIMEOUT,
            keep_alive: str = "5m") -> Probe:
    """Load `model` with a window of `num_ctx`, read a prompt of about `fill_tokens` tokens, write 64: the speeds Ollama reports."""
    base = (base_url or "http://localhost:11434").rstrip("/")
    prompt = FILLER * max(fill_tokens // 9, 1) + "\n\nNow tell a long story about the fox."
    body = {"model": model, "prompt": prompt, "stream": False, "keep_alive": keep_alive,
            "options": {"num_ctx": num_ctx, "num_predict": 64}}
    try:
        r = httpx.post(base + "/api/generate", json=body, timeout=timeout)
        data = r.json()
        if r.status_code != 200 or "error" in data:
            return Probe(error=str(data.get("error", f"HTTP {r.status_code}")))
        if not data.get("eval_duration") or not data.get("eval_count"):
            return Probe(error="Ollama reported no timings")
        held = next((m for m in httpx.get(base + "/api/ps", timeout=10).json().get("models", []) if m.get("name") == model), {})
        prompt_rate = data["prompt_eval_count"] / data["prompt_eval_duration"] * 1e9 if data.get("prompt_eval_duration") else 0.0
        return Probe(data["eval_count"] / data["eval_duration"] * 1e9, prompt_rate, held.get("size", 0), held.get("size_vram", 0), True)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        return Probe(error=str(e) or type(e).__name__)


def search(model, facts, memory, ram, min_speed, cache_type, measure=measure) -> tuple[int, str, list]:
    """(window, why, probes): the largest window in steps of 8,192 that writes at least `min_speed` tokens a second, with a prompt
    filling 40% of it. `probes` is [(window, Probe)] in the order measured. `ram` None (unknown) counts no RAM, only the GPU."""
    if facts is None:
        return FLOOR, "auto: 8,192 (the model's size isn't known: Ollama didn't say)", []
    floor = min(FLOOR, facts.max_window)
    # ponytail: on Apple silicon the GPU and RAM are one pool, so this counts it twice; the benchmark still decides
    room = (memory[0] if memory else 0) + (ram or 0) - RAM_RESERVE
    steps = range(STEP, facts.max_window + 1, STEP)          # may go past hardware.CEILING: the speed floor is the limit now
    fits = [w for w in steps if facts.weights + w * facts.per_token(cache_type) + BUFFERS <= room]
    candidates = [floor] + [w for w in fits if w > floor]
    probes = []

    def fast(window, fill, timeout):
        probe = measure(model, window, fill_tokens=fill, timeout=timeout)
        probes.append((window, probe))
        return probe.ok and probe.tok_s >= min_speed

    best, lo, hi = 0, 1, len(candidates) - 1                 # index 0, the floor, is the answer when nothing bigger is fast enough
    while lo <= hi:
        mid = (lo + hi) // 2
        if fast(candidates[mid], 512, PROBE_TIMEOUT):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    while best and not fast(candidates[best], int(candidates[best] * CONFIRM_FILL), CONFIRM_TIMEOUT):
        best -= 1
    window = candidates[best]
    if not best:
        return window, f"auto: {window:,} (nothing bigger kept {min_speed:g} tokens a second; {len(probes)} measurements)", probes
    return window, f"auto: {window:,}, measured: still {min_speed:g} tokens a second or more with the window 40% full ({cache_type} cache)", probes


# --- the cache -----------------------------------------------------------------------------------------------------------

def cache_path():
    return config.USER_DIR / "cache" / "hardware.json"      # read at call time: tests and HARNESS_HOME move it


def cache_key(model: str, base_url: str | None, gpu_total: int, min_speed: float) -> str | None:
    """What a measurement depends on; None when Ollama doesn't say its version or the model's digest (then nothing is cached).
    The KV cache type is not in it: it is a result we record, because the server's environment decides it, not ours."""
    version = hardware.ollama(base_url, "/api/version").get("version")
    names = {model, model if ":" in model else model + ":latest"}
    digest = next((m.get("digest") for m in hardware.ollama(base_url, "/api/tags").get("models", []) if m.get("name") in names), None)
    if not (version and digest and gpu_total):
        return None
    return json.dumps({"ollama": version, "model": digest, "gpu": gpu_total, "min_speed": float(min_speed)}, sort_keys=True)


def lookup(model: str, base_url: str | None, min_speed: float) -> dict | None:
    """The saved measurement for this model on this setup, or None. {"window", "tok_s", "cache_type", "measured"}."""
    gpu = hardware.gpu_memory()
    key = cache_key(model, base_url, gpu[1], min_speed) if gpu else None
    try:
        record = json.loads(cache_path().read_text(encoding="utf-8")).get(key) if key else None
    except (OSError, ValueError, AttributeError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get("window"), int) else None


def tune(model: str, base_url: str | None, min_speed: float, cache_type: str) -> tuple[int, str, list]:
    """Measure for real and remember the answer: `search` on this machine's facts, saved under the cache key when it measured anything."""
    facts, memory = hardware.model_facts(model, base_url), hardware.usable_memory(base_url)
    window, why, probes = search(model, facts, memory, hardware.free_ram(), min_speed, cache_type)
    key = cache_key(model, base_url, memory[1], min_speed) if memory and probes else None
    if key:
        speed = next((p.tok_s for w, p in reversed(probes) if w == window and p.ok), None)
        config.write_setting(cache_path(), key, {"window": window, "tok_s": round(speed, 1) if speed else None,
                                                 "cache_type": cache_type, "measured": date.today().isoformat()})
    return window, why, probes
