// The run graph is a Go board. You play black, the agent plays white: every request and every tool call is a stone with a number, and the
// conversation shows the same stone beside the same step. A stone's place is worked out once, when it is played, and never changes (Lesson 60):
//   - a request takes the first point of a new row, so the left edge of the board is your side of the game;
//   - each step takes the next point along the row, and the row turns back at the edge, so a step always touches the one before it;
//   - a sub-agent's own calls are small stones without a number (a reload doesn't bring them back, and must not renumber the rest).
// BoardLayout is pure (tests/test_web_page.py runs it in Node); Graph draws it in SVG, with Follow (the newest request at a readable size),
// Fit (everything) and wheel-zoom / drag-pan.
"use strict";
const SVG_NS = "http://www.w3.org/2000/svg";
const COLS = 9, CELL = 34, EDGE = 24, MIN_ROWS = 7, MAX_NODES = 400, FOLLOW_MAX = 2.6, LABELS_FROM = 1.7, LABEL_CHARS = 11;
const RADIUS = { request: 14, tool: 14, agent: 14, answer: 14, sub: 8 };

const shorten = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

class BoardLayout {
  constructor() {
    this.nodes = new Map();
    this.col = this.row = -1;          // the point played last
    this.step = 1;                     // which way the row runs: 1 right, -1 left
    this.moves = 0;                    // the number on the last numbered stone
    this.last = null;                  // the newest stone
  }

  add(id, kind, parentId) {
    const parent = parentId ? this.nodes.get(parentId) : null;
    if (kind === "tool" && parent && parent.kind === "agent") kind = "sub";
    if (kind === "request" || this.row < 0) {
      this.row += 1; this.col = 0; this.step = 1;
    } else if (this.col + this.step >= COLS || this.col + this.step < 1) {       // the edge: down one, and back the other way
      this.row += 1; this.step = -this.step;
    } else {
      this.col += this.step;
    }
    const number = kind === "request" || kind === "tool" ? ++this.moves : null;
    const node = { id, kind, number, col: this.col, row: this.row, x: this.col * CELL, y: this.row * CELL };
    // a step is joined to the stone played before it, a request to your last request
    node.from = kind === "request" ? this.request || null : this.last;
    if (kind === "request") this.request = node;
    this.last = node;
    this.nodes.set(id, node);
    return node;
  }

  get rows() { return Math.max(MIN_ROWS, this.row + 1); }
}

function makeLayout() {
  return new BoardLayout();
}

function boardPath(rows) {
  const w = (COLS - 1) * CELL, h = (rows - 1) * CELL;
  let d = "";
  for (let c = 0; c < COLS; c++) d += `M${c * CELL} 0V${h}`;
  for (let r = 0; r < rows; r++) d += `M0 ${r * CELL}H${w}`;
  return d;
}
function starPoints(rows) {                // where a 9 by 9 board has its marked points, carried on down a longer one
  const points = [];
  for (let r = 2; r < rows - 1; r += 2) for (const c of r % 4 === 2 ? [2, 6] : [4]) points.push([c * CELL, r * CELL]);
  return points;
}
function svg(tag, attrs, parent) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

class Graph {
  constructor(box, panel) {
    this.svg = box;
    this.wood = svg("rect", { class: "wood", rx: 5 }, box);
    this.grid = svg("path", { class: "grid" }, box);
    this.stars = svg("g", { class: "stars" }, box);
    this.links = svg("g", {}, box);
    this.dots = svg("g", {}, box);
    this.nodes = [];
    this.byId = new Map();
    this.layout = new BoardLayout();
    this.rows = 0;
    this.mode = "follow";                       // follow | fit | free
    this.view = { cx: 0, cy: 0, scale: 1 };
    this.panel = panel;
    let drag = null;
    box.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const p = this.point(ev);
      const factor = ev.deltaY < 0 ? 1.15 : 1 / 1.15;
      const v = this.view, scale = Math.min(3, Math.max(0.1, v.scale * factor));
      v.cx = p.x - (p.x - v.cx) * (v.scale / scale);   // zoom about the cursor
      v.cy = p.y - (p.y - v.cy) * (v.scale / scale);
      v.scale = scale;
      this.setMode("free");
    }, { passive: false });
    box.addEventListener("pointerdown", (ev) => { if (!ev.target.closest(".node")) { drag = { x: ev.clientX, y: ev.clientY }; box.setPointerCapture(ev.pointerId); } });
    box.addEventListener("pointermove", (ev) => {
      if (!drag) return;
      this.view.cx -= (ev.clientX - drag.x) / this.view.scale;
      this.view.cy -= (ev.clientY - drag.y) / this.view.scale;
      drag = { x: ev.clientX, y: ev.clientY };
      this.setMode("free");
    });
    box.addEventListener("pointerup", () => { drag = null; });
    this.board();
    if (window.ResizeObserver) new ResizeObserver(() => this.draw()).observe(box);
  }
  board(room = 0) {                              // the board itself: as many rows as the run needs, and as many as the panel has room for
    const rows = Math.max(this.layout.rows, room);
    if (this.rows === rows) return;
    this.rows = rows;
    for (const [k, v] of Object.entries({ x: -EDGE, y: -EDGE, width: (COLS - 1) * CELL + 2 * EDGE, height: (rows - 1) * CELL + 2 * EDGE })) this.wood.setAttribute(k, v);
    this.grid.setAttribute("d", boardPath(rows));
    this.stars.replaceChildren(...starPoints(rows).map(([cx, cy]) => svg("circle", { cx, cy, r: 2.2 })));
  }
  point(ev) {
    const box = this.svg.getBoundingClientRect(), v = this.view;
    return { x: v.cx + (ev.clientX - box.left - box.width / 2) / v.scale, y: v.cy + (ev.clientY - box.top - box.height / 2) / v.scale };
  }
  setMode(mode) {
    this.mode = mode;
    if (this.panel) this.panel.querySelectorAll("[data-graph]").forEach((b) => b.classList.toggle("on", b.dataset.graph === mode));
    this.draw();
  }
  add(id, kind, label, parentId, title) {
    if (this.byId.has(id)) return this.byId.get(id);
    const p = this.layout.add(id, kind, parentId), R = RADIUS[p.kind];
    const n = { id, kind: p.kind, number: p.number, x: p.x, y: p.y, status: "ok", g: svg("g", { transform: `translate(${p.x},${p.y})` }) };
    svg("title", {}, n.g).textContent = (p.number ? p.number + "  " : "") + (title || label);
    svg("circle", { class: "stone", r: R }, n.g);
    if (p.number) svg("text", { class: "num", y: 4, "text-anchor": "middle" }, n.g).textContent = p.number;
    if (kind === "answer") svg("circle", { class: "mark", r: 6 }, n.g);           // the marks a game record uses: a ring, a triangle, a cross
    if (kind === "agent") svg("path", { class: "mark", d: "M0 -7 6.5 4.5H-6.5z" }, n.g);
    svg("path", { class: "cross", d: "M-5 -5 5 5M5 -5 -5 5" }, n.g);
    if (p.kind !== "sub") svg("text", { class: "name", y: R + 5, "text-anchor": "middle" }, n.g).textContent = shorten(label || "", LABEL_CHARS);
    n.g.addEventListener("click", () => this.onClick && this.onClick(n));
    if (p.from) n.line = svg("path", { class: kind === "request" ? "chain" : "join", d: `M${p.from.x} ${p.from.y}L${p.x} ${p.y}` }, this.links);
    this.dots.appendChild(n.g);
    this.nodes.push(n);
    this.byId.set(id, n);
    this.setStatus(id, kind === "tool" || kind === "agent" ? "running" : "ok");
    if (this.nodes.length > MAX_NODES) this.clearOldest();
    $("graph-count").textContent = this.nodes.length + (this.nodes.length === 1 ? " step" : " steps");
    $("graph-empty").hidden = true;
    this.board(this.rows);
    this.draw();
    return n;
  }
  clearOldest() {
    const old = this.nodes.shift();
    old.g.remove();
    if (old.line) old.line.remove();
    this.byId.delete(old.id);
  }
  setStatus(id, status) {
    const n = this.byId.get(id);
    if (!n) return;
    n.status = status;
    n.g.setAttribute("class", `node ${n.kind} ${status}${n.stale ? " stale" : ""}${n.proof ? " " + n.proof : ""}`);
  }
  setProof(id, verdict) {                       // the answer's stone carries the verdict on the fix
    const n = this.byId.get(id);
    if (n) { n.proof = verdict; this.setStatus(id, n.status); }
  }
  stale(ids) {
    for (const id of ids) { const n = this.byId.get(id); if (n) { n.stale = true; this.setStatus(id, n.status); } }
  }
  clear() {
    this.nodes.forEach((n) => { n.g.remove(); if (n.line) n.line.remove(); });
    this.nodes = [];
    this.byId.clear();
    this.layout = new BoardLayout();
    this.board();
    $("graph-count").textContent = "";
    $("graph-empty").hidden = false;
    this.setMode("follow");
  }
  draw() {
    const box = this.svg.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const v = this.view, W = (COLS - 1) * CELL + 2 * EDGE, middle = ((COLS - 1) * CELL) / 2;
    if (this.mode !== "free") this.board(Math.floor((box.height / Math.min(FOLLOW_MAX, box.width / W) - 2 * EDGE) / CELL) + 1);
    const H = (this.rows - 1) * CELL + 2 * EDGE;
    if (this.mode === "fit") {
      v.scale = Math.min(FOLLOW_MAX, box.width / W, box.height / H);
      v.cx = middle; v.cy = H / 2 - EDGE;
    } else if (this.mode === "follow") {
      v.scale = Math.min(FOLLOW_MAX, box.width / W);          // the whole width of the board; the newest row stays in view
      const h = box.height / v.scale, newest = Math.max(0, this.layout.row) * CELL + EDGE + CELL;
      const top = Math.max(-EDGE, Math.min(newest, H - EDGE) - h);
      v.cx = middle; v.cy = top + h / 2;                      // a little room left over stays below the board
    }
    const w = box.width / v.scale, h = box.height / v.scale;
    this.svg.setAttribute("viewBox", `${(v.cx - w / 2).toFixed(1)} ${(v.cy - h / 2).toFixed(1)} ${w.toFixed(1)} ${h.toFixed(1)}`);
    this.svg.classList.toggle("named", v.scale >= LABELS_FROM);       // big enough to read a name under each stone; else the tooltips have them
  }
}
