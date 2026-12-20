"""Scale S2: `harness setup`, with scripted answers. Nothing here may run setx or taskkill: restart_ollama is replaced."""
import json

from harness import config, setup
from harness.context import bench
from harness.context.bench import Probe
from harness.providers.factory import PROVIDERS


def scripted(*answers):
    queue = list(answers)
    return lambda prompt="": queue.pop(0)


def saved(tmp_path):
    return json.loads((tmp_path / "settings.json").read_text())


def test_the_restart_commands_are_built_not_run():
    run, launch, notes = setup.restart_steps("q8_0", "Windows", "C:/Users/me/AppData/Local")
    assert run == [["setx", "OLLAMA_FLASH_ATTENTION", "1"], ["setx", "OLLAMA_KV_CACHE_TYPE", "q8_0"],
                   ["taskkill", "/F", "/IM", "ollama app.exe"], ["taskkill", "/F", "/IM", "ollama.exe"]] and notes == []
    assert launch[0].replace("\\", "/") == "C:/Users/me/AppData/Local/Programs/Ollama/ollama app.exe"
    run, launch, notes = setup.restart_steps("q4_0", "Linux")
    assert run == [] and launch is None and any("systemctl restart ollama" in n for n in notes) and any("q4_0" in n for n in notes)
    assert any("launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0" in n for n in setup.restart_steps("q8_0", "Darwin")[2])


def test_the_wizard_saves_the_found_window_and_keeps_other_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({"think": True}), encoding="utf-8")
    monkeypatch.setattr(setup.hardware, "ollama", lambda base, path, body=None: {"models": [{"name": "a:1b"}, {"name": "qwen3:4b-instruct"}]})
    restarts, tuned = [], []
    monkeypatch.setattr(setup, "restart_ollama", lambda cache, ask=None, say=None: restarts.append(cache))

    def tune(model, base, speed, cache, say=None):
        tuned.append((model, speed, cache))
        if cache == "q8_0":
            return 8192, "auto: 8,192", [(8192, Probe(30.0, 1.0, 10, 5, True))]
        return 24_576, "auto: 24,576", [(24_576, Probe(26.0, 1.0, 10, 5, True))]
    monkeypatch.setattr(bench, "tune", tune)
    said = []
    assert setup.main(scripted("1", "2", "20", "y", ""), said.append) == 0      # ollama, the second model, 20 tokens a second, yes to the cache, the default window
    assert restarts == ["q8_0", "q4_0"] and [t[2] for t in tuned] == ["q8_0", "q4_0"]       # q8_0 couldn't beat 8K, so q4_0 was tried
    assert saved(tmp_path) == {"think": True, "provider": "ollama", "model": "qwen3:4b-instruct", "min_speed": 20.0, "context_window": 24_576}
    assert any("26.0 tokens a second" in line and "24,576" in line and "/window N" in line and "harness setup" in line for line in said)


def test_declining_the_cache_leaves_ollama_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    monkeypatch.delenv("OLLAMA_FLASH_ATTENTION", raising=False)
    monkeypatch.setattr(setup.hardware, "ollama", lambda base, path, body=None: {"models": [{"name": "m"}]})

    def never(*a, **k):
        raise AssertionError("restarted Ollama")
    monkeypatch.setattr(setup, "restart_ollama", never)
    monkeypatch.setattr(bench, "tune", lambda *a: (16_384, "auto: 16,384", []))
    assert setup.main(scripted("", "", "", "n", ""), lambda *_: None) == 0
    assert saved(tmp_path)["min_speed"] == 25.0 and saved(tmp_path)["context_window"] == 16_384


def test_without_models_it_says_to_pull_one(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    monkeypatch.setattr(setup.hardware, "ollama", lambda *a, **k: {})
    said = []
    assert setup.main(scripted(""), said.append) == 1
    assert any("ollama pull" in line for line in said) and not (tmp_path / "settings.json").exists()


def test_a_cloud_model_the_table_doesnt_know_asks_for_its_window(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    assert setup.main(scripted(str(PROVIDERS.index("openrouter") + 1), "acme/mystery-9", "100000", "8000"), lambda *_: None) == 0
    assert saved(tmp_path) == {"provider": "openrouter", "model": "acme/mystery-9", "context_window": 100_000, "max_output_tokens": 8000}
    assert setup.main(scripted(str(PROVIDERS.index("anthropic") + 1), "claude-sonnet-5-5"), lambda *_: None) == 0   # known: no window question
    assert saved(tmp_path)["model"] == "claude-sonnet-5-5"


def probes(*speeds):
    return [(8192 << n, Probe(s, 1.0, 100, p, True)) for n, (s, p) in enumerate(speeds)]


TABLE = probes((21.3, 71), (14.7, 62), (11.9, 50))


def test_the_table_marks_the_default_and_says_when_none_reached_the_speed():
    said = []
    assert setup.pick_window(scripted(""), said.append, TABLE, 20, 8192) == 8192
    assert any("speed when 40% full" in line for line in said)
    assert "  1    8,192    21.3 tok/s    71% on the GPU   <- default" in said
    assert "  2   16,384    14.7 tok/s    62% on the GPU" in said and not any("none reached" in line for line in said)
    said.clear()
    window, _ = bench.choose(probes((15.0, 50), (12.5, 40)), 20)
    assert setup.pick_window(scripted(""), said.append, probes((15.0, 50), (12.5, 40)), 20, window) == 16_384
    assert any("none reached 20 tokens a second; 16,384 is the largest close at 12.5" in line for line in said)


def test_you_pick_by_size_or_row_number_and_a_bad_answer_asks_again():
    said = []
    assert setup.pick_window(scripted("32768"), said.append, TABLE, 20, 8192) == 32_768
    assert setup.pick_window(scripted("16,384"), said.append, TABLE, 20, 8192) == 16_384
    assert setup.pick_window(scripted("3"), said.append, TABLE, 20, 8192) == 32_768             # row 3
    assert setup.pick_window(scripted("9", "abc", "2"), said.append, TABLE, 20, 8192) == 16_384
    assert said.count("  a row number, or a window size of at least 4,096") == 2


def test_a_size_that_wasnt_measured_is_taken_with_a_warning():
    said = []
    assert setup.pick_window(scripted("65536"), said.append, TABLE, 20, 8192) == 65_536
    assert setup.pick_window(scripted("16000"), said.append, TABLE[:1], 20, 8192) == 16_000      # only 8,192 measured
    assert said[-1] == "  16,000 wasn't measured: it may be slower than the table shows, or not fit in memory. Change it later with `/window N`."


def test_the_wizard_saves_your_pick_and_the_cache_remembers_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    monkeypatch.setattr(setup.hardware, "ollama", lambda base, path, body=None: {"models": [{"name": "m"}]})
    monkeypatch.setattr(bench, "tune", lambda *a: (8192, "auto: 8,192", TABLE))
    kept = []
    monkeypatch.setattr(bench, "remember", lambda *a: kept.append(a[-2]))
    said = []
    assert setup.main(scripted("", "", "20", "n", "2"), said.append) == 0
    assert saved(tmp_path)["context_window"] == 16_384 and kept == [16_384]
    assert any("about 14.7 tokens a second once the chat is 40% full" in line for line in said)
