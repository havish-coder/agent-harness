"""The HUD screens: the start-up dashboard, the full-screen `/hud`, and the one-line status.

`gather` reads the numbers (session, GPU, RAM); `layout` draws them. Anything unknown shows "—". Every probe has a short timeout, and
nothing here benchmarks.
"""
import os
import subprocess
import time
from datetime import datetime

import httpx
from rich.align import Align
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from harness import programs
from harness.context.hardware import free_ram, gb
from harness.tui.keys import KeyWatcher, console_keys
from harness.tui.theme import ARROW, CLOCK, MODEL, bar, big, ring, spaced, spark
from harness.usage import format_cost

TITLE = spaced("age of agents")
SUBTITLE = spaced("personal coding system", " ")
WIDE = 100                                  # columns: below this the three columns stack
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


def panel(title: str, *rows, style: str = "hud.frame") -> Panel:
    return Panel(Group(*rows), title=Text(title, style="hud.label"), title_align="left", border_style=style, padding=(0, 1))


def row(label: str, value) -> Text:
    out = Text(f"{label:<6}", style="hud.label")
    out.append(value if isinstance(value, Text) else Text(str(value), style="hud.value"))
    return out


def header(f: dict, now: datetime, subtitle: str) -> Table:
    clock = Group(Align.right(big(now.strftime("%H:%M"))), Align.right(Text(now.strftime("%a %d %b %Y").upper(), style="hud.dim")))
    left = Group(Text(TITLE, style="hud.title"), Text(subtitle, style="hud.dim"))
    link = Text(f"● LIVE LINK · {f['provider'].upper()}", style="hud.ok")
    grid = Table.grid(expand=True)
    grid.add_column(ratio=3)
    grid.add_column(ratio=2, justify="center", vertical="middle")
    grid.add_column(ratio=2, justify="right")
    grid.add_row(left, link, clock)
    return grid


def left_panels(f: dict, live: bool) -> list:
    window = f"{f['window']:,} tokens" if f["window"] else DASH
    panels = [panel("MODEL", Text(f["model"], style="hud.title"), Text(f["provider"], style="hud.dim")),
              panel("WINDOW", Text(window, style="hud.value"), Text(f["reason"] or "", style="hud.dim")),
              panel("KV CACHE", Text(f["kv"], style="hud.value"))]
    if live:
        panels.append(panel("TOKENS", row("IN", f"{f['tin']:,}"), row("OUT", f"{f['tout']:,}"), row("COST", f["cost"])))
    return panels


def centre(f: dict, live: bool, small: bool = False) -> Group:
    frac = f["tokens"] / f["window"] if f["window"] else 0
    parts = [Align.center(ring(frac, small)), Align.center(Text("CONTEXT", style="hud.title")),
             Align.center(Text(f"{f['tokens']:,} / {f['window']:,}" if f["window"] else DASH, style="hud.dim"))]
    if live:
        parts += [Text(), panel("SPEED  tok/s", Text("").join([spark(f["speeds"], 24), Text(f"  {f['speeds'][-1]:.0f}" if f["speeds"] else "",
                                                                                          style="hud.value")]))]
    return Group(*parts)


def right_panels(f: dict, live: bool) -> list:
    gpu, share, ram = f["gpu"], f["share"], f["ram"]
    vram = row("VRAM", bar(gpu[1] / gpu[2]) if gpu else DASH)
    gpu_rows = [vram] + ([Text(f"      {gb(gpu[1])} / {gb(gpu[2])}", style="hud.dim")] if gpu else [])
    if live:
        gpu_rows.insert(0, row("LOAD", bar(gpu[0] / 100) if gpu else DASH))
    gpu_rows.append(row("MODEL", bar(share, hot=False) if share is not None else DASH))
    elapsed = int(time.time() - f["started"])
    return [panel("GPU", *gpu_rows), panel("RAM", row("FREE", gb(ram) if ram else DASH)),
            panel("SESSION", row("CHAT", f["chat"]), row("DIR", f["dir"]),
                  row(CLOCK, f"{elapsed // 3600}h {elapsed // 60 % 60}m" if elapsed >= 3600 else f"{elapsed // 60}m {elapsed % 60:02d}s")
                  if live else row("SINCE", time.strftime("%H:%M", time.localtime(f["started"]))))]


def buttons() -> Text:
    out = Text(justify="center")
    for i, name in enumerate(SHORTCUTS):
        out.append("  " if i else "")
        out.append("[ ", style="hud.frame")
        out.append(name, style="hud.title")
        out.append(" ]", style="hud.frame")
    return out


def layout(f: dict, width: int, now: datetime | None = None, live: bool = False):
    """The dashboard as one renderable: three columns when `width` allows, stacked otherwise."""
    cols = [Group(*left_panels(f, live)), centre(f, live, width < WIDE), Group(*right_panels(f, live))]
    if width >= WIDE:
        body = Table.grid(expand=True, padding=(0, 1))
        for _ in cols:
            body.add_column(ratio=1)
        body.add_row(*cols)
    else:
        body = Group(cols[1], *cols[0].renderables, *cols[2].renderables)
    foot = Align.center(Text(f"{ARROW} PRESS ANY KEY TO RETURN", style="hud.dim")) if live else buttons()
    return Group(header(f, now or datetime.now(), SUBTITLE if width >= WIDE else "PERSONAL CODING SYSTEM"), Text(), body, Text(), foot)


def status_line(f: dict) -> Text:
    """◉ qwen3:4b  ctx ▰▰▱▱▱ 36%  ↑1,200 ↓340  ⚡ 15 tok/s ▂▃▅  ⏱ 12m  $0.00: the line under the prompt."""
    out = Text(f"{MODEL} {f['model']}  ", style="hud.title")
    out.append("ctx ", style="hud.label")
    out.append(bar(f["tokens"] / f["window"] if f["window"] else 0, 5))
    if f["turn"]:
        out.append(f"  ↑{f['turn'][0]:,} ↓{f['turn'][1]:,}", style="hud.value")
    if f["speeds"]:
        out.append(f"  ⚡ {f['speeds'][-1]:.0f} tok/s ", style="hud.value")
        out.append(spark(f["speeds"], 8))
    out.append(f"  {CLOCK} {int(time.time() - f['started']) // 60}m  {f['cost']}", style="hud.value")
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
