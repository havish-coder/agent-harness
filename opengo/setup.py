"""Scale S2: `opengo setup`, a few questions that leave your settings file right for this computer.

It asks which provider and model, and for a local Ollama model also how fast it must write (`min_speed`, tokens a second). Then it offers to
turn on flash attention and a quantized KV cache in Ollama (the cache holds what the model has read; 8-bit takes half the memory, 4-bit a
quarter, so a bigger window fits), benchmarks the window sizes (opengo/context/bench.py) and saves the one it found. For a cloud model it
doesn't know, it asks for the window and the reply limit, since it can't look them up. Everything goes in ~/.harness/settings.json, other
keys kept.

Ollama reads OLLAMA_* only when it starts, so changing the cache type means restarting it. `restart_steps` builds those commands without
running them, so they can be read (and tested); `restart_ollama` runs them.
"""
import os
import platform
import subprocess
import time
from pathlib import Path

import httpx

from opengo import config, programs
from opengo.config import MIN_WINDOW, ConfigError, read_json, write_setting
from opengo.context import bench, hardware
from opengo.context.hardware import FLOOR
from opengo.context.windows import cloud_window, full_name, name_note
from opengo.providers.factory import PROVIDERS

PER_PROVIDER = {"plan_model": None, "fallback_model": None, "summary_model": "", "utility_model": "", "context_window": "auto"}      # mean nothing to another provider
CACHE_TYPES = ("q8_0", "q4_0")          # tried in this order: 8-bit loses the least


def restart_steps(cache_type: str, system: str | None = None, local_app_data: str | None = None) -> tuple[list[list[str]], list[str] | None, list[str]]:
    """(commands to run, program to launch, instructions to print) that put OLLAMA_FLASH_ATTENTION=1 and OLLAMA_KV_CACHE_TYPE in the
    environment Ollama starts with. Windows: `setx` for the future, then stop both Ollama programs (the tray app keeps the server on port
    11434 alive, so both must go) and launch the app again with the new environment. Elsewhere: instructions, since the service manager
    owns the environment."""
    system = system or platform.system()
    if system == "Windows":
        app = Path(local_app_data or os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
        return ([["setx", "OLLAMA_FLASH_ATTENTION", "1"], ["setx", "OLLAMA_KV_CACHE_TYPE", cache_type],
                 ["taskkill", "/F", "/IM", "ollama app.exe"], ["taskkill", "/F", "/IM", "ollama.exe"]], [str(app)], [])
    if system == "Darwin":
        return [], None, ["launchctl setenv OLLAMA_FLASH_ATTENTION 1", f"launchctl setenv OLLAMA_KV_CACHE_TYPE {cache_type}",
                          "then quit Ollama and open it again"]
    return [], None, ["sudo systemctl edit ollama    # and add, under [Service]:",
                      '  Environment="OLLAMA_FLASH_ATTENTION=1"', f'  Environment="OLLAMA_KV_CACHE_TYPE={cache_type}"',
                      "sudo systemctl restart ollama"]


def restart_ollama(cache_type: str, ask=input, say=print) -> None:
    """Make Ollama run with a `cache_type` KV cache, and wait until it answers. The commands are in `restart_steps`."""
    os.environ["OLLAMA_FLASH_ATTENTION"], os.environ["OLLAMA_KV_CACHE_TYPE"] = "1", cache_type     # what we launch inherits it
    run, launch, notes = restart_steps(cache_type)
    if notes:
        say("Ollama has to be restarted with these set; run:")
        [say("  " + line) for line in notes]
        ask("Press Enter when Ollama is running again ")
        return
    for command in run:
        found = programs.find(command[0])
        if found:
            subprocess.run([found, *command[1:]], capture_output=True)        # taskkill fails when the program isn't running: fine
    time.sleep(2)
    subprocess.Popen(launch, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0), close_fds=True)
    say("restarting Ollama ...")
    for _ in range(30):
        try:
            if httpx.get("http://localhost:11434/api/version", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    say("Ollama didn't answer within 30 seconds; start it yourself and run `opengo setup` again")


def pick(ask, say, label: str, options: list[str]) -> str:
    """One of `options`, by number or name; Enter takes the first."""
    say(f"{label}:")
    [say(f"  {n}. {name}") for n, name in enumerate(options, 1)]
    while True:
        answer = ask(f"{label} [1] ").strip()
        if not answer:
            return options[0]
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        if answer in options:
            return answer
        say("  choose a number from the list")


def number(ask, say, prompt: str, default, kind=int, minimum=1):
    while True:
        answer = ask(f"{prompt} [{default}] ").strip()
        try:
            value = kind(answer) if answer else default
            if value >= minimum:
                return value
        except ValueError:
            pass
        say(f"  a number of at least {minimum}")


def ollama_settings(ask, say) -> dict | None:
    models = [m["name"] for m in hardware.ollama(None, "/api/tags").get("models", [])]
    if not models:
        say("Ollama has no models (or isn't running). Run `ollama pull qwen3:4b-instruct`, then `opengo setup` again.")
        return None
    model = pick(ask, say, "model", models)
    min_speed = number(ask, say, "slowest writing speed you accept, tokens a second", 25.0, float, 0.1)
    from opengo.context.windows import kv_cache_type
    tried = [kv_cache_type()]
    say("Ollama can keep the model's memory of the conversation in 8-bit or 4-bit numbers: a bigger window fits, answers lose a little precision.")
    if ask("Turn on flash attention and a quantized KV cache (restarts Ollama)? [y/N] ").strip().lower().startswith("y"):
        tried = CACHE_TYPES            # 8-bit first; 4-bit only if 8-bit can't beat the 8,192 floor
    say("measuring: loads the model at 8,192, 16,384, 32,768 ... with the chat 40% full, a few minutes each once it spills past the GPU ...")
    for cache_type in tried:
        if cache_type in CACHE_TYPES:
            restart_ollama(cache_type, ask, say)
        window, why, probes = bench.tune(model, None, min_speed, cache_type, say)
        if window > FLOOR:
            break
    chosen = pick_window(ask, say, probes, min_speed, window)
    if chosen != window:
        bench.remember(model, None, min_speed, cache_type, chosen, probes)       # the cache holds what you chose, not what we would have
    speed = next((p.tok_s for w, p in probes if w == chosen and p.ok), None)
    say(f"{chosen:,} tokens" + (f": about {speed:.1f} tokens a second once the chat is 40% full. " if speed else ". ")
        + "Change it later with `/window N`, or run `opengo setup` again.")
    return {"provider": "ollama", "model": model, "min_speed": min_speed, "context_window": chosen}


def pick_window(ask, say, probes: list, min_speed: float, default: int) -> int:
    """Show what was measured and ask for a window: a row number or any size (one not in the table is taken with a warning);
    Enter takes `default`, the one `choose` marked."""
    rows = [w for w, p in probes if p.ok]
    if not rows:
        say("nothing could be measured" + "".join(f" ({p.error})" for _, p in probes))
        return default
    say("  #   window   speed when 40% full   on the GPU")
    for n, (w, p) in enumerate([(w, p) for w, p in probes if p.ok], 1):
        say(f"  {n}  " + bench.row(w, p) + ("   <- default" if w == default else ""))
    [say(f"  {w:,} failed: {p.error}") for w, p in probes if not p.ok]
    note = bench.choose(probes, min_speed)[1]
    note and say(note)
    while True:
        answer = ask(f"window [{default:,}] ").strip().replace(",", "")
        if not answer:
            return default
        if answer.isdigit() and int(answer) in rows:
            return int(answer)
        if answer.isdigit() and 1 <= int(answer) <= len(rows):
            return rows[int(answer) - 1]
        if answer.isdigit() and int(answer) >= MIN_WINDOW:
            say(f"  {int(answer):,} wasn't measured: it may be slower than the table shows, or not fit in memory. "
                "Change it later with `/window N`.")
            return int(answer)
        say(f"  a row number, or a window size of at least {MIN_WINDOW:,}")


def cloud_settings(provider: str, ask, say) -> dict:
    while True:
        typed = ask("model name: ").strip()
        model = full_name(provider, typed)
        if model != typed:
            say(f"  its full name is {model}: saving that")
        note = name_note(provider, model)
        if not note:
            break
        say("  " + note)
        if ask("save it anyway? [y/N] ").strip().lower() in ("y", "yes"):
            break
    out = {"provider": provider, "model": model}
    if not cloud_window(provider, model):
        say(f"nobody says how big {model}'s window is.")
        out["context_window"] = number(ask, say, "its context window, tokens", 32_000, int, MIN_WINDOW)
        out["max_output_tokens"] = number(ask, say, "most tokens it may write in one reply", 4096)
    return out


def main(ask=input, say=print) -> int:
    path = config.USER_DIR / "settings.json"
    provider = pick(ask, say, "provider", PROVIDERS)
    chosen = ollama_settings(ask, say) if provider == "ollama" else cloud_settings(provider, ask, say)
    if chosen is None:
        return 1
    try:
        old = read_json(path) or {}
        cleared = {} if old.get("provider", "ollama") == provider else {k: v for k, v in PER_PROVIDER.items() if k not in chosen and old.get(k, v) != v}
        for key, value in (cleared | chosen).items():
            write_setting(path, key, value)
    except ConfigError as e:                     # a damaged settings.json is not replaced: fix it or move it away, then run setup again
        say(f"error: {e}")
        return 1
    say(f"saved to {path}: " + ", ".join(f"{k}={v}" for k, v in chosen.items()))
    if cleared:
        say(f"cleared, they were for {old.get('provider', 'ollama')}: " + ", ".join(f"{k} ({old[k]})" for k in cleared))
    return 0
