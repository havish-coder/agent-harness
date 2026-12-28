"""Draw docs/images/hero.svg, the picture at the top of the README: one bug fix, played as stones on a Go board.

Run:  python scripts/render_hero.py

The letters of the name are drawn from the same circle as the stones, so no font is needed for them. The stones are played once, one after the
other; a viewer who asked for less motion, or whose program can't animate, sees the finished board.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "images" / "hero.svg"
CELL, COLS, ROWS = 80, 20, 8
WOOD, GRID, INK, SHELL, RED, GREEN = "#dfb066", "#a57c3e", "#1d1405", "#f5f2ea", "#c93c43", "#1a7d51"
MOVES = [(1, INK, SHELL, "You ask", "“The cart total is wrong”"), (2, RED, "#fff", "Runs the tests", "1 failed"), (3, SHELL, INK, "Reads", "cart.py"),
         (4, SHELL, INK, "Edits", "after you say yes"), (5, SHELL, INK, "Runs them again", "all pass"), ("", GREEN, "#fff", "Proved", "failed before, passes now")]


def at(i: int) -> int:
    return CELL // 2 + i * CELL


def main() -> None:
    w, h, y, r = CELL * COLS, CELL * ROWS, at(2), 52
    lines = "".join(f"M{at(c)} {at(0)}V{at(ROWS - 1)}" for c in range(COLS)) + "".join(f"M{at(0)} {at(j)}H{at(COLS - 1)}" for j in range(ROWS))
    p, e, n, g = at(4), at(6), at(8), at(10)
    word = (f"M{p + r} {y}A{r} {r} 0 1 1 {p - r} {y}A{r} {r} 0 1 1 {p + r} {y}M{p - r} {y - r - 12}V{y + 118}"
            f"M{e - r} {y}H{e + r}A{r} {r} 0 1 0 {e + 34} {y + 39}"
            f"M{n - r} {y + r + 12}V{y - r - 12}M{n - r} {y}A{r} {r} 0 0 1 {n + r} {y}V{y + r + 12}"
            f"M{g + r} {y}A{r} {r} 0 1 1 {g - r} {y}A{r} {r} 0 1 1 {g + r} {y}M{g + r} {y - r - 12}V{y + 66}A{r} {r} 0 0 1 {g - 44} {y + 92}")
    row, stones = at(5), []
    for i, (number, fill, text, title, note) in enumerate(MOVES):
        x = at(2 + 3 * i)
        mark = f'<text class="n" x="{x}" y="{row + 11}" fill="{text}">{number}</text>' if number else f'<circle cx="{x}" cy="{row}" r="14" fill="none" stroke="{text}" stroke-width="5"/>'
        join = f'<path d="M{x - 3 * CELL + 34} {row}H{x - 34}" stroke="{INK}" stroke-width="6"/>' if i else ""
        stones.append(f'<g class="move" style="animation-delay:{0.35 + i * 0.45:.2f}s">{join}<circle cx="{x}" cy="{row}" r="34" fill="{fill}"/>{mark}'
                      f'<text class="t" x="{x}" y="{row + 76}">{title}</text><text class="d" x="{x}" y="{row + 108}">{note}</text></g>')
    OUT.write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="OpenGo. One bug fix as stones on a Go board: you ask, the tests fail, it reads and edits the file, the tests pass, and the fix is proved.">
<style>
text {{ font-family: Bahnschrift, "DIN Alternate", "Avenir Next", "Segoe UI", Roboto, sans-serif; text-anchor: middle; }}
.n {{ font-size: 32px; font-weight: 600; }} .t {{ font-size: 29px; font-weight: 600; fill: {INK}; }} .d {{ font-size: 24px; fill: #4a340e; }}
.t, .d {{ paint-order: stroke; stroke: {WOOD}; stroke-width: 12px; stroke-linejoin: round; }}
.move {{ animation: play .35s ease-out both; }}
@keyframes play {{ from {{ opacity: 0; }} }}
@media (prefers-reduced-motion: reduce) {{ .move {{ animation: none; }} }}
</style>
<rect width="{w}" height="{h}" rx="14" fill="{WOOD}"/>
<path d="{lines}" stroke="{GRID}" stroke-width="2" fill="none"/>
<path d="{word}" fill="none" stroke="{WOOD}" stroke-width="44" stroke-linejoin="round"/>
<path d="{word}" fill="none" stroke="{INK}" stroke-width="24"/>
<circle cx="{at(2)}" cy="{y}" r="64" fill="{INK}"/><circle cx="{at(12)}" cy="{y}" r="64" fill="{SHELL}"/>
{"".join(stones)}
</svg>
''', encoding="utf-8", newline="\n")
    print(f"saved {OUT.name}")


if __name__ == "__main__":
    main()
