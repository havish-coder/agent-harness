"""The direct engine (ADR 0066): what goes where, and the life of the program. The numbers are an RTX 3050 laptop's (4 GB) with qwen3:4b-instruct."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from harness import config, lockfile
from harness.context.hardware import ModelFacts
from harness.messages import Message
from harness.providers import engine as e
from harness.providers.base import ProviderError
from harness.providers.engine import (
    MB,
    Engine,
    EngineError,
    EngineProvider,
    ModelFile,
    idle_seconds,
    place,
    sampling,
)
from harness.providers.ollama import OllamaProvider
from harness.providers.openai_compat import OpenAICompatProvider

FAKE = Path(__file__).parent / "fake_engine.py"
LAUNCH = Engine.launch                 # the real one: conftest blocks it
FREE = 3892 * MB
QWEN = ModelFile("qwen.gguf", 36, 2376 * MB, [int(1553 * MB / 36)] * 36, False, 2 * 36 * 8 * 128)
GRANITE = ModelFile("granite.gguf", 40, 4032 * MB, [int(3488 * MB / 40)] * 40, True, 2 * 16 * 128)


# --- what goes where -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("window,moved,measured", [(32_768, 4, 3823), (32_768, 8, 3649), (32_768, 12, 3477), (49_152, 28, 3525), (65_536, 36, 3847), (24_576, 0, 3601)])
def test_the_estimate_matches_what_the_gpu_really_held(window, moved, measured):
    need = QWEN.weights + window * QWEN.per_token * e.BYTES["q4_0"] + e.BUFFER + window * e.BUFFER_PER_TOKEN - sum(QWEN.movable[:moved])
    assert abs(need / MB - measured) < 60


def test_only_as_much_as_needed_leaves_the_gpu():
    assert place(QWEN, 24_576, "q4_0", FREE).moved == 0
    at_32k, at_48k, at_64k = (place(QWEN, w, "q4_0", FREE) for w in (32_768, 49_152, 65_536))
    assert 4 <= at_32k.moved <= 8 and at_32k.whole == 0                      # 4 ran at 22.7 tokens a second; none at all made the GPU swap
    assert at_32k.moved < at_48k.moved < at_64k.moved == 36 and at_64k.whole == 2
    assert place(QWEN, 32_768, "q4_0", FREE - 500 * MB).moved > at_32k.moved          # a browser on the GPU: more has to move
    assert place(QWEN, 32_768, "q4_0", FREE, extra=4).moved == at_32k.moved + 4
    assert at_64k.whole < place(QWEN, 65_536, "q4_0", FREE, extra=4).whole <= at_64k.whole + 2        # nothing smaller is left to move
    with pytest.raises(EngineError, match="doesn't fit"):
        place(QWEN, 262_144, "f16", FREE)


def test_a_mixture_of_experts_moves_its_experts():
    p = place(GRANITE, 131_072, "q8_0", FREE)
    assert 8 <= p.moved <= 18 and p.whole == 0 and "experts" in p.text(GRANITE)
    args = e.command(Path("llama-server"), GRANITE, p, 131_072, "q8_0", 1, 60)
    assert args[args.index("--n-cpu-moe") + 1] == str(p.moved) and "--n-cpu-ffn" not in args


def shown(tmp_path, tensors, parameters=""):
    file = tmp_path / "model.gguf"
    file.write_bytes(b"x")
    return {"modelfile": f"# x\nFROM {file}\n", "tensors": tensors, "parameters": parameters}


def blocks(n, *names):
    return [{"name": f"blk.{i}.{name}.weight", "type": "Q4_K", "shape": [64, 32]} for i in range(n) for name in names]


def test_the_parts_are_read_from_ollama(tmp_path, monkeypatch):
    tensors = [{"name": "token_embd.weight", "type": "F16", "shape": [64, 100]}, *blocks(2, "attn_q", "ffn_gate", "ffn_up", "ffn_down")]
    monkeypatch.setattr(e, "model_facts", lambda *a: ModelFacts("m", 1000, 2, 4, 8, 999))
    monkeypatch.setattr(e, "ollama", lambda base, path, body: shown(tmp_path, tensors, "temperature   0.7\ntop_k   20\nstop  \"x\""))
    m = e.read_model("m")
    part = 64 * 32 * 4.5 / 8
    assert m.movable == [3 * part, 3 * part] and m.weights == 8 * part + 12_800 and not m.experts            # its one embedding counts: it is the output too
    assert m.options["top_k"] == 20 and m.options["temperature"] == 0.7
    tensors.append({"name": "output.weight", "type": "F16", "shape": [64, 100]})
    assert e.read_model("m").weights == 8 * part + 12_800                                                  # the embedding stays in RAM, the output is on the GPU
    tensors[1]["type"] = "Q1_NEW"
    with pytest.raises(EngineError, match="Q1_NEW"):
        e.read_model("m")


def test_sampling_is_what_ollama_would_use():
    assert sampling("") == {"temperature": 0.8, "top_k": 40, "top_p": 0.9, "min_p": 0.0, "repeat_penalty": 1.0, "presence_penalty": 0.0}
    assert sampling("top_p  0.8\nrepeat_penalty 1.1\nnonsense")["top_p"] == 0.8


def test_keep_alive_in_seconds():
    assert [idle_seconds(x) for x in ("30m", "2h", "-1", "90", "5s", None, "soon")] == [1800, 7200, -1, 90, 60, 1800, 1800]


# --- the life of the program -----------------------------------------------------------------------------------------

@pytest.fixture
def world(tmp_path, monkeypatch):
    """A computer whose llama-server is tests/fake_engine.py."""
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    monkeypatch.setattr(Engine, "launch", LAUNCH)
    monkeypatch.setattr(e, "find_program", lambda: FAKE)
    monkeypatch.setattr(e, "child_env", lambda program, key: dict(os.environ) | {"LLAMA_API_KEY": key})
    real = e.command
    monkeypatch.setattr(e, "command", lambda *a: [sys.executable, *real(*a)])
    monkeypatch.setattr(e, "read_model", lambda *a: ModelFile("m.gguf", 36, 2376 * MB, QWEN.movable, False, QWEN.per_token, {"top_k": 20, "temperature": 0.7}))
    monkeypatch.setattr(e, "make_room", lambda *a: None)
    monkeypatch.setattr(e, "gpu_memory", lambda: (FREE, 4096 * MB))
    monkeypatch.setattr(e, "free_ram", lambda: 8192 * MB)
    made = Engine()
    yield made
    made.stop()


def ask(p, words="hi"):
    reply = p.chat([Message.user(words)], [])
    return json.loads(reply.message.content), reply


def provider(made, window=32_768, said=None, user="s", **k):
    return EngineProvider("m", window, OllamaProvider("m"), cache="q4_0", engine=made, user=user, say=(said if said is not None else []).append, **k)


def test_it_starts_answers_and_is_used_again(world):
    said = []
    p = provider(world, said=said)
    first, reply = ask(p)
    assert first["args"][first["args"].index("--ctx-size") + 1] == "32768" and "--n-cpu-ffn" in first["args"]
    assert first["args"][first["args"].index("--host") + 1] == "127.0.0.1" and world.running.key not in " ".join(first["args"])
    assert (first["top_k"], first["temperature"]) == (20, 0.7) and reply.usage.output_seconds == 2.0
    assert ask(p)[0]["pid"] == first["pid"] and len(said) == 1 and "feed-forward weights of" in said[0]
    assert ask(provider(world, user="other"))[0]["pid"] == first["pid"]                # the web page builds a new session before it closes the old one
    world.leave("s")
    assert world.alive()
    world.leave("other")
    assert not world.alive() and not (config.USER_DIR / "cache" / "engine.json").exists()


def test_another_window_starts_it_again_and_only_one_runs(world):
    first = ask(provider(world))[0]["pid"]
    assert ask(provider(world, window=65_536))[0]["pid"] != first
    assert gone(first)


def gone(pid):
    if os.name == "nt":
        return str(pid) not in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
    return not Path(f"/proc/{pid}").exists()


def test_the_key_is_needed(world):
    ask(provider(world))
    with pytest.raises(ProviderError, match="401"):
        OpenAICompatProvider("m", f"http://127.0.0.1:{world.running.port}/v1", "guess").chat([Message.user("hi")], [])


def test_a_crash_is_retried_three_times_then_ollama_takes_over(world):
    said = []
    p = provider(world, said=said)
    for _ in range(3):
        with pytest.raises(ProviderError) as err:
            ask(p, "crash")
        assert err.value.retryable
    assert p.provider() is p.backup and "stopped three times" in said[-1]


def test_a_gpu_filled_to_the_brim_moves_a_little_more(world, monkeypatch):
    free = iter([FREE, 10 * MB, 10 * MB, 200 * MB])
    monkeypatch.setattr(e, "gpu_memory", lambda: (next(free), 4096 * MB))
    said = []
    ask(provider(world, said=said))
    moved = [int(x.split("weights of ")[1].split(" ")[0]) for x in said]
    assert len(moved) == 3 and moved == [moved[0], moved[0] + 4, moved[0] + 8]


def test_whatever_is_missing_ollama_does_the_work(world, monkeypatch):
    for name, value in (("gpu_memory", lambda: None), ("free_ram", lambda: 900 * MB), ("find_program", lambda: (_ for _ in ()).throw(EngineError("not found")))):
        with monkeypatch.context() as m:
            m.setattr(e, name, value)
            said = []
            p = provider(world, said=said)
            assert p.provider() is p.backup and "Ollama does the work instead" in said[-1] and not world.alive()
            assert p.provider() is p.backup and len(said) <= 2                     # said once


def test_a_second_harness_uses_the_first_ones_engine(world, tmp_path, monkeypatch):
    first = ask(provider(world))[0]["pid"]
    monkeypatch.setattr(lockfile, "acquire", lambda *a, **k: False)            # as another process sees it
    guest = Engine()
    assert ask(provider(guest, window=16_384))[0]["pid"] == first and guest.proc is None
    said = []
    p = provider(guest, window=65_536, said=said)
    assert p.provider() is p.backup and "another harness window" in said[-1]
    guest.leave("s")
    assert world.alive()


def test_ollama_puts_its_copy_down_first_but_another_model_is_left_alone(monkeypatch):
    held, asked = [{"name": "m:latest"}], []

    def ollama(base, path, body=None):
        if path == "/api/ps":
            return {"models": list(held)}
        asked.append(body)
        held.clear()
        return {}
    monkeypatch.setattr(e, "ollama", ollama)
    monkeypatch.setattr(e.time, "sleep", lambda s: None)
    e.make_room("m", None)
    assert asked == [{"model": "m", "keep_alive": 0}]
    held.append({"name": "other:7b"})
    with pytest.raises(EngineError, match="other:7b"):
        e.make_room("m", None)


@pytest.mark.skipif(os.name != "nt" and sys.platform != "linux", reason="macOS has no such tie")
def test_it_dies_with_a_harness_that_is_killed(tmp_path):
    code = textwrap.dedent(f"""
        import os, sys, time
        sys.path[:0] = [{str(Path(__file__).parents[1])!r}]
        from pathlib import Path
        from harness import config
        from harness.providers import engine as e
        config.USER_DIR = Path({str(tmp_path)!r})
        e.child_env = lambda program, key: dict(os.environ) | {{"LLAMA_API_KEY": key}}
        real = e.command
        e.command = lambda *a: [sys.executable, *real(*a)]
        m = e.ModelFile("m", 1, 1, [1], False, 1)
        e.ENGINE.launch(Path({str(FAKE)!r}), m, e.Placement(0, 0, 0), 4096, "f16", 60, "m")
        print(e.ENGINE.running.port, flush=True)
        time.sleep(60)
    """)
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    port = int(parent.stdout.readline())
    assert httpx.get(f"http://127.0.0.1:{port}/health").status_code == 200
    parent.kill()
    parent.wait()
    deadline = time.monotonic() + 10
    while e.healthy(port) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not e.healthy(port)


# --- a session ---------------------------------------------------------------------------------------------------------

def test_the_setting_the_command_and_the_window(tmp_path, monkeypatch):
    from harness.commands import load_commands
    from harness.config import ConfigError, Settings, load_settings
    from harness.session import Session
    from harness.tui.plain import PlainUI
    from harness.workspace import Workspace
    with pytest.raises(ConfigError, match="'engine' must be one of"):
        load_settings(tmp_path, flags={"engine": "turbo"}, environ={})
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness" / "settings.json").write_text('{"engine": "direct"}')
    assert load_settings(tmp_path, environ={})[0].engine == "ollama"                    # a project can't start a program on your machine
    s = Session(Settings(save_chats=False, auto_memory="off", journal="off", engine="direct", context_window=32_768), Workspace(tmp_path), PlainUI(), None)
    commands = load_commands(tmp_path)

    def run(line):
        command, args = commands.parse(line)
        return command.run(s, args)
    assert isinstance(s.provider.inner, EngineProvider) and not isinstance(s.make_provider("other"), EngineProvider)      # a sub-agent's own model: Ollama
    assert "starts with your next message" in run("/engine") and run("/engine fast").startswith("usage")
    run("/window 65536")
    assert s.provider.inner.window == 65_536 and s.provider.inner.max_tokens == 8192
    assert "Ollama runs the model" in run("/engine ollama") and isinstance(s.provider.inner, OllamaProvider) and s.provider.inner.options["num_ctx"] == 65_536
    run("/engine direct")
    s.close()
    assert s not in e.ENGINE.users


# --- what the engine's answers need from the OpenAI adapter ------------------------------------------------------------

def test_a_dropped_connection_is_retried_by_every_provider():
    from harness.providers.anthropic import AnthropicProvider

    def drop(request):
        raise httpx.ReadError("gone")
    t = httpx.MockTransport(drop)
    for p in (OllamaProvider(transport=t), OpenAICompatProvider("m", transport=t), AnthropicProvider(api_key="k", transport=t)):
        for go in (lambda p=p: p.chat([Message.user("x")], []), lambda p=p: list(p.stream([Message.user("x")], []))):
            with pytest.raises(ProviderError, match="lost") as err:
                go()
            assert err.value.retryable


def test_a_prompt_too_long_for_the_engine_makes_room():
    t = httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {"message": "request (9000 tokens) exceeds the available context size (8192 tokens)"}}))
    with pytest.raises(ProviderError) as err:
        OpenAICompatProvider("m", transport=t).chat([Message.user("x")], [])
    assert err.value.overflow
