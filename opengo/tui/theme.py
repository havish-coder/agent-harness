"""The HUD look: a dark-navy sci-fi style of cyan frames, letter-spaced titles, ring gauges and sparklines.

Colours live here once, as a Rich `Theme` of named styles (`hud.title`, `hud.dim` ...). The helpers return Rich `Text`, so they
render with colour on a terminal and as plain characters in a recording or a test. `theme: "classic"` in the settings turns it all off.
"""
import math

from rich.text import Text
from rich.theme import Theme

CYAN, TEAL, FRAME, TEXT = "#3FD3FF", "#1F6F85", "#2A8FB0", "#D8F6FF"
AMBER, RED, GREEN = "#FFB547", "#FF5A5F", "#4BE3A6"

HUD = Theme({"hud.title": f"bold {CYAN}", "hud.cyan": CYAN, "hud.label": FRAME, "hud.value": TEXT, "hud.dim": TEAL, "hud.think": f"italic {TEAL}",
             "hud.warn": AMBER, "hud.ok": GREEN, "hud.err": f"bold {RED}", "hud.frame": FRAME})

TOOL, MODEL, RESULT, CLOCK, ARROW = "◈", "◉", "└", "⏱", "▸"

BLOCKS = "▁▂▃▄▅▆▇█"
WARN_AT, CRITICAL_AT = 0.7, 0.9          # a gauge turns amber above 70%, red above 90%


def spaced(text: str, sep: str = "·") -> str:
    """'age of agents' -> 'A·G·E  O·F  A·G·E·N·T·S': letter-spaced, for titles."""
    gap = "   " if sep == " " else "  "
    return gap.join(sep.join(word.upper()) for word in text.split())


def level(frac: float) -> str:
    """The style a gauge at `frac` (0 to 1) is drawn in."""
    return "hud.err" if frac > CRITICAL_AT else "hud.warn" if frac > WARN_AT else "hud.cyan"


def bar(frac: float, width: int = 10, hot: bool = True) -> Text:
    """▰▰▰▱▱▱ 36%: filled in cyan (amber above 70%, red above 90%; `hot=False`: always cyan, for gauges where full is good), the rest dim teal."""
    frac = min(max(frac, 0.0), 1.0)
    full = round(frac * width)
    out = Text("▰" * full, style=level(frac) if hot else "hud.cyan")
    out.append("▱" * (width - full), style="hud.dim")
    out.append(f" {round(frac * 100)}%", style="hud.value")
    return out


def spark(values, width: int = 8) -> Text:
    """▂▃▅▃: the last `width` values, from the smallest to the largest (all equal: a middle bar). '—' when there are none."""
    values = list(values)[-width:]
    if not values:
        return Text("—", style="hud.dim")
    low, span = min(values), (max(values) - min(values)) or 1
    return Text("".join(BLOCKS[3 if max(values) == low else round((v - low) / span * 7)] for v in values), style="hud.cyan")


def circle(w: int, h: int, n: int) -> list[tuple[int, int]]:
    """The cells of an ellipse `w` by `h`, clockwise from the top: about `n` of them, none twice. Terminal cells are twice as tall as
    wide, so w = 2h - 1 or so reads as a circle."""
    cells = {}
    for i in range(n):
        a = 2 * math.pi * i / n
        cells.setdefault((round((h - 1) / 2 - (h - 1) / 2 * math.cos(a)), round((w - 1) / 2 + (w - 1) / 2 * math.sin(a))), None)
    return list(cells)


def ring(frac: float, small: bool = False) -> Text:
    """A ring gauge of dots, filled clockwise from the top (● bright, ○ dim teal), with the percentage inside in big digits.
    `small` is the compact 5-line one for narrow terminals."""
    frac = min(max(frac, 0.0), 1.0)
    w, h, n = (9, 5, 16) if small else (17, 9, 30)
    cells = circle(w, h, n)
    done = round(frac * len(cells))
    grid = [[(" ", "")] * w for _ in range(h)]
    for i, (r, c) in enumerate(cells):
        grid[r][c] = ("●", level(frac)) if i < done else ("○", "hud.dim")
    pct = f"{round(frac * 100)}%"
    rows = [pct.center(w - 2)] if small or len(pct) > 3 else big(pct).plain.split("\n")      # "100%" in big digits wouldn't fit
    for i, line in enumerate(rows):
        start = (w - len(line)) // 2
        for j, ch in enumerate(line):
            if ch != " ":
                grid[(h - len(rows)) // 2 + i][start + j] = (ch, "hud.title" if len(rows) == 3 else "hud.value")
    out = Text()
    for r, row in enumerate(grid):
        for ch, style in row:
            out.append(ch, style=style)
        if r < h - 1:
            out.append("\n")
    return out


DIGITS = {"0": ("╭─╮", "│ │", "╰─╯"), "1": (" ╷ ", " │ ", " ╵ "), "2": ("╶─╮", "╭─╯", "╰─╴"), "3": ("╶─╮", "╶─┤", "╶─╯"),
          "4": ("╷ ╷", "╰─┤", "  ╵"), "5": ("╭─╴", "╰─╮", "╶─╯"), "6": ("╭─╴", "├─╮", "╰─╯"), "7": ("╶─╮", "  │", "  ╵"),
          "8": ("╭─╮", "├─┤", "╰─╯"), "9": ("╭─╮", "╰─┤", "╶─╯"), ":": (" ", "·", "·"), "%": ("o ╱", " ╱ ", "╱ o")}


def big(text: str) -> Text:
    """'14:30' in three-line digits, for the clock."""
    return Text("\n".join(" ".join(DIGITS[ch][row] for ch in text) for row in range(3)), style="hud.title")
