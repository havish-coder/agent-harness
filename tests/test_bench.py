"""Scale S2: measuring the window. Ollama is faked (httpx.MockTransport); no GPU or model needed."""
import json

import httpx

from harness import config
from harness.context import bench, hardware, windows
from harness.context.bench import Probe, measure, search
from harness.context.hardware import ModelFacts

GIB = 2**30
FACTS = ModelFacts("m", 65_536, 36, 8, 128, 2_500_000_000)        # 147,456 bytes a token at f16
GOOD = Probe(40.0, 1.0, 1, 1, True)


def fast_up_to(limit, seen=None):
    """A fake `measure`: fast at windows up to `limit`, slow above."""
    def fake(model, window, base_url=None, fill_tokens=512, timeout=0):
        if seen is not None:
            seen.append((window, fill_tokens))
        return Probe(40.0 if window <= limit else 10.0, 100.0, 1, 1, True)
    return fake


def test_measure_reads_ollamas_timings(monkeypatch):
    def handler(request):
        if request.url.path == "/api/generate":
            body = json.loads(request.content)
            assert body["options"] == {"num_ctx": 16_384, "num_predict": 64} and body["stream"] is False and body["keep_alive"]
            return httpx.Response(200, json={"eval_count": 64, "eval_duration": 2 * 10**9, "prompt_eval_count": 500, "prompt_eval_duration": 10**9})
        return httpx.Response(200, json={"models": [{"name": "m", "size": 5000, "size_vram": 3000}]})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(bench.httpx, "post", client.post)
    monkeypatch.setattr(bench.httpx, "get", client.get)
    assert measure("m", 16_384) == Probe(32.0, 500.0, 5000, 3000, True)
    monkeypatch.setattr(bench.httpx, "post", lambda *a, **k: httpx.Response(200, json={"error": "model failed to load"}))
    failed = measure("m", 16_384)
    assert not failed.ok and "failed to load" in failed.error

    def refuse(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(bench.httpx, "post", refuse)
    assert not measure("m", 8192).ok


def test_search_picks_the_largest_window_that_is_fast_enough():
    seen = []
    window, why, probes = search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(32_768, seen))
    assert window == 32_768 and "auto: 32,768" in why and probes
    assert len(seen) < 8 and seen[-1] == (32_768, int(32_768 * 0.4))      # a binary search, then the confirming run at 40% full
    assert all(fill == 512 for _, fill in seen[:-1])


def test_search_respects_the_ram_guard_and_the_floor():
    seen = []
    window, _, _ = search("m", FACTS, (3 * GIB, 4 * GIB), 6 * GIB, 25, "f16", fast_up_to(10**9, seen))
    room = 3 * GIB + 6 * GIB - bench.RAM_RESERVE
    fitting = max(w for w in range(8192, 65_537, 8192) if FACTS.weights + w * FACTS.per_token() + hardware.BUFFERS <= room)
    assert window == fitting < 65_536 and max(w for w, _ in seen) == fitting      # nothing bigger than fits is even tried
    assert search("m", FACTS, (3 * GIB, 4 * GIB), None, 25, "f16", fast_up_to(10**9))[0] < fitting      # RAM unknown: only the GPU counts
    assert search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(0))[0] == 8192         # too slow everywhere: never below 8K
    assert search("m", FACTS, (3 * GIB, 4 * GIB), 6 * GIB, 25, "q8_0", fast_up_to(10**9))[0] > fitting    # a smaller cache fits more
    assert search("m", None, None, None, 25, "f16", fast_up_to(10**9)) == (8192, "auto: 8,192 (the model's size isn't known: Ollama didn't say)", [])


def test_search_can_go_past_the_harness_ceiling():
    big = ModelFacts("big", 262_144, 4, 2, 64, 10**9)
    assert search("big", big, (4 * GIB, 4 * GIB), 40 * GIB, 25, "f16", fast_up_to(10**9))[0] == 262_144 > hardware.CEILING


def test_a_failed_load_counts_as_too_slow_and_the_confirming_run_steps_down():
    def fake(model, window, base_url=None, fill_tokens=512, timeout=0):
        if window > 32_768:
            return Probe(error="out of memory")
        if fill_tokens > 512 and window == 32_768:           # fast when nearly empty, too slow once 40% full
            return Probe(12.0, 1.0, 1, 1, True)
        return GOOD
    window, _, probes = search("m", FACTS, (3 * GIB, 4 * GIB), 20 * GIB, 25, "f16", fake)
    assert window == 24_576 and any(not p.ok for _, p in probes)


# --- the cache ---------------------------------------------------------------------------------------------------------

def serve_ollama(monkeypatch, tmp_path, version="0.40.16", digest="abc", gpu=4 * GIB):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    for module in (hardware, windows):
        monkeypatch.setattr(module, "usable_memory", lambda base: (3 * GIB, gpu))
        monkeypatch.setattr(module, "model_facts", lambda model, base=None: FACTS)
    monkeypatch.setattr(hardware, "gpu_memory", lambda: (3 * GIB, gpu))
    monkeypatch.setattr(hardware, "free_ram", lambda: 12 * GIB)
    monkeypatch.setattr(hardware, "ollama", lambda base, path, body=None: {
        "/api/version": {"version": version}, "/api/tags": {"models": [{"name": "m:latest", "digest": digest}]}}[path])


def test_a_saved_measurement_is_used_until_something_changes(tmp_path, monkeypatch):
    serve_ollama(monkeypatch, tmp_path)
    monkeypatch.setattr(bench, "search", lambda *a, **k: (32_768, "auto: 32,768, measured", [(32_768, Probe(31.5, 1.0, 1, 1, True))]))
    assert windows.resolve_window("ollama", "m", "auto", None, 25.0, fresh=True)[0] == 32_768         # measures, and remembers
    (record,) = json.loads((tmp_path / "cache" / "hardware.json").read_text()).values()
    assert record["window"] == 32_768 and record["tok_s"] == 31.5 and record["cache_type"] == "f16" and record["measured"]

    def no_probing(*a, **k):
        raise AssertionError("probed")
    monkeypatch.setattr(bench, "search", no_probing)
    window, why = windows.resolve_window("ollama", "m", "auto", None, 25)
    assert window == 32_768 and "measured on" in why and "31.5 tokens a second" in why                  # a hit: no probing
    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "0")
    assert windows.resolve_window("ollama", "m", "auto", None, 25)[0] == 32_768                         # the record's cache type, not our env
    monkeypatch.setattr(windows, "auto_window", lambda f, m, c: (8192, "auto: 8,192"))
    for change in ({"version": "0.41.0"}, {"digest": "def"}, {"gpu": 8 * GIB}):
        serve_ollama(monkeypatch, tmp_path, **change)
        assert windows.resolve_window("ollama", "m", "auto", None, 25)[0] == 8192                       # a changed key: not the record
    serve_ollama(monkeypatch, tmp_path)
    assert windows.resolve_window("ollama", "m", "auto", None, 30)[0] == 8192                           # a different min_speed
    assert windows.resolve_window("ollama", "m", 20_000, None, 25)[0] == 20_000                         # a number never looks it up


def test_nothing_is_saved_when_ollama_does_not_say_its_digest(tmp_path, monkeypatch):
    serve_ollama(monkeypatch, tmp_path, digest=None)
    monkeypatch.setattr(bench, "search", lambda *a, **k: (16_384, "auto: 16,384", [(16_384, GOOD)]))
    assert bench.tune("m", None, 25, "f16")[0] == 16_384
    assert not (tmp_path / "cache").exists() and bench.lookup("m", None, 25) is None
