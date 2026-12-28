"""The start-up screen, the full-screen `/hud`, and the one-line status.

`gather` reads the numbers (session, GPU, RAM); `layout` draws them. Anything unknown shows "—". Every probe has a short timeout, and
nothing here benchmarks.
"""
import os
import subprocess
import time
from datetime import datetime

import httpx
from rich.console import Group
from rich.live import Live
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from opengo import programs
from opengo.context.hardware import free_ram, gb
from opengo.tui.keys import KeyWatcher, console_keys
from opengo.tui.theme import AGENT, bar, board, spark, wordmark
from opengo.usage import format_cost

WIDE = 84                                   # columns: below this the facts go under the board
SHORTCUTS = ("/help", "/hud", "/window", "/context", "/cost", "/model")
DASH = "—"


def gpu_stats() -> tuple[int, int, int] | None:
    """(utilisation %, bytes used, bytes total) of the first NVIDIA GPU; None when there is none (Apple silicon too: it has no such counter)."""
    try:
        out = subprocess.run([programs.need("nvidia-smi"), "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=1).stdout
        util, used, total = (int(x) for x in out.splitlines()[0].split(","))
        return util, used * 2**20, total * 2**20
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def gpu_share(base_url: str | None, model: str) -> float | None:
    """The share of the loaded model that sits in GPU memory (Ollama's /api/ps), or None."""
    try:
        r = httpx.get((base_url or "http://localhost:11434").rstrip("/") + "/api/ps", timeout=0.5)
        models = r.json().get("models") or []
        found = next((m for m in models if m.get("name") in (model, f"{model}:latest")), None) or (models[0] if models else None)
        return found["size_vram"] / found["size"] if found and found.get("size") else None
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def gather(session, probe: bool = True) -> dict:
    """Everything the screens show, read now. `probe=False` skips the GPU, RAM and Ollama (the status line doesn't need them)."""
    info, ui, s = session.status(), session.ui, session.settings
    usage, cost = session.agent.usage, info["cost"]
    local = probe and s.provider == "ollama"
    return {"provider": info["provider"], "model": info["model"], "tokens": info["context_tokens"], "window": info["context_window"],
            "reason": info["window_reason"], "cost": DASH if cost is None else format_cost(cost),
            "kv": os.environ.get("OLLAMA_KV_CACHE_TYPE") or "server default", "gpu": gpu_stats() if probe else None, "ram": free_ram() if probe else None,
            "share": gpu_share(s.base_url, info["model"]) if local else None, "dir": os.path.basename(info["workspace"]) or info["workspace"],
            "chat": session.chat.id[:8] if session.chat is not None else "new", "tin": usage.input_tokens, "tout": usage.output_tokens,
            "turn": getattr(ui, "turn", None), "started": getattr(ui, "started", time.time()), "speeds": list(getattr(ui, "speeds", []))}


def facts(f: dict, now: datetime, live: bool) -> Table:
    """The lines beside the board: a dim name, then the value. Only what is true of this computer and this chat."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="hud.dim", no_wrap=True)
    grid.add_column(overflow="fold")

    def add(name: str, value, note: str = "") -> None:
        value = value if isinstance(value, Text) else Text(str(value), style="hud.value")
        grid.add_row(name, Text.assemble(value, (f"  {note}" if note else "", "hud.dim")))

    gpu, share, used = f["gpu"], f["share"], f["tokens"] / f["window"] if f["window"] else 0
    add("Model", Text(f["model"], style="hud.title"), f["provider"])
    add("Context", bar(used), f"{f['tokens']:,} of {f['window']:,} tokens" if f["window"] else DASH)
    if not live:
        add("Window", f["reason"] or DASH)
    add("GPU memory", bar(gpu[1] / gpu[2]) if gpu else DASH, f"{gb(gpu[1])} of {gb(gpu[2])}" if gpu else "")
    if live:
        add("GPU load", bar(gpu[0] / 100, hot=False) if gpu else DASH)
    if share is not None and (live or share < 1):
        add("On the GPU", bar(share, hot=False), "" if share == 1 else "the rest of the model runs on the processor, slower")
    if live:
        add("Free RAM", gb(f["ram"]) if f["ram"] else DASH)
        add("KV cache", f["kv"])
        add("Speed", spark(f["speeds"], 24), f"{f['speeds'][-1]:.0f} tokens a second" if f["speeds"] else "")
        add("Tokens", f"{f['tin']:,} in, {f['tout']:,} out", f["cost"])
        elapsed = int(time.time() - f["started"])
        add("Time", now.strftime("%H:%M"), f"{elapsed // 3600}h {elapsed // 60 % 60}m in this session" if elapsed >= 3600 else f"{elapsed // 60}m {elapsed % 60:02d}s in this session")
    add("Folder", f["dir"], "" if f["chat"] == "new" else f"chat {f['chat']}")
    return grid


def shortcuts(live: bool) -> Text:
    if live:
        return Text("Press any key to go back", style="hud.warn")
    out = Text()
    for i, name in enumerate(SHORTCUTS):
        out.append("   " if i else "").append(name, style="hud.value")
    return out


def layout(f: dict, width: int, now: datetime | None = None, live: bool = False):
    """The start-up screen and /hud as one renderable: the board on the left and the facts beside it, or under it when `width` is small."""
    now = now or datetime.now()
    picture = board(f["tokens"] / f["window"] if f["window"] else 0)
    words = Group(wordmark(), Text(), facts(f, now, live), Text(), shortcuts(live))
    if width < WIDE:
        return Padding(Group(picture, Text(), words), (1, 0, 0, 1))
    grid = Table.grid(padding=(0, 4))
    grid.add_column(no_wrap=True)
    grid.add_column()
    grid.add_row(picture, words)
    return Padding(grid, (1, 0, 0, 2))


def status_line(f: dict) -> Text:
    """● qwen3:4b   context ●●●····· 36%   ↑1,200 ↓340   15 tok/s ▂▃▅   12m   $0.00: the line under the prompt."""
    out = Text(f"{AGENT} {f['model']}", style="hud.title")
    out.append("   context ", style="hud.dim")
    out.append(bar(f["tokens"] / f["window"] if f["window"] else 0, 8))
    if f["turn"]:
        out.append(f"   ↑{f['turn'][0]:,} ↓{f['turn'][1]:,}", style="hud.value")
    if f["speeds"]:
        out.append(f"   {f['speeds'][-1]:.0f} tok/s ", style="hud.value")
        out.append(spark(f["speeds"], 8))
    out.append(f"   {int(time.time() - f['started']) // 60}m   {f['cost']}", style="hud.value")
    return out


def run(session, console=None, keys=None, refresh: float = 1.0, sleep=time.sleep) -> str | None:
    """/hud: a full-screen live view, redrawn every `refresh` seconds until any key is pressed."""
    console = console or getattr(session.ui, "console", None)
    keys = keys or console_keys()
    if console is None or not console.is_terminal:
        return "/hud needs the coloured terminal app (not --plain, the web page or a script)"
    if keys is None:
        return "/hud needs a keyboard to wait for: no console found"
    waiting, read = keys
    watcher = KeyWatcher(keys)
    watcher._enter_cbreak()                      # POSIX terminals deliver keys only after Enter otherwise
    try:
        with Live(console=console, screen=True, auto_refresh=False) as live:
            while True:
                live.update(layout(gather(session), console.width, live=True), refresh=True)
                end = time.monotonic() + refresh
                while time.monotonic() < end:
                    if waiting():
                        while waiting():                 # an arrow key is two reads on Windows: don't leave half of it for the prompt
                            read()
                        return None
                    sleep(0.05)
    except KeyboardInterrupt:                            # Ctrl+C leaves the view too
        return None
    finally:
        watcher._leave_cbreak()
