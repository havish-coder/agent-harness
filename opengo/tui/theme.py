"""The board look: the terminal as a game record, the same as the web page. ○ is you (black), ● is the agent (white), and a small Go board
is the context window, filling with stones.

One rule for colour: wood is your move (a question waiting for you), blue is the agent at work, green and red are passed and failed; the
rest is text and dim text. Colours live here once, as a Rich `Theme` of named styles (`hud.title`, `hud.dim` ...; the names are older than
the look). The helpers return Rich `Text`, so they render with colour on a terminal and as plain characters in a recording or a test.
`theme: "classic"` in the settings turns it all off.
"""
from rich.text import Text
from rich.theme import Theme

SHELL, TEXT, DIM, LINE = "#F5F2EA", "#D6DEEA", "#8899B6", "#4A5D80"
BAND = "#1F2D49"                         # behind what you typed
WOOD, LIVE, GOOD, BAD = "#DFB066", "#62CDEA", "#72D8A6", "#FF8A8A"

HUD = Theme({"hud.title": f"bold {SHELL}", "hud.stone": SHELL, "hud.value": TEXT, "hud.dim": DIM, "hud.think": f"italic {DIM}", "hud.line": LINE, "hud.you": f"on {BAND}",
             "hud.live": LIVE, "hud.warn": WOOD, "hud.move": f"bold {WOOD}", "hud.ok": f"bold {GOOD}", "hud.err": f"bold {BAD}"})

YOU, AGENT, RESULT, BAR = "○", "●", "│", "┃"
SIZE = 9                                 # a 9 by 9 board: 81 points

BLOCKS = "▁▂▃▄▅▆▇█"
WARN_AT, CRITICAL_AT = 0.7, 0.9          # a gauge turns to wood above 70%, red above 90%


def wordmark() -> Text:
    """○peng●: your stone opens, the agent's answers."""
    return Text(f"{YOU}peng{AGENT}", style="hud.title")


def level(frac: float) -> str:
    """The style a gauge at `frac` (0 to 1) is drawn in."""
    return "hud.err" if frac > CRITICAL_AT else "hud.warn" if frac > WARN_AT else "hud.stone"


def stones(frac: float, points: int) -> int:
    """How many of `points` are taken at `frac`: at least one as soon as anything is used, all of them only when it is full."""
    frac = min(max(frac, 0.0), 1.0)
    return points if frac == 1 else min(max(round(frac * points), 1 if frac else 0), points - 1)


def bar(frac: float, width: int = 10, hot: bool = True) -> Text:
    """●●●●······ 36%: a row of stones (wood above 70%, red above 90%; `hot=False`: never, for gauges where full is good)."""
    frac = min(max(frac, 0.0), 1.0)
    full = stones(frac, width)
    out = Text(AGENT * full, style=level(frac) if hot else "hud.stone")
    out.append("·" * (width - full), style="hud.line")
    out.append(f" {round(frac * 100)}%", style="hud.value")
    return out


def spark(values, width: int = 8) -> Text:
    """▂▃▅▃: the last `width` values, from the smallest to the largest (all equal: a middle bar). '—' when there are none."""
    values = list(values)[-width:]
    if not values:
        return Text("—", style="hud.dim")
    low, span = min(values), (max(values) - min(values)) or 1
    return Text("".join(BLOCKS[3 if max(values) == low else round((v - low) / span * 7)] for v in values), style="hud.value")


def board(frac: float, size: int = SIZE) -> Text:
    """A Go board with a stone on `frac` of its points, laid row by row: 17 characters by 9 lines, which looks square in a terminal."""
    taken, style, out = stones(frac, size * size), level(frac), Text()
    for r in range(size):
        row = "┌┬┐" if r == 0 else "└┴┘" if r == size - 1 else "├┼┤"
        for c in range(size):
            if r * size + c < taken:
                out.append(AGENT, style=style)
            else:
                out.append(row[0 if c == 0 else 2 if c == size - 1 else 1], style="hud.line")
            if c < size - 1:
                out.append("─", style="hud.line")
        if r < size - 1:
            out.append("\n")
    return out
