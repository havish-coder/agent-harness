"""Scale S3: `harness graph view` and `/graph`: the index drawn as one offline HTML page, a map of the project's files.

One self-contained file (inline CSS and JS, no network): files are dots coloured by top folder, imports are lines, and a
click opens the file's symbols and neighbours. Only paths, symbol names and first doc lines go in; never file contents.
Everything in the page is built with textContent, and the data is JSON with "</" escaped, so a hostile repo can't inject markup.
"""
import json
import re
import time
import webbrowser
from contextlib import closing
from pathlib import Path

from harness.graph.index import SKIPPED, connect, update

MAX_SYMBOLS = 150      # listed per file in the page; the rest is counted ("... and 40 more")
TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|[._]tests?\.[^/]*$|\.spec\.[^/]*$")


def map_data(root: Path) -> dict:
    with closing(connect(root)) as con:
        files = {p: {"p": p, "l": lang, "s": size, "t": int(bool(TEST.search(p))), "sym": [], "ns": 0, "doc": "", "imp": []}
                 for p, lang, size in con.execute("SELECT path, lang, size FROM files WHERE lang != ? ORDER BY path", (SKIPPED,))}
        for p, name, kind, line, end, sig, doc in con.execute(
                "SELECT path, qualname, kind, line, end_line, signature, doc FROM symbols ORDER BY path, line"):
            f = files.get(p)
            if f is None:
                continue
            if kind == "module":
                f["doc"] = doc or ""
                continue
            f["ns"] += 1
            if len(f["sym"]) < MAX_SYMBOLS:
                f["sym"].append([kind, name, sig or "", line, end])
        for p, target in con.execute("SELECT DISTINCT path, resolved FROM imports WHERE resolved IS NOT NULL ORDER BY path, resolved"):
            if p in files and target in files:
                files[p]["imp"].append(target)
    return {"name": root.name or str(root), "built": int(time.time()), "files": list(files.values()),
            "symbols": sum(f["ns"] for f in files.values()), "links": sum(len(f["imp"]) for f in files.values())}


def write_map(root: Path) -> Path:
    data = json.dumps(map_data(root), separators=(",", ":")).replace("</", "<\\/")     # ensure_ascii keeps U+2028 etc. escaped too
    out = root / ".harness" / "graph" / "map.html"
    out.write_text(PAGE.replace("__DATA__", data), encoding="utf-8")
    return out


def make_map(root: Path, open_browser: bool = True) -> Path:
    """Refresh the index, write the page, open it. Raises ValueError in the home folder or a drive root."""
    root = Path(root).resolve()
    update(root)
    out = write_map(root)
    if open_browser:
        webbrowser.open(out.as_uri())
    return out


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Code map</title>
<style>
:root{color-scheme:light dark;--bg:#f4f6fa;--surface:#fff;--ink:#1b2130;--muted:#667085;--line:#e1e5ee;--edge:#8a94ab;--out:#2f6bff;--in:#e8590c;--ring:#1b2130}
@media (prefers-color-scheme:dark){:root{--bg:#0e1117;--surface:#161b25;--ink:#e6eaf3;--muted:#8d97ad;--line:#262d3b;--edge:#6b768f;--out:#6c9cff;--in:#ff9a5c;--ring:#fff}}
*{box-sizing:border-box}
body{margin:0;height:100vh;display:grid;grid-template-rows:auto 1fr;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;flex-wrap:wrap;align-items:center;gap:10px 22px;padding:12px 20px;background:var(--surface);border-bottom:1px solid var(--line)}
h1{margin:0;font-size:18px;font-weight:650}
h1 small{font-weight:400;color:var(--muted);margin-left:8px;font-size:12px}
.stats{display:flex;gap:8px}.stat{padding:3px 10px;border-radius:99px;background:var(--bg);border:1px solid var(--line);color:var(--muted);font-size:12px}
.stat b{color:var(--ink)}
.tools{margin-left:auto;display:flex;gap:10px;align-items:center}
input[type=search]{width:260px;padding:7px 12px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:inherit}
input[type=search]:focus{outline:2px solid var(--out);outline-offset:-1px}
button{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer}
button:hover{border-color:var(--out)}
label.chk{display:flex;gap:6px;align-items:center;cursor:pointer;user-select:none;color:var(--muted)}
main{display:grid;grid-template-columns:200px 1fr 340px;min-height:0}
aside{background:var(--surface);overflow:auto;padding:14px}
#folders{border-right:1px solid var(--line)}#panel{border-left:1px solid var(--line)}
aside h3{margin:0 0 8px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
.f{display:flex;align-items:center;gap:8px;padding:3px 0;cursor:pointer}
.sw{width:11px;height:11px;border-radius:50%;flex:none}.f .n{margin-left:auto;color:var(--muted);font-size:12px}
.f span.t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#wrap{position:relative;min-width:0;min-height:0}
canvas{position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab}
#tip{position:absolute;pointer-events:none;background:var(--ink);color:var(--bg);padding:3px 8px;border-radius:6px;font-size:12px;display:none;max-width:420px;word-break:break-all}
#hint{position:absolute;left:14px;bottom:10px;color:var(--muted);font-size:12px;pointer-events:none}
#panel h2{margin:0 0 4px;font-size:15px;word-break:break-all}
.meta{color:var(--muted);font-size:12px;margin-bottom:10px}.doc{margin:0 0 12px;padding:8px 10px;border-left:3px solid var(--out);background:var(--bg);border-radius:0 6px 6px 0}
.sym{display:grid;grid-template-columns:auto 1fr auto;gap:2px 8px;padding:4px 0;border-bottom:1px solid var(--line);font-size:13px}
.kind{font-size:10px;text-transform:uppercase;color:var(--muted);align-self:center;min-width:48px}
.sym code,.sig{font-family:ui-monospace,Consolas,monospace;font-size:12px}
.sig{grid-column:2/4;color:var(--muted);word-break:break-all}.ln{color:var(--muted);font-size:12px}
.nb{display:block;width:100%;text-align:left;margin:3px 0;padding:4px 8px;font-size:12px;font-family:ui-monospace,Consolas,monospace;word-break:break-all}
.empty{color:var(--muted)}
@media (max-width:900px){main{grid-template-columns:1fr}#folders,#panel{display:none}}
</style></head><body>
<header>
  <h1 id="title"><small id="built"></small></h1>
  <div class="stats" id="stats"></div>
  <div class="tools">
    <label class="chk"><input type="checkbox" id="tests"> Show tests</label>
    <label class="chk"><input type="checkbox" id="docs"> Show docs</label>
    <input type="search" id="q" placeholder="Search files and symbols" aria-label="Search files and symbols">
    <button id="fit">Fit</button>
  </div>
</header>
<main>
  <aside id="folders"><h3>Folders</h3><div id="flist"></div></aside>
  <div id="wrap"><canvas id="c"></canvas><div id="tip"></div><div id="hint">Drag to pan, scroll to zoom, click a file</div></div>
  <aside id="panel"><p class="empty">Click a file to see its symbols and what it connects to.</p></aside>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const $ = id => document.getElementById(id);
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

document.title = D.name + " - code map";
$("title").prepend(document.createTextNode(D.name));
$("built").textContent = "built " + new Date(D.built * 1000).toLocaleString();
for (const [n, label] of [[D.files.length, "files"], [D.symbols, "symbols"], [D.links, "import links"]]) {
  const s = el("span", "stat"); s.append(el("b", "", n.toLocaleString()), document.createTextNode(" " + label)); $("stats").append(s);
}

// ---- data
const nodes = D.files.map(f => Object.assign({}, f, {
  top: f.p.includes("/") ? f.p.split("/")[0] : "(root)", out: [], inn: [], x: 0, y: 0, vx: 0, vy: 0,
  r: Math.min(14, 4 + 1.6 * Math.sqrt(f.ns)), hay: (f.p + "\n" + f.sym.map(s => s[1]).join("\n")).toLowerCase()}));
const byPath = new Map(nodes.map(n => [n.p, n]));
const edges = [];
for (const n of nodes) for (const t of n.imp) { const m = byPath.get(t); if (m && m !== n) { edges.push([n, m]); n.out.push(m); m.inn.push(n); } }
const counts = new Map(), code = new Map();      // code = files in a language the index parses, tests apart: that is what orders the folders
for (const n of nodes) { counts.set(n.top, (counts.get(n.top) || 0) + 1); if (n.l && !n.t) code.set(n.top, (code.get(n.top) || 0) + 1); }
const tops = [...counts.keys()].sort((a, b) => (code.get(b) || 0) - (code.get(a) || 0) || counts.get(b) - counts.get(a) || (a < b ? -1 : 1));
const PALETTE = ["#3b82f6", "#f59e0b", "#ef4444", "#10b981", "#a855f7", "#06b6d4", "#ec4899", "#84cc16", "#f97316", "#94a3b8"];   // distinct hues, the biggest code folder first
const color = new Map(tops.map((t, i) => [t, PALETTE[i] || `hsl(${Math.round(i * 137.5) % 360} 60% 55%)`]));
const enabled = new Set(tops);
let big = new Set(), showTests = false, showDocs = false, vis = [], visEdges = [], query = "", matches = null, selected = null, hover = null;

// ---- layout: each folder has an anchor on a circle; files are pulled to it, repel each other, and are linked by imports
const R = 90 + 22 * Math.sqrt(nodes.length);
const anchor = new Map(tops.map((t, i) => [t, {x: R * Math.cos(2 * Math.PI * i / tops.length), y: R * Math.sin(2 * Math.PI * i / tops.length)}]));
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;     // fixed seed: same map every time
for (const n of nodes) { const a = anchor.get(n.top); n.x = a.x + (rnd() - .5) * 80; n.y = a.y + (rnd() - .5) * 80; }
let alpha = 1;
function step() {
  const n = vis.length;
  for (let i = 0; i < n; i++) {
    const p = vis[i], a = anchor.get(p.top);
    p.vx += (a.x - p.x) * .03 * alpha; p.vy += (a.y - p.y) * .03 * alpha;
    for (let j = i + 1; j < n; j++) {
      const q = vis[j]; let dx = p.x - q.x, dy = p.y - q.y, d2 = dx * dx + dy * dy;
      if (d2 > 25000) continue;
      if (d2 < 30) { dx = (i - j) * .3; dy = .3; d2 = 30; }
      const f = 420 * alpha / d2; p.vx += dx * f; p.vy += dy * f; q.vx -= dx * f; q.vy -= dy * f;
    }
  }
  for (const [p, q] of visEdges) {
    const dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1, f = (d - 45) / d * .05 * alpha;
    p.vx += dx * f; p.vy += dy * f; q.vx -= dx * f; q.vy -= dy * f;
  }
  for (const p of vis) { p.x += p.vx; p.y += p.vy; p.vx *= .6; p.vy *= .6; }
  alpha *= .985;
}
const isVisible = n => enabled.has(n.top) && (showTests || !n.t) && (showDocs || !!n.l);        // docs and other non-code files are hidden until asked for
function refilter() {
  vis = nodes.filter(isVisible); const set = new Set(vis);
  visEdges = edges.filter(([a, b]) => set.has(a) && set.has(b));
  big = new Set(vis.slice().sort((a, b) => b.r - a.r).slice(0, 15));       // the biggest files are named without being asked
  if (selected && !set.has(selected)) selected = null;
  alpha = 1; for (let i = 0; i < 250; i++) step();     // settled before the first draw: no animation to keep smooth
  fit(); render(); draw();
}

// ---- view
const cv = $("c"), ctx = cv.getContext("2d");
let W = 1, H = 1, dpr = 1; const view = {k: 1, x: 0, y: 0};
function fit() {
  if (!vis.length) return;
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const n of vis) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); }
  view.k = Math.min(3, .9 * W / Math.max(1, x1 - x0), .9 * H / Math.max(1, y1 - y0));
  view.x = W / 2 - (x0 + x1) / 2 * view.k; view.y = H / 2 - (y0 + y1) / 2 * view.k;
}
let sized = false;
new ResizeObserver(() => {
  const b = $("wrap").getBoundingClientRect(); dpr = window.devicePixelRatio || 1;
  W = Math.max(1, b.width); H = Math.max(1, b.height); cv.width = W * dpr; cv.height = H * dpr;
  if (!sized) { sized = true; fit(); } draw();
}).observe($("wrap"));

// ---- drawing
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name);
function related(n) { return n ? new Set([n, ...n.out, ...n.inn]) : null; }
function draw() {
  const focus = hover || selected, near = related(focus), edge = css("--edge"), cout = css("--out"), cin = css("--in");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
  if (!vis.length) { ctx.fillStyle = css("--muted"); ctx.font = "14px system-ui"; ctx.fillText("No files to show. Turn on a folder or Show tests.", 24, 36); return; }
  ctx.setTransform(dpr * view.k, 0, 0, dpr * view.k, dpr * view.x, dpr * view.y);
  ctx.lineWidth = 1 / view.k; ctx.globalAlpha = focus || matches ? .07 : .22; ctx.strokeStyle = edge; ctx.beginPath();
  for (const [a, b] of visEdges) { ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); }
  ctx.stroke();
  if (focus) {
    ctx.globalAlpha = .9; ctx.lineWidth = 1.8 / view.k;
    for (const [col, list, from] of [[cout, focus.out, true], [cin, focus.inn, false]]) {
      ctx.strokeStyle = col; ctx.beginPath();
      for (const m of list) { if (!isVisible(m)) continue; const a = from ? focus : m, b = from ? m : focus; ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); }
      ctx.stroke();
    }
  }
  for (const n of vis) {
    const lone = !n.out.length && !n.inn.length, dim = (matches && !matches.has(n)) || (focus && !near.has(n));
    ctx.globalAlpha = dim ? .15 : lone ? .55 : 1; ctx.fillStyle = color.get(n.top);
    ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, 6.2832); ctx.fill();
    if (n === selected || n === hover) { ctx.globalAlpha = 1; ctx.lineWidth = 2 / view.k; ctx.strokeStyle = css("--ring"); ctx.stroke(); }
  }
  ctx.globalAlpha = 1; ctx.font = `${11 / view.k}px system-ui`; ctx.lineJoin = "round"; ctx.lineWidth = 3.5 / view.k; ctx.strokeStyle = css("--bg");   // the halo keeps names readable over lines
  let labels = 0;
  for (const n of vis) {
    const show = n === focus || (focus ? near.has(n) : matches ? matches.has(n) && labels++ < 60 : view.k > 1.6 || big.has(n));
    if (!show) continue;
    const name = n.p.slice(n.p.lastIndexOf("/") + 1), x = n.x + n.r + 3 / view.k, y = n.y + 4 / view.k;
    ctx.strokeText(name, x, y); ctx.fillStyle = css("--ink"); ctx.fillText(name, x, y);
  }
}
// ---- side lists
const flist = $("flist");
for (const t of tops) {
  const row = el("label", "f"), box = el("input"), sw = el("span", "sw");
  box.type = "checkbox"; box.checked = true; sw.style.background = color.get(t);
  box.onchange = () => { box.checked ? enabled.add(t) : enabled.delete(t); refilter(); };
  row.append(box, sw, el("span", "t", t), el("span", "n", String(counts.get(t)))); flist.append(row); row._box = box; row.dataset.top = t;
}
$("tests").onchange = e => { showTests = e.target.checked; refilter(); };
$("docs").onchange = e => { showDocs = e.target.checked; refilter(); };
$("fit").onclick = () => { fit(); draw(); };
$("q").oninput = e => {
  query = e.target.value.trim().toLowerCase();
  matches = query ? new Set(nodes.filter(n => n.hay.includes(query) && isVisible(n))) : null; draw();
};

// ---- panel
function link(n) { const b = el("button", "nb", n.p); b.onclick = () => choose(n); return b; }
function section(title, list) {
  const box = el("div"); box.append(el("h3", "", `${title} (${list.length})`));
  list.length ? list.slice().sort((a, b) => a.p < b.p ? -1 : 1).forEach(n => box.append(link(n))) : box.append(el("p", "empty", "none"));
  box.style.marginTop = "14px"; return box;
}
function render() {
  const p = $("panel"); p.replaceChildren();
  if (!selected) { p.append(el("p", "empty", "Click a file to see its symbols and what it connects to.")); return; }
  const n = selected;
  p.append(el("h2", "", n.p), el("div", "meta", `${n.l || "text"} - ${n.s.toLocaleString()} bytes - ${n.ns} symbols${n.t ? " - test file" : ""}`));
  if (n.doc) p.append(el("p", "doc", n.doc));
  const box = el("div"); box.append(el("h3", "", `Symbols (${n.ns})`));
  if (!n.ns) box.append(el("p", "empty", "none"));
  for (const [kind, name, sig, line, end] of n.sym) {
    const row = el("div", "sym"), c = el("code", "", name);
    row.append(el("span", "kind", kind), c, el("span", "ln", line === end ? `L${line}` : `L${line}-${end}`));
    if (sig) row.append(el("div", "sig", sig)); box.append(row);
  }
  if (n.ns > n.sym.length) box.append(el("p", "empty", `... and ${n.ns - n.sym.length} more`));
  p.append(box, section("Imports", n.out), section("Imported by", n.inn));
}
function choose(n) {                           // a neighbour may be hidden by a filter: show what it needs
  if (n.t && !showTests) { showTests = true; $("tests").checked = true; }
  if (!n.l && !showDocs) { showDocs = true; $("docs").checked = true; }
  if (!enabled.has(n.top)) { enabled.add(n.top); for (const r of flist.children) if (r.dataset.top === n.top) r._box.checked = true; }
  if (!vis.includes(n)) refilter();
  selected = n; view.x = W / 2 - n.x * view.k; view.y = H / 2 - n.y * view.k; render(); draw();
}

// ---- pointer
function pick(ev) {
  const b = cv.getBoundingClientRect(), x = (ev.clientX - b.left - view.x) / view.k, y = (ev.clientY - b.top - view.y) / view.k;
  let best = null, bd = 1e9;
  for (const n of vis) { const d = Math.hypot(n.x - x, n.y - y); if (d < n.r + 4 / view.k && d < bd) { best = n; bd = d; } }
  return best;
}
let drag = null;
cv.onpointerdown = e => { drag = {x: e.clientX, y: e.clientY, moved: 0}; cv.setPointerCapture(e.pointerId); cv.style.cursor = "grabbing"; };
cv.onpointermove = e => {
  if (drag) {
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.moved += Math.abs(dx) + Math.abs(dy);
    view.x += dx; view.y += dy; drag.x = e.clientX; drag.y = e.clientY; draw(); return;
  }
  const n = pick(e), tip = $("tip");
  if (n !== hover) { hover = n; draw(); }
  cv.style.cursor = n ? "pointer" : "grab"; tip.style.display = n ? "block" : "none";
  if (n) { tip.textContent = n.p; const b = $("wrap").getBoundingClientRect(); tip.style.left = e.clientX - b.left + 14 + "px"; tip.style.top = e.clientY - b.top + 14 + "px"; }
};
cv.onpointerup = e => {
  cv.style.cursor = "grab";
  if (drag && drag.moved < 5) { selected = pick(e); render(); draw(); }
  drag = null;
};
cv.onpointerleave = () => { hover = null; $("tip").style.display = "none"; draw(); };
cv.onwheel = e => {
  e.preventDefault(); const b = cv.getBoundingClientRect(), mx = e.clientX - b.left, my = e.clientY - b.top, f = Math.exp(-e.deltaY * .0015);
  const k = Math.min(8, Math.max(.05, view.k * f)); view.x = mx - (mx - view.x) * k / view.k; view.y = my - (my - view.y) * k / view.k; view.k = k; draw();
};
matchMedia("(prefers-color-scheme:dark)").onchange = draw;
refilter();
</script></body></html>
"""
