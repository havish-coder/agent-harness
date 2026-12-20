"""Scale S2: measure how big a window this computer can run fast, instead of estimating from memory alone.

`hardware.auto_window` keeps the whole model on the GPU, which on a 4 GB card means 8,192 tokens. A bigger window still works when part of
the model spills into system RAM: it just writes more slowly. How much slower depends on the machine, so we ask it:

1. `measure` loads the model at a window size, generates 64 tokens and reads Ollama's own timings (tokens a second), then asks `/api/ps` how
   much of the model sits in GPU memory.
2. `search` measures a ladder: 8,192, 16,384, 32,768 ... (doubling, up to the model's limit), each with a prompt that fills 40% of the
   window, because decoding gets slower as the cache fills and that is the speed you live with. The memory arithmetic (weights + cache +
   buffers against GPU + free RAM, with 3 GB left for the system) only drops rungs that could never load. It stops at the first rung that
   fails to load, writes under 5 tokens a second, or runs past the time budget; 8,192 is always measured.
3. `choose` takes the largest window at or above `min_speed`; the setup wizard shows the whole table and lets you pick instead.

A measurement takes minutes, so the answer is cached in `~/.harness/cache/hardware.json`, keyed by what could change it: Ollama's version, the
model's digest, the GPU's size and `min_speed`. Change any of them and the next start measures again.
"""
import json
import sys
import time
from dataclasses import dataclass
from datetime import date

import httpx

from harness import config
from harness.context import hardware
from harness.context.hardware import BUFFERS, FLOOR

RAM_RESERVE = 3 * 2**30             # left for Windows and the other programs; spilling into the last of the RAM makes everything swap
FILLER = "The quick brown fox jumps over the lazy dog. "      # about 9 tokens
CONFIRM_FILL = 0.4                  # every measurement reads a prompt this share of the window
HARD_MIN = 5.0                      # tokens a second: a rung slower than this ends the ladder, nothing bigger is worth trying
SLOW = 0.6                          # with nothing at min_speed, a window at 60% of it still counts as the closest
PROBE_TIMEOUT, CONFIRM_TIMEOUT = 180, 600      # seconds: a load plus a prompt on a model that is partly on the CPU is slow
BUDGET = 1800                       # seconds: no new rung starts after this, so a slow machine isn't measured for an hour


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


def row(window: int, probe: Probe) -> str:
    if not probe.ok:
        return f"{window:>7,}   failed ({probe.error})"
    return f"{window:>7,}   {probe.tok_s:5.1f} tok/s   {probe.size_vram / max(probe.size, 1):4.0%} on the GPU"


def choose(probes: list, min_speed: float) -> tuple[int, str]:
    """(window, note) from the realistic probes: the largest at or above `min_speed`. When none is, the largest still at 60% of it, or
    else the fastest, and the note says so plainly; the note is empty when the speed was met."""
    good = [(w, p.tok_s) for w, p in probes if p.ok]
    if not good:
        return FLOOR, f"nothing could be measured, so {FLOOR:,}"
    if fast := [w for w, s in good if s >= min_speed]:
        return max(fast), ""
    near = [w for w, s in good if s >= SLOW * min_speed]
    window = max(near) if near else max(good, key=lambda g: g[1])[0]
    speed = dict(good)[window]
    return window, f"none reached {min_speed:g} tokens a second; {window:,} is the {'largest close' if near else 'fastest'} at {speed:.1f}"


def search(model, facts, memory, ram, min_speed, cache_type, measure=measure, say=None) -> tuple[int, str, list]:
    """(window, why, probes): measures 8,192, 16,384, 32,768 ... (doubling, up to the model's limit) with a prompt filling 40% of each,
    since that is the speed you get once the chat fills up, and stops at the first that fails, is under 5 tokens a second or runs
    past the time budget. 8,192 is always measured. `probes` is [(window, Probe)] in order; `choose` picks from them. `ram` None
    (unknown) counts no RAM, only the GPU. `say` gets a line before and after each measurement."""
    if facts is None:
        return FLOOR, "auto: 8,192 (the model's size isn't known: Ollama didn't say)", []
    floor = min(FLOOR, facts.max_window)
    # ponytail: on Apple silicon the GPU and RAM are one pool, so this counts it twice; the benchmark still decides
    room = (memory[0] if memory else 0) + (ram or 0) - RAM_RESERVE
    sizes = [w for w in (FLOOR << n for n in range(1, 10)) if w <= facts.max_window]      # may go past hardware.CEILING
    ladder = [w for w in sizes if facts.weights + w * facts.per_token(cache_type) + BUFFERS <= room]
    if say and len(ladder) < len(sizes):
        say(f"  {sizes[len(ladder)]:,} and up skipped: they wouldn't fit in GPU memory plus free RAM "
            f"(keeping {RAM_RESERVE // 2**30} GB for the system)")
    probes, start = [], time.monotonic()
    for window in [floor] + ladder:
        if probes and time.monotonic() - start > BUDGET:
            break
        say and say(f"  trying {window:,} with the chat 40% full ...")
        probe = measure(model, window, fill_tokens=int(window * CONFIRM_FILL), timeout=CONFIRM_TIMEOUT)
        probes.append((window, probe))
        say and say("  " + row(window, probe))
        if not probe.ok or probe.tok_s < HARD_MIN:
            break
    window, note = choose(probes, min_speed)
    speed = next((p.tok_s for w, p in probes if w == window and p.ok), 0)
    if note:
        return window, f"auto: {window:,} ({note}; {cache_type} cache)", probes
    return window, f"auto: {window:,}, measured: {speed:.1f} tokens a second with the window 40% full ({cache_type} cache)", probes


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


def remember(model: str, base_url: str | None, min_speed: float, cache_type: str, window: int, probes: list) -> None:
    """Save `window` (and its measured speed) under the cache key, when something was measured."""
    memory = hardware.usable_memory(base_url)
    key = cache_key(model, base_url, memory[1], min_speed) if memory and probes else None
    if key:
        speed = next((p.tok_s for w, p in reversed(probes) if w == window and p.ok), None)
        try:
            config.write_setting(cache_path(), key, {"window": window, "tok_s": round(speed, 1) if speed else None,
                                                     "cache_type": cache_type, "measured": date.today().isoformat()})
        except config.ConfigError as e:      # a benchmark cache is regenerable, so this isn't fatal; the damaged file is not replaced
            print(f"{e}: the measurement wasn't saved", file=sys.stderr)


def tune(model: str, base_url: str | None, min_speed: float, cache_type: str, say=None) -> tuple[int, str, list]:
    """Measure for real and remember the answer: `search` on this machine's facts, never asking anything (the wizard lets you pick)."""
    facts, memory = hardware.model_facts(model, base_url), hardware.usable_memory(base_url)
    window, why, probes = search(model, facts, memory, hardware.free_ram(), min_speed, cache_type, say=say)
    remember(model, base_url, min_speed, cache_type, window, probes)
    return window, why, probes
