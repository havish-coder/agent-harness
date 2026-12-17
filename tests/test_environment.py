"""Upgrade U17: the machine facts in the prompt: probed with faked programs and a faked Ollama, cached for a day, never failing."""
import io
import json
import subprocess
import time

import pytest

from harness import environment
from harness.environment import gather, models, probe, version

REAL_GATHER = gather                  # tests/conftest.py replaces environment.gather with an empty answer; these tests want the real one
TAGS = json.dumps({"models": [{"name": "llama3:8b"}, {"name": "qwen3:4b-instruct"}]}).encode()


class Fake:
    """Programs on PATH (name -> what `--version` prints), and an Ollama server (its /api/tags body, or None when it is down)."""

    def __init__(self, monkeypatch, programs, tags=TAGS):
        self.runs, self.urls, self.programs, self.tags = [], [], programs, tags
        monkeypatch.setattr(environment, "gather", REAL_GATHER)
        monkeypatch.setattr(environment.programs, "find", lambda name: f"/bin/{name}" if name in programs else None)
        monkeypatch.setattr(environment.subprocess, "run", self.run)
        monkeypatch.setattr(environment, "urlopen", self.urlopen)

    def run(self, cmd, **kw):
        self.runs.append(cmd)
        assert kw["timeout"] == 3
        return subprocess.CompletedProcess(cmd, 0, self.programs[cmd[0].removeprefix("/bin/")], "")

    def urlopen(self, url, timeout):
        self.urls.append(url)
        assert timeout == 1
        if self.tags is None:
            raise OSError("connection refused")
        return io.BytesIO(self.tags)


@pytest.fixture
def cache(tmp_path):
    return tmp_path / "cache" / "environment.json"


PROGRAMS = {"node": "v20.11.1\n", "git": "git version 2.45.0.windows.1\n", "ollama": "ollama version is 0.5.7\n"}


def test_the_probe_names_the_tools_and_the_models_and_marks_the_running_one(monkeypatch, cache):
    fake = Fake(monkeypatch, PROGRAMS)
    out = probe("http://localhost:11434/", "qwen3:4b-instruct", cache=cache)
    assert "node 20.11.1" in out and "git 2.45.0" in out and "ollama 0.5.7" in out and "Python 3." in out
    assert "Ollama models: llama3:8b, qwen3:4b-instruct (you are running on it)" in out
    assert fake.urls == ["http://localhost:11434/api/tags"] and sorted(c[0] for c in fake.runs) == ["/bin/git", "/bin/node", "/bin/ollama"]


def test_a_missing_tool_is_left_out_and_a_silent_server_adds_nothing(monkeypatch, cache):
    Fake(monkeypatch, {"git": "git version 2.45.0\n"}, tags=None)
    out = probe(None, "m", cache=cache)
    assert "git 2.45.0" in out and "node" not in out and "ollama" not in out and "Ollama models" not in out


def test_a_program_that_times_out_and_a_server_that_is_down_give_nothing(monkeypatch):
    Fake(monkeypatch, {"node": ""}, tags=None)
    monkeypatch.setattr(environment.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("node", 3)))
    assert version("node") is None and version("git") is None and models("http://localhost:11434") == []


def test_the_second_probe_comes_from_the_cache(monkeypatch, cache):
    fake = Fake(monkeypatch, PROGRAMS)
    first = probe(None, "qwen3:4b-instruct", cache=cache)
    runs, urls = len(fake.runs), len(fake.urls)
    assert probe(None, "qwen3:4b-instruct", cache=cache) == first and (len(fake.runs), len(fake.urls)) == (runs, urls)
    assert "llama3:8b (you are running on it)" in probe(None, "llama3:8b", cache=cache)      # the mark follows this session's model, not the cache


def test_the_cache_is_dropped_when_path_or_url_change_or_a_day_passes(monkeypatch, cache):
    fake = Fake(monkeypatch, PROGRAMS)
    probe(None, "m", cache=cache)
    n = len(fake.runs)
    monkeypatch.setenv("PATH", "/somewhere/else")
    probe(None, "m", cache=cache)
    assert len(fake.runs) > n
    n = len(fake.runs)
    probe("http://other:11434", "m", cache=cache)
    assert len(fake.runs) > n
    saved = json.loads(cache.read_text(encoding="utf-8"))
    saved["time"] = time.time() - 25 * 3600
    cache.write_text(json.dumps(saved), encoding="utf-8")
    n = len(fake.runs)
    probe("http://other:11434", "m", cache=cache)
    assert len(fake.runs) > n


def test_a_broken_cache_file_or_folder_never_fails_the_probe(monkeypatch, cache, tmp_path):
    Fake(monkeypatch, PROGRAMS)
    cache.parent.mkdir(parents=True)
    cache.write_text("{not json", encoding="utf-8")
    assert "git 2.45.0" in probe(None, "m", cache=cache)
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    assert "git 2.45.0" in probe(None, "m", cache=blocked / "sub" / "environment.json")        # a folder can't be made: no cache, still an answer


def test_the_probe_runs_the_programs_in_parallel(monkeypatch, cache):
    Fake(monkeypatch, PROGRAMS)
    monkeypatch.setattr(environment.subprocess, "run",
                        lambda cmd, **k: (time.sleep(0.4), subprocess.CompletedProcess(cmd, 0, "1.0\n", ""))[1])
    start = time.monotonic()
    probe(None, "m", cache=cache)
    assert time.monotonic() - start < 1.0                       # three 0.4 s programs, one after another, would take 1.2 s
