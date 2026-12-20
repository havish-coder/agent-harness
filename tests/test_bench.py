"""Scale S2: measuring the window. Ollama is faked (httpx.MockTransport); no GPU or model needed."""
import functools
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


def test_search_measures_a_ladder_at_40_percent_full_and_picks_the_largest_fast_one():
    seen = []
    window, why, probes = search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(32_768, seen))
    assert window == 32_768 and "auto: 32,768" in why and "40.0 tokens a second" in why
    assert seen == [(w, int(w * 0.4)) for w in (8192, 16_384, 32_768, 65_536)] and [w for w, _ in probes] == [w for w, _ in seen]


def test_search_says_each_candidate_as_it_goes():
    said = []
    search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(10**9), said.append)
    assert "  trying 16,384 with the chat 40% full ..." in said and any("16,384" in line and "40.0 tok/s" in line for line in said)


def test_search_respects_the_ram_guard():
    seen = []
    window, _, _ = search("m", FACTS, (3 * GIB, 4 * GIB), 6 * GIB, 25, "f16", fast_up_to(10**9, seen))
    assert window == 16_384 and max(w for w, _ in seen) == 16_384                       # nothing bigger than fits is even tried
    assert search("m", FACTS, (3 * GIB, 4 * GIB), None, 25, "f16", fast_up_to(10**9))[0] == 8192      # RAM unknown: only the GPU counts
    assert search("m", FACTS, (3 * GIB, 4 * GIB), 6 * GIB, 25, "q8_0", fast_up_to(10**9))[0] > 16_384    # a smaller cache fits more
    assert search("m", None, None, None, 25, "f16", fast_up_to(10**9)) == (8192, "auto: 8,192 (the model's size isn't known: Ollama didn't say)", [])


def test_search_says_which_sizes_the_ram_guard_skipped():
    said = []
    search("m", FACTS, (3 * GIB, 4 * GIB), 6 * GIB, 25, "f16", fast_up_to(10**9), said.append)
    assert "  32,768 and up skipped: they wouldn't fit in GPU memory plus free RAM (keeping 3 GB for the system)" in said
    said.clear()
    search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(10**9), said.append)
    assert not any("skipped" in line for line in said)                                  # everything up to the model's limit fits


def test_the_floor_is_always_measured_even_when_slow_or_over_budget(monkeypatch):
    seen = []
    assert search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(0, seen))[0] == 8192
    assert seen[0][0] == 8192
    monkeypatch.setattr(bench, "BUDGET", -1)
    seen.clear()
    assert search("m", FACTS, (3 * GIB, 4 * GIB), 12 * GIB, 25, "f16", fast_up_to(10**9, seen))[0] == 8192 and [w for w, _ in seen] == [8192]


def test_the_ladder_stops_at_a_failed_load_or_a_hopeless_speed():
    def fake(model, window, base_url=None, fill_tokens=512, timeout=0):
        return Probe(error="out of memory") if window == 32_768 else Probe(40.0, 1.0, 1, 1, True)
    window, _, probes = search("m", FACTS, (3 * GIB, 4 * GIB), 20 * GIB, 25, "f16", fake)
    assert window == 16_384 and [w for w, _ in probes] == [8192, 16_384, 32_768] and not probes[-1][1].ok       # 64K never tried

    def slow(model, window, base_url=None, fill_tokens=512, timeout=0):
        return Probe(3.0 if window == 16_384 else 30.0, 1.0, 1, 1, True)
    assert [w for w, _ in search("m", FACTS, (3 * GIB, 4 * GIB), 20 * GIB, 25, "f16", slow)[2]] == [8192, 16_384]   # under 5 tok/s: stop


def test_search_can_go_past_the_harness_ceiling():
    big = ModelFacts("big", 262_144, 4, 2, 64, 10**9)
    assert search("big", big, (4 * GIB, 4 * GIB), 40 * GIB, 25, "f16", fast_up_to(10**9))[0] == 262_144 > hardware.CEILING


def test_choose_takes_the_largest_fast_window_or_says_what_it_fell_back_to():
    def ok(*speeds):
        return [(8192 << n, Probe(s, 1.0, 1, 1, True)) for n, s in enumerate(speeds)]
    assert bench.choose(ok(21.3, 14.7, 22.0), 20) == (32_768, "")                    # speed isn't assumed to fall: the largest fast one
    assert bench.choose(ok(21.3, 14.7, 11.9), 20) == (8192, "")
    window, note = bench.choose(ok(15.0, 12.5, 11.0), 20)                              # 60% of 20 is 12: 16K is the largest close
    assert window == 16_384 and "none reached 20 tokens a second" in note and "largest close" in note and "12.5" in note
    window, note = bench.choose(ok(9.0, 8.0), 20)                                      # nothing close: the fastest
    assert window == 8192 and "none reached 20" in note and "8,192 is the fastest at 9.0" in note
    assert bench.choose([(8192, Probe(error="x"))], 20)[0] == 8192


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


def test_tune_never_asks_and_remembers_the_chosen_window_and_speed(tmp_path, monkeypatch):
    serve_ollama(monkeypatch, tmp_path)
    monkeypatch.setattr(bench, "search", functools.partial(bench.search, measure=fast_up_to(16_384)))
    monkeypatch.setattr("builtins.input", lambda *a: (_ for _ in ()).throw(AssertionError("asked")))
    window, _, probes = bench.tune("m", None, 25, "q4_0")
    assert window == 16_384 and len(probes) == 4
    assert bench.lookup("m", None, 25)["window"] == 16_384 and bench.lookup("m", None, 25)["tok_s"] == 40.0
