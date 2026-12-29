// The dashboard: conversation and message box in the middle, a side column of Control Center / Plan / Run Graph / Event Log. The conversation
// so far comes from /api/state, then /events streams what happens next; both go through show(), so a reload draws exactly what a live page
// drew. Model text becomes HTML only through md() (markdown.js), which escapes everything first; everything else goes in with textContent.
"use strict";
const $ = (id) => document.getElementById(id);
const chat = $("chat"), term = $("term"), logBox = $("log"), text = $("text");

function el(tag, cls, words) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (words !== undefined) e.textContent = words;
  return e;
}
const clock = () => new Date().toTimeString().slice(0, 8);
const nearBottom = (box) => box.scrollHeight - box.scrollTop - box.clientHeight < 90;
function append(box, node, scroller = box) {
  const follow = nearBottom(scroller);
  box.appendChild(node);
  if (follow) scroller.scrollTop = scroller.scrollHeight;
  return node;
}
const short = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
const kTokens = (n) => (n / 1000).toFixed(1) + "k";
const KINDS = new Map(Object.entries({ py: "py", js: "js", mjs: "js", ts: "js", html: "html", css: "css", md: "md", c: "cpp", cc: "cpp", cpp: "cpp", h: "cpp", hpp: "cpp", json: "json" }));
const SHAPES = { dir: "M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z", file: "M6 3h8l5 5v13H6zM14 3v5h5" };
function icon(name, dir) {           // one small SVG, coloured by file type through its class (app.css)
  const svg = document.createElementNS(SVG_NS, "svg"), path = svg.appendChild(document.createElementNS(SVG_NS, "path"));
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "ico " + (dir ? "dir" : KINDS.get(name.split(".").pop().toLowerCase()) || "other"));
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", SHAPES[dir ? "dir" : "file"]);
  return svg;
}

// --- the run graph (graph.js): fixed places, labels that don't overlap, Follow and Fit; Expand makes it cover the middle of the page ---------
const graph = new Graph($("graph"), $("graph-panel"));
document.querySelectorAll("[data-graph]").forEach((b) => b.addEventListener("click", () => graph.setMode(b.dataset.graph)));
function setExpanded(on) {
  $("app").classList.toggle("graph-open", on);
  $("graph-expand").textContent = on ? "Close" : "Expand";
  graph.draw();
}
$("graph-expand").addEventListener("click", () => setExpanded(!$("app").classList.contains("graph-open")));

// --- what the page remembers ---------------------------------------------------------------------------------------------
const calls = new Map();           // tool call id -> {box, result, chars, head, name, args}
const changed = new Set();         // files the agent wrote in this session (the explorer marks them)
let request = null;                // the current request: {node, els: [], nodes: []}
let requests = 0, agents = 0;
let stream = null;                 // the reply being streamed: {box, body, text}
let lastStreamed = null;           // the reply streamed last: the final answer usually repeats it
let thinking = null;
let busy = false;
let working = {};                  // the sub-agents at work: name -> graph node (several with a cloud model)
let modelName = "";                // named on the agent's messages
let shellRuns = 0;                 // run_shell calls still waiting for their result: a warning or error meanwhile is about a command
let verdict = null;                // whether the fix is proved, held until the answer it belongs to
let modeHelp = {};                 // what each permission mode means, from the server (MODE_HELP)

function chatItem(node) {
  append(chat, node);
  if (request) request.els.push(node);
  return node;
}
// Who played: a black stone is you, a white one the agent. The number is the step's number on the board (graph.js).
function stone(colour, number, name) {
  const s = el("span", "stone " + colour, number || "");
  s.title = name;
  return s;
}
function agentBubble() {
  const box = el("div", "msg agent");
  box.title = modelName ? "Written by " + modelName : "";
  box.appendChild(el("span", "unseen", "Agent:"));
  const body = box.appendChild(el("div", "md"));
  chatItem(box);
  return { box, body, text: "" };
}
// What the startup journal line says in plain words, or null for any other line (session.journal_banner: "progress journal read as information|to pick up from (...)").
const journalWords = (words) => !/^progress journal read /.test(words) ? null : words.includes("as information") ?
  "Progress journal loaded as information, not instructions." : "Progress journal loaded. The agent starts from where the last chat stopped.";
function system(kind, words) {
  const box = chatItem(el("div", "sys " + kind)), plain = journalWords(words);
  if (kind === "info" && plain) {
    box.textContent = plain;
    const view = box.appendChild(el("button", "btn option", "View journal"));
    view.type = "button";
    view.addEventListener("click", () => selectTab("journal"));
  } else if (kind === "info" && words.length > 200) {       // long: the first 120 characters, the rest on request
    const cut = words.slice(0, 120) + "…", body = box.appendChild(el("span", "", cut)), more = box.appendChild(el("button", "btn option", "Show more"));
    more.type = "button";
    more.addEventListener("click", () => {
      const open = more.textContent === "Show more";
      body.textContent = open ? words : cut;
      more.textContent = open ? "Show less" : "Show more";
    });
  } else {
    box.textContent = words;
  }
}
function logLine(cls, words, live) {
  const line = el("div");
  if (live) line.appendChild(el("span", "t", clock()));      // a line replayed from the state has no time: none is shown
  line.appendChild(el("span", cls, words));
  append(logBox, line);
  while (logBox.childElementCount > 600) logBox.firstChild.remove();
}
function termLine(cls, words, live) {
  const line = el("div", cls);
  if (live && cls !== "cmd") line.prepend(el("span", "t", clock()));
  line.appendChild(document.createTextNode(words));
  append(term, line);
  while (term.childElementCount > 800) term.firstChild.remove();
}
function setState(words) {
  $("current-state").textContent = words;
  $("current-state").classList.toggle("ask-you", words === "Waiting for your answer");
}
function refreshChip() {
  const asking = [...cards.values()].some((c) => !c.card.classList.contains("done"));
  $("busy-chip").textContent = asking ? "Needs your answer" : busy ? "Working" : "Ready";
  $("busy-chip").className = "chip" + (asking ? " ask" : busy ? " working" : "");
}

const SUBJECT = ["path", "command", "pattern", "url", "query", "task", "name", "question"];
function subjectOf(args) {
  if (Array.isArray(args.todos)) return ["", `${args.todos.filter((t) => t.status === "completed").length} of ${args.todos.length} steps done`];
  for (const k of SUBJECT) if (typeof args[k] === "string") return [k, args[k]];
  const first = Object.entries(args)[0];
  return first ? [first[0], JSON.stringify(first[1])] : ["", ""];
}
const cleanPath = (p) => p.replace(/\\/g, "/").replace(/^\.\//, "");

// A tool call is a card: status icon, name, subject, size, chevron. The head is role=button (the path link lives inside it).
function toolCall(e, live) {
  const [key, subject] = subjectOf(e.args || {});
  const box = el("div", "call running");
  const head = box.appendChild(el("div", "call-head"));
  head.setAttribute("role", "button");
  head.setAttribute("aria-expanded", "false");
  head.tabIndex = 0;
  const node = graph.add(e.id, "tool", e.name, request && request.node.id, `${e.name} ${subject}`);
  head.append(stone("white", node.number, `Step ${node.number}`), el("span", "tool", e.name));
  const sub = head.appendChild(el("span", "subject"));
  if (key === "path") {
    const link = sub.appendChild(el("a", "", subject)), open = () => openFile(cleanPath(subject));
    link.tabIndex = 0;
    link.setAttribute("role", "link");
    link.addEventListener("click", (ev) => { ev.stopPropagation(); open(); });
    link.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.stopPropagation(); ev.preventDefault(); open(); } });
  } else {
    sub.textContent = short(subject.replace(/\s+/g, " "), 120);
  }
  const chars = head.appendChild(el("span", "chars"));
  head.appendChild(el("span", "chev"));
  const result = box.appendChild(el("pre", "hidden"));
  const toggle = () => head.setAttribute("aria-expanded", String(!result.classList.toggle("hidden")));
  head.addEventListener("click", toggle);
  head.addEventListener("keydown", (ev) => {
    if (ev.target !== head || (ev.key !== "Enter" && ev.key !== " ")) return;      // the path link and the composer handle their own keys
    ev.preventDefault();
    toggle();
  });
  chatItem(box);
  if (request) request.nodes.push(e.id);
  calls.set(e.id, { box, result, chars, head, name: e.name, args: e.args || {} });
  logLine("tool", `${node.number}  ${e.name} ${short(subject, 60)}`, live);
  if (e.name === "run_shell") { shellRuns += 1; termLine("cmd", e.args.command || "", live); }
  setState(`Running ${e.name}`);
  return node;
}

function toolResult(e, live) {
  const call = calls.get(e.id);
  if (call && call.name === "run_shell" && shellRuns > 0) shellRuns -= 1;
  const status = call && (call.denied || e.not_run) ? "denied" : e.error ? "error" : "ok";     // a call that wasn't run also gets a result: keep it "not run"
  graph.setStatus(e.id, status);
  if (!call) return;
  call.box.className = "call " + status;
  call.result.textContent = e.text + (e.chars > e.text.length ? `\n… (${e.chars.toLocaleString()} characters in all)` : "");
  call.chars.textContent = status === "denied" ? "not run" : e.error ? "failed" : `${e.chars.toLocaleString()} characters`;
  if (e.name === "run_shell") termLine(e.error ? "bad" : "out", e.text, live);
  if (e.error && status !== "denied") logLine("bad", `✗ ${e.name}: ${short(e.text.split("\n")[0], 80)}`, live);
  if (!e.error && ["write_file", "edit_file", "write_function"].includes(e.name) && call.args.path) {
    changed.add(cleanPath(call.args.path));
    refreshTree();
    if ($("file-tab").dataset.path === cleanPath(call.args.path)) openFile(cleanPath(call.args.path), false);
  }
  setState("Thinking…");
}

function notRun(e, live) {
  graph.setStatus(e.id, "denied");
  const call = calls.get(e.id);
  if (call) { call.denied = true; call.box.className = "call denied"; call.chars.textContent = "not run"; }
  logLine("warn", `Not run: ${e.reason}`, live);
}

// --- questions from the agent: an approval, a choice, or text; the first page to answer wins -------------------------------------------
const cards = new Map();           // question id -> {card, payload}
const RISKY = /^(deletes|rewrites|overwrites|runs as administrator|changes files outside)/;
function diffView(text) {
  const pre = el("pre", "diff");
  for (const line of text.split("\n")) {
    const cls = /^(\+\+\+|---|new file)/.test(line) ? "head" : line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
    pre.appendChild(el("span", cls, line + "\n"));
  }
  return pre;
}
function choiceButton(box, label, cls, id, value, reason) {
  const b = box.appendChild(el("button", "btn " + cls, label));
  b.type = "button";
  b.addEventListener("click", async () => {
    const r = await api("/api/answer", { id, answer: typeof value === "function" ? value() : value, ...(reason && reason.value.trim() ? { reason: reason.value.trim() } : {}) });
    if (r.error) system("warn", r.error);
  });
  return b;
}
function question(e) {
  if (cards.has(e.id)) return;
  setExpanded(false);                    // a question must be seen: back to the conversation, whatever was open
  selectTab("chat");
  const card = el("div", "ask " + e.kind), title = card.appendChild(el("div", "ask-title")), buttons = el("div", "ask-buttons");
  let yes = null, no = null;
  if (e.kind === "approval") {
    title.appendChild(el("b", "", `Allow ${e.tool}?`));
    if (e.destructive) title.appendChild(el("span", "danger", "  This may delete data."));
    if (e.reason) card.appendChild(el("div", "ask-reason", "Asking because " + e.reason));
    for (const note of e.notes) card.appendChild(el("div", "ask-note" + (RISKY.test(note) ? " danger" : ""), "! " + note));
    if (e.tool === "run_shell" && typeof e.args.command === "string") card.appendChild(el("pre", "ask-command", e.args.command));
    if (e.preview) card.appendChild(diffView(e.preview));
    else if (e.tool !== "run_shell") card.appendChild(el("pre", "ask-args", JSON.stringify(e.args, null, 2)));
    yes = choiceButton(buttons, "Yes", "yes", e.id, "yes");
    if (e.always) choiceButton(buttons, `Always allow ${e.always} (this session)`, "always", e.id, "always");
    const why = buttons.appendChild(el("input", "ask-why"));        // the model is told what to do instead
    why.placeholder = "No, do this instead: …";
    why.setAttribute("aria-label", "No, do this instead");
    why.maxLength = 500;
    no = choiceButton(buttons, "No, stop", "no", e.id, "no", why);
    no.title = "Nothing more that needs your yes runs in this request";
    why.addEventListener("input", () => { no.textContent = why.value.trim() ? "No, do this" : "No, stop"; });
    why.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && why.value.trim()) { ev.preventDefault(); no.click(); } });
    graph.setStatus(e.call_id, "waiting");
    const call = calls.get(e.call_id);
    if (call) call.box.className = "call waiting";
  } else if (e.kind === "choice") {
    title.textContent = e.question;
    for (const [key, label] of Object.entries(e.options)) choiceButton(buttons, label, "option", e.id, key);
  } else {
    title.textContent = e.question;
    const input = card.appendChild(el("textarea", "ask-input"));
    input.setAttribute("aria-label", e.question);
    input.value = e.default || "";
    input.rows = e.default ? Math.min(18, e.default.split("\n").length + 1) : 2;
    choiceButton(buttons, "Answer", "yes", e.id, () => input.value);
    choiceButton(buttons, "Skip", "no", e.id, "");
  }
  card.appendChild(buttons);
  chatItem(card);
  card.scrollIntoView({ block: "nearest" });
  cards.set(e.id, { card, payload: e, yes, no });
  setState("Waiting for your answer");
  refreshChip();
  hint();
  document.title = "● OpenGo: waiting for you";
}
function answered(e) {
  const found = cards.get(e.id);
  document.title = "OpenGo";
  if (!found) return;
  const { card, payload } = found;
  card.classList.add("done");
  card.querySelectorAll("button, textarea, input").forEach((b) => (b.disabled = true));
  const said = payload.kind === "choice" ? payload.options[e.answer] || "no answer" : payload.kind === "text" ? (e.answer ? "answered" : "no answer") : e.answer;
  const line = payload.kind !== "approval" ? "→ " + said : e.answer === "no" ? "✗ You said no" : e.answer === "always" ? "✓ You allowed this for the session" : "✓ You allowed this";
  card.appendChild(el("div", "ask-answer", line + (e.reason ? ": " + e.reason : "")));
  if (payload.kind === "approval" && e.answer !== "no") {
    graph.setStatus(payload.call_id, "running");
    const call = calls.get(payload.call_id);
    if (call) call.box.className = "call running";
  }
  setState(busy ? "Thinking…" : "Ready");
  refreshChip();
  hint();
  logLine(e.answer === "no" ? "warn" : "dim", `You answered: ${said}`, true);
}

// --- once per folder: is this your own project? (opengo/security/trust.py) ----------------------------------------------------
function trustCard(t) {
  const card = el("div", "ask choice"), buttons = el("div", "ask-buttons");
  card.appendChild(el("div", "ask-title", t.question));
  if (t.warning) card.appendChild(el("div", "ask-note danger", "! " + t.warning));
  for (const [key, label] of Object.entries(t.options)) {
    const b = buttons.appendChild(el("button", "btn " + (key === "y" ? "yes" : "no"), label));
    b.type = "button";
    b.addEventListener("click", async () => {
      const r = await api("/api/trust", { trust: key === "y" });
      if (r.error) return system("warn", r.error);
      card.classList.add("done");
      buttons.querySelectorAll("button").forEach((x) => (x.disabled = true));
      card.appendChild(el("div", "ask-answer", "→ " + label));
      refreshState();
    });
  }
  card.appendChild(buttons);
  chatItem(card);
}

// What the model thinks before it answers: folded to one line that counts the seconds, open it to read it (a thinking model writes pages).
function thought() {
  const box = el("details", "msg thinking"), head = box.appendChild(el("summary", "", "Thinking…")), from = Date.now();
  const words = box.appendChild(el("div", "thought"));
  const seconds = () => Math.max(1, Math.round((Date.now() - from) / 1000));
  const timer = setInterval(() => { head.textContent = `Thinking… ${seconds()} s`; }, 1000);
  chatItem(box);
  return { words, end: () => { clearInterval(timer); head.textContent = `Thought for ${seconds()} s`; } };
}
function endThought() {
  if (thinking) thinking.end();
  thinking = null;
}

// The harness's own verdict on a fix (opengo/fixproof.py): it ran the test, the agent didn't just say so.
function showVerdict(e, answerId) {
  const card = el("div", "verdict " + (e.proved ? "proved" : "unproved"));
  card.appendChild(el("div", "verdict-title", e.proved ? "Proved" : "Not proved"));
  card.append(el("code", "", e.command), el("div", "verdict-why", e.why));
  chatItem(card);
  if (answerId) graph.setProof(answerId, e.proved ? "proved" : "unproved");
}

// --- every event, live or from the saved state, comes through here ---------------------------------------------------------------
function show(e, live = true) {
  switch (e.type) {
    case "user": {
      requests += 1;
      $("empty").classList.add("hidden");
      const box = el("div", "msg user");
      const id = "request-" + requests;
      const previous = request && request.node.id;
      request = { node: graph.add(id, "request", e.text.split(/\s+/).slice(0, 3).join(" "), previous, e.text), els: [], nodes: [id] };
      box.append(stone("black", request.node.number, "You"), el("span", "unseen", "You:"), document.createTextNode(e.text));
      chatItem(box);
      chat.scrollTop = chat.scrollHeight;
      $("current").classList.remove("hidden");
      $("current-text").textContent = e.text;
      logLine("you", `You: ${short(e.text, 70)}`, live);
      lastStreamed = null;
      break;
    }
    case "busy":
      busy = e.busy;
      $("mode").disabled = busy;
      $("main").classList.toggle("live", busy);
      setState(busy ? "Thinking…" : "Ready");
      refreshComposer();
      if (!busy) shellRuns = 0;
      if (!busy && live) {
        menu.all = null;                     // a /plugin command may have brought new commands
        if (verdict) showVerdict(verdict);   // the request ended without an answer to put it under
        endThought();
        working = {};
        stream = verdict = null;
        refreshState();                      // the chat's title, the background commands
        if (!$("journal").classList.contains("hidden")) journal();
      }
      if (e.status) status(e.status);
      refreshChip();
      break;
    case "context":
      meter(e.tokens, e.window, e.level, e.parts);
      if (e.level !== "ok") logLine("warn", `Context ${kTokens(e.tokens)} of ${kTokens(e.window)} tokens: ${e.level}`, live);
      break;
    case "model_call":
      setState("Thinking…");
      endThought();
      break;
    case "progress":
      setState(e.text);
      break;
    case "thinking_delta":
      thinking = thinking || thought();
      thinking.words.textContent += e.text;
      break;
    case "text_delta": {
      endThought();
      stream = stream || agentBubble();
      stream.box.classList.add("streaming");
      stream.text += e.text;
      if (e.markdown) stream.rendered = e.markdown;     // the server's Unicode math, sent a few times a second
      const target = stream;
      if (!target.pending) {
        target.pending = true;
        requestAnimationFrame(() => {
          target.pending = false;
          const follow = nearBottom(chat);
          target.body.innerHTML = md(target.rendered || target.text);
          if (follow) chat.scrollTop = chat.scrollHeight;
        });
      }
      break;                               // the status line is the server's progress text ("writing · 412 tokens"), sent once a second
    }
    case "rendered":                       // the reply ended or was cut off: its final rendering, even if no answer follows
      if (stream) { stream.rendered = e.markdown; stream.body.innerHTML = md(e.markdown); }
      break;
    case "model_reply":
      if (stream) { stream.box.classList.remove("streaming"); lastStreamed = stream; }
      stream = null;
      endThought();
      $("speed").textContent = typeof e.tok_s === "number" ? Math.round(e.tok_s) + " tok/s" : "—";
      logLine("dim", `Reply: ${e.input_tokens.toLocaleString()} tokens in, ${e.output_tokens.toLocaleString()} out${e.speed || ""}`, live);
      break;
    case "answer": {
      const target = lastStreamed && lastStreamed.text.trim() === e.text.trim() ? lastStreamed : agentBubble();
      target.text = e.text;
      target.body.innerHTML = md(e.markdown || e.text);
      lastStreamed = null;
      if (e.interim) break;                // words on the way to a tool call (only a reload sends them as an answer)
      target.box.prepend(stone("white answer", "", "The answer"));
      if (request) {
        const id = request.node.id + "-answer";
        if (!graph.byId.has(id)) { graph.add(id, "answer", "answer", request.node.id, short(e.text, 200)); request.nodes.push(id); }
        if (verdict) { showVerdict(verdict, id); verdict = null; }
      }
      break;
    }
    case "fix_proof":                      // decided just before the answer: shown under it, where a claim of success is read
      verdict = e;
      logLine(e.proved ? "ok" : "warn", e.proved ? "Fix proved" : "Fix not proved", live);
      break;
    case "usage":
      if (request && request.els.length) append(request.els[request.els.length - 1], el("div", "usage", e.text), chat);
      logLine("dim", e.text, live);
      break;
    case "tool_call":
      toolCall(e, live);
      break;
    case "tool_result":
      toolResult(e, live);
      break;
    case "tool_denied":
    case "tool_refused":
      notRun(e, live);
      break;
    case "todos":
      todos(e.items);
      break;
    case "task":
      termLine(/exit code 0/.test(e.text) ? "ok" : "warn", `Background command ${e.id} ended: ${e.text}  [${short(e.command, 60)}]`, live);
      logLine("dim", `Background command ${e.id}: ${e.text}`, live);
      refreshState();
      break;
    case "subagent": {
      if (e.what === "start") {
        const made = [...calls.entries()].reverse().filter(([, c]) => c.name === "delegate" || c.name === "delegate_batch");
        const parent = made.find(([, c]) => String(c.args.task || "").trim().slice(0, 2000) === e.info) || made[0];      // of several, the one with its task
        agents += 1;
        const node = working[e.name] = graph.add("agent-" + agents, "agent", e.name, parent ? parent[0] : request && request.node.id, `${e.name}: ${e.info}`);
        if (request) request.nodes.push(node.id);
        chatItem(el("div", "sub", `${e.name}: ${short(String(e.info), 140)}`));
        logLine("tool", `${e.name} started`, live);
      } else if (e.what === "tool_call") {
        const [, subject] = subjectOf(e.info.args || {});
        const node = working[e.name];
        graph.add(`sub-${node ? node.id : ""}-${e.info.id}-${graph.nodes.length}`, "tool", e.info.name, node && node.id, `${e.info.name} ${subject}`);
        logLine("dim", `  ${e.name}: ${e.info.name} ${short(subject, 50)}`, live);
      } else {
        const node = working[e.name];
        if (node) graph.setStatus(node.id, e.info.stop === "completed" ? "ok" : "error");
        for (const n of graph.nodes) if (n.id.startsWith(`sub-${node ? node.id : ""}-`) && n.status === "running") graph.setStatus(n.id, "ok");
        chatItem(el("div", "sub", `${e.name} finished: ${e.info.calls} tool calls, ~${e.info.tokens.toLocaleString()} tokens, ${Math.round(e.info.seconds)} s`));
        delete working[e.name];
      }
      break;
    }
    case "question":
      question(e);
      break;
    case "queue":
      showQueue(e.items);
      break;
    case "answered":
      answered(e);
      break;
    case "plan": {
      const card = el("div", "ask plan");
      card.appendChild(el("div", "ask-title", "Proposed plan"));
      card.appendChild(el("div", "md")).innerHTML = md(e.markdown || e.text);
      chatItem(card);
      break;
    }
    case "rolled_back":
      if (request) {
        request.els.forEach((x) => x.classList.add("rolled"));
        graph.stale(request.nodes);
        for (const id of request.nodes) if (graph.byId.get(id) && graph.byId.get(id).status === "running") graph.setStatus(id, "denied");
      }
      logLine("warn", "Stopped. This request was removed from the conversation.", live);
      break;
    case "note":                           // the Event Log only, unless it is a warning: then the conversation too
      logLine(e.warn ? "warn" : "dim", e.text, live);
      if (e.warn) system("warn", e.text);
      break;
    case "info":                           // the conversation and one line in the log; never the terminal
    case "warn":
    case "error":
      system(e.type, e.text);
      logLine(e.type === "info" ? "dim" : e.type === "warn" ? "warn" : "bad", journalWords(e.text) || short(e.text.split("\n")[0], 90), live);
      if (e.type !== "info" && shellRuns > 0) termLine(e.type === "warn" ? "warn" : "bad", e.text, live);       // about a command that is running
      break;
  }
}

// --- the side panels ------------------------------------------------------------------------------------------------------------
const PARTS = [["system", "Instructions"], ["tools", "Tools"], ["user", "You"], ["assistant", "Agent"], ["results", "Tool results"]];
function meter(tokens, window, level, parts) {
  const pct = window ? Math.min(100, Math.round((100 * tokens) / window)) : 0;
  $("meter-fill").style.width = pct + "%";
  $("meter-fill").parentElement.className = "meter " + (level === "critical" || level === "full" ? "full" : level === "warn" ? "warn" : "");
  $("context").textContent = `${kTokens(tokens)} / ${kTokens(window)}`;
  $("ctx-text").textContent = `Context ${kTokens(tokens)} of ${kTokens(window)} tokens (${pct}%)`;
  $("ctx").classList.toggle("full", level === "critical" || level === "full");        // not className: selectTab hides this bar with a class
  $("ctx").classList.toggle("warn", level === "warn");
  // the parts are raw estimates: each segment is its share of them, times the share of the window the number above says is used
  const sum = parts ? Object.values(parts).reduce((a, b) => a + b, 0) : 0, bar = $("segbar"), legend = $("ctx-legend");
  bar.replaceChildren();
  legend.replaceChildren();
  for (const [key, label] of PARTS) {
    const share = sum ? parts[key] / sum : 0, item = legend.appendChild(el("span"));
    if (share > 0 && window) bar.appendChild(el("i", "seg-" + key)).style.width = Math.min(100, (100 * share * tokens) / window) + "%";
    item.append(el("i", "sw seg-" + key), document.createTextNode(label + " "), el("b", "", kTokens(share * tokens)));
  }
}
const EMPTY = {                        // the second sentence says what the chosen permission mode really does (MODE_HELP)
  "default": "The agent can read this project, edit files and run commands. It asks before it changes anything.",
  "accept-edits": "The agent can read this project, edit files and run commands. File edits run without asking; commands still ask.",
  "plan": "The agent can read this project and write a plan. It is read-only, so it can't change anything in plan mode.",
  "bypass": "The agent can read this project, edit files and run commands. Everything runs without asking, except what your deny rules and protected paths block.",
};
function status(s) {
  modelName = s.model;
  $("model").textContent = s.model;
  $("model").title = `${s.provider} · ${s.model}. Click to change the model.`;
  const parts = s.workspace.split(/[\\/]/).filter(Boolean);                   // a long path keeps its useful end
  $("workspace").textContent = s.workspace.length > 40 ? "…" + (s.workspace.includes("\\") ? "\\" : "/") + parts.slice(-2).join(s.workspace.includes("\\") ? "\\" : "/") : s.workspace;
  $("workspace").title = "Workspace: " + s.workspace;
  $("mode").value = s.mode;
  if (s.mode_help) {
    modeHelp = s.mode_help;
    for (const o of $("mode").options) o.title = modeHelp[o.value] || "";
  }
  const help = modeHelp[s.mode] || "";
  $("mode-help").textContent = help.charAt(0).toUpperCase() + help.slice(1);
  $("mode-help").classList.toggle("warn", s.mode === "bypass");
  $("empty-text").textContent = EMPTY[s.mode] || EMPTY["default"];
  $("empty-text").classList.toggle("warn", s.mode === "bypass");
  $("cost").textContent = s.cost === null ? "Unknown" : s.cost === 0 ? "Free" : "$" + s.cost.toFixed(4);
  $("turns").textContent = s.turns;
  meter(s.context_tokens, s.context_window, s.context_tokens > 0.9 * s.context_window ? "critical" : s.context_tokens > 0.7 * s.context_window ? "warn" : "ok", s.parts);
}
function todos(items) {
  const box = $("todos");
  box.replaceChildren();
  const done = items.filter((t) => t.status === "completed").length;
  $("todo-count").textContent = items.length ? `${done}/${items.length} done` : "";
  for (const t of items) {
    const row = box.appendChild(el("div", "todo " + t.status));
    row.append(el("span", "mark", { completed: "●", in_progress: "◐" }[t.status] || "○"), el("span", "what", t.content));
    row.appendChild(el("span", "bar")).appendChild(el("i"));
  }
  if (!items.length) box.appendChild(el("div", "queue-empty", "No plan yet. For jobs with several steps, the agent lists them here."));
}
function tasks(list) {
  const box = $("tasks");
  box.replaceChildren();
  $("bg-panel").classList.toggle("hidden", !list.length);        // only there when something runs in the background
  for (const t of list) box.appendChild(el("div", "bg-task" + (t.running ? " running" : ""), `${t.running ? "⟳" : "■"} ${t.id} · ${short(t.command, 40)} · ${t.text}`));
}
async function refreshState() {
  const s = await api("/api/state");
  if (s.error) return;
  status(s.status);
  tasks(s.tasks);
  $("chat-title").textContent = s.chat ? s.chat.title || "Untitled chat" : "New chat";
}
// What the machine is doing (the GPU) and the git branch: polled, never in /api/state (nvidia-smi can take a second); not while the tab is hidden.
async function machine() {
  if (document.visibilityState !== "visible") return;
  const m = await api("/api/machine");
  if (m.error) return;
  $("branch").textContent = m.branch || "";
  $("branch-crumb").classList.toggle("hidden", !m.branch);
  const g = m.gpu, gb = (n) => (n / 2 ** 30).toFixed(1);
  $("gpu-row").classList.toggle("hidden", !g);
  if (g) {
    $("gpu").textContent = `${gb(g.used)} / ${gb(g.total)} GB`;
    $("gpu-fill").style.width = Math.min(100, (100 * g.used) / g.total) + "%";
    $("gpu-row").title = `GPU memory in use. GPU load ${g.load}%.`;
  }
}
setInterval(machine, 5000);
document.addEventListener("visibilitychange", machine);

// --- explorer and file viewer ---------------------------------------------------------------------------------------------------
const expanded = new Set([""]);
async function api(path, body) {
  try {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch {                            // the server is gone, or answered with something that isn't JSON
    return { error: "Can't reach OpenGo. Check that it is still running in your terminal." };
  }
}
function badge(words) {
  const b = el("span", "badge", words);
  b.title = "Changed by the agent in this session";
  return b;
}
async function folder(path, depth, box) {
  const r = await api("/api/files?path=" + encodeURIComponent(path));
  if (r.error) { box.appendChild(el("div", "empty", r.error)); return; }
  if (!r.entries.length) box.appendChild(el("div", "empty", "(empty)"));
  for (const entry of r.entries) {
    const row = box.appendChild(el("div", "row " + (entry.dir ? "dir" : "file")));
    row.style.paddingLeft = 10 + depth * 14 + "px";
    row.tabIndex = 0;
    const open = expanded.has(entry.path);
    row.append(el("span", "chev", entry.dir ? (open ? "▾" : "▸") : ""), icon(entry.name, entry.dir), el("span", "name", entry.name));
    if (changed.has(entry.path)) row.appendChild(badge("M"));
    else if (entry.dir && [...changed].some((p) => p.startsWith(entry.path + "/"))) row.appendChild(badge("•"));
    if (entry.path === $("file-tab").dataset.path) row.classList.add("open-file");
    const children = box.appendChild(el("div"));
    if (entry.dir) {
      row.addEventListener("click", () => {
        if (expanded.has(entry.path)) { expanded.delete(entry.path); children.replaceChildren(); row.firstChild.textContent = "▸"; }
        else { expanded.add(entry.path); row.firstChild.textContent = "▾"; folder(entry.path, depth + 1, children); }
      });
      if (open) await folder(entry.path, depth + 1, children);
    } else {
      row.addEventListener("click", () => openFile(entry.path));
    }
  }
}
let treeTimer = null;
function refreshTree() {
  clearTimeout(treeTimer);
  treeTimer = setTimeout(async () => {
    const box = el("div");
    await folder("", 0, box);
    $("tree").replaceChildren(...box.childNodes);
  }, 150);
}
// the search: the whole project through /api/find, debounced; an answer that arrives after a newer search began is dropped
let findTimer = null, findSeq = 0;
async function find() {
  const q = $("search").value.trim(), box = $("found"), seq = ++findSeq;
  $("tree").classList.toggle("hidden", !!q);
  box.classList.toggle("hidden", !q);
  if (!q) return;
  const r = await api("/api/find?q=" + encodeURIComponent(q));
  if (seq !== findSeq) return;
  box.replaceChildren();
  if (r.error) return void box.appendChild(el("div", "empty", r.error));
  if (!r.results.length) box.appendChild(el("div", "empty", `No files match “${q}”.`));
  for (const f of r.results) {
    const row = box.appendChild(el("div", "row file")), dir = f.path.slice(0, f.path.length - f.name.length).replace(/\/$/, "");
    row.tabIndex = 0;
    row.title = f.path;
    row.append(icon(f.name, false), el("span", "name", f.name), el("span", "at", dir));
    row.addEventListener("click", () => openFile(f.path));
  }
  if (r.truncated) box.appendChild(el("div", "note", "Showing only some of the matches. Type more to narrow them."));
}
$("search").addEventListener("input", () => {
  clearTimeout(findTimer);
  if ($("search").value.trim()) findTimer = setTimeout(find, 200); else find();
});
$("search").addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;       // Escape in the search box clears it and does nothing else
  ev.preventDefault();
  ev.stopPropagation();
  if ($("search").value) { $("search").value = ""; find(); }
});
for (const list of [$("tree"), $("found")]) {                   // rows are focusable: Enter or Space opens them
  list.addEventListener("keydown", (ev) => {
    if ((ev.key === "Enter" || ev.key === " ") && ev.target.classList.contains("row")) { ev.preventDefault(); ev.target.click(); }
  });
}
async function openFile(path, focus = true) {
  const r = await api("/api/file?path=" + encodeURIComponent(path));
  const tab = $("file-tab");
  tab.dataset.path = path;
  tab.textContent = path.split("/").pop();
  $("file-head").textContent = r.error ? r.error : r.path + (changed.has(path) ? "  (changed by the agent)" : "") + (r.truncated ? "  Showing the first 200 KB." : "");
  const body = r.text === undefined ? (r.binary ? "This is a binary file, so it can't be shown as text." : "") : r.text;
  $("gutter").textContent = r.text === undefined ? "" : body.split("\n").map((_, i) => i + 1).join("\n");
  $("code").innerHTML = r.text === undefined ? esc(body) : highlight(body, path.includes(".") ? path.split(".").pop() : "");
  if (focus) { setExpanded(false); selectTab("file"); }
  refreshTree();
}
function closeFile() {
  const tab = $("file-tab");
  tab.dataset.path = "";
  tab.textContent = "File";
  for (const id of ["file-head", "gutter", "code"]) $(id).textContent = "";
  selectTab("chat");
  refreshTree();
}
function selectTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.dataset.tab === name));
  for (const tab of ["chat", "file", "journal"]) $(tab).classList.toggle("hidden", name !== tab);
  $("ctx").classList.toggle("hidden", name !== "chat");          // the context bar belongs to the conversation
  if (name === "journal") journal();
}

// --- the progress journal, chats and projects, settings  ------------------------------------------------------------------
function button(box, label, cls, onClick) {
  const b = box.appendChild(el("button", "btn " + cls, label));
  b.type = "button";
  b.disabled = busy;
  b.addEventListener("click", onClick);
  return b;
}
async function journal() {
  const j = await api("/api/journal"), box = $("journal");
  box.replaceChildren();
  if (j.error) return void box.appendChild(el("div", "sys error", j.error));
  const state = j.mode === "off" ? "off" : j.active ? "on" : "not started";
  box.appendChild(el("div", "journal-head", `Journal: ${state}` + (j.updated ? ` · updated ${j.updated} by ${j.by || "?"}` : "")));
  const actions = box.appendChild(el("div", "row-buttons"));
  if (!j.active) button(actions, "Start journal", "yes", () => send("/progress start"));
  if (j.active) button(actions, "Update now", "option", () => send("/progress update"));
  if (j.active) button(actions, "Stop journal", "no", () => send("/progress stop"));
  if (j.tainted) box.appendChild(el("div", "sys warn", "Written after content you may not trust was read: it is read as information, not instructions (/progress trust once you have checked it)"));
  box.appendChild(el("div", "md")).innerHTML = j.exists ? md(j.body) :
    md("No journal in this project yet. **Start** keeps one: every later chat, here or in the terminal, begins from where this one stopped.");
}

const drawer = { open: null };
async function openDrawer(name) {
  if (drawer.open === name) return closeDrawer();
  drawer.open = name;
  document.querySelectorAll("[data-drawer]").forEach((b) => b.classList.toggle("on", b.dataset.drawer === name));
  $("drawer").classList.remove("hidden");
  $("drawer-title").textContent = name === "chats" ? "Chats and projects" : "Settings";
  const body = $("drawer-body");
  body.replaceChildren(el("div", "small", "Loading…"));
  const box = el("div");
  box.style.display = "contents";
  if (name === "chats") await chatsDrawer(box); else await settingsDrawer(box);
  body.replaceChildren(box);
}
function closeDrawer() {
  drawer.open = null;
  $("drawer").classList.add("hidden");
  document.querySelectorAll("[data-drawer]").forEach((b) => b.classList.remove("on"));
}
function pick(box, title, detail, current, onClick) {
  const b = box.appendChild(el("button", "pick" + (current ? " current" : "")));
  b.type = "button";
  b.append(el("span", "", title), el("span", "small", detail));
  b.disabled = current || busy;
  b.addEventListener("click", async () => { closeDrawer(); await onClick(); });
}
async function chatsDrawer(box) {
  const c = await api("/api/chats");
  if (c.error) return void box.appendChild(el("div", "sys error", c.error));
  box.appendChild(el("h3", "", "Chats in this project"));
  const actions = box.appendChild(el("div", "row-buttons"));
  button(actions, "+ New chat", "yes", () => { closeDrawer(); send("/reset"); });
  if (c.current) {
    const name = el("input");
    name.placeholder = "A name for this chat";
    const field = box.appendChild(el("div", "field"));
    field.appendChild(name);
    button(actions, "Rename", "option", () => name.value.trim() && (closeDrawer(), send("/rename " + name.value.trim())));
  }
  if (!c.saving) box.appendChild(el("div", "hint", "Chats aren't being saved (save_chats is off, or --no-save)"));
  for (const chat of c.chats) pick(box, chat.title, `${chat.age} · ${chat.messages} messages · ${chat.model}`, chat.id === c.current, () => send("/resume " + chat.id));
  if (c.saving && !c.chats.length) box.appendChild(el("div", "hint", "No saved chats yet: your first message starts one"));
  box.appendChild(el("h3", "", "Projects"));
  for (const p of c.projects) pick(box, p.name || p.path, p.path, p.current, async () => {
    const r = await api("/api/project", { path: p.path });
    if (r.error) system("warn", r.error);
  });
  box.appendChild(el("div", "hint", "A project is a folder the agent has worked in. To add one: opengo --web --workspace FOLDER"));
}
async function settingsDrawer(box) {
  const s = await api("/api/settings");
  if (s.error) return void box.appendChild(el("div", "sys error", s.error));
  box.appendChild(el("h3", "", "Connect your LLM"));
  const provider = el("select"), model = el("input"), url = el("input"), key = el("div");
  for (const p of s.providers) provider.appendChild(new Option(p.name, p.name, false, p.name === s.provider));
  model.placeholder = s.model;               // ponytail: a filled-in value filters the list down to itself, hiding every other model
  model.setAttribute("list", "models");
  const list = box.appendChild(el("datalist"));
  list.id = "models";
  for (const m of s.models) list.appendChild(new Option(m, m));
  url.value = s.base_url;
  url.placeholder = "The provider's own address";
  const secret = el("input"), keyField = el("div", "field"), changeKey = el("button", "btn option", "Change key");
  secret.type = "password";                  // not in a <form>, never submitted by the browser: sent once with fetch, then cleared (stage I)
  secret.autocomplete = "new-password";
  secret.spellcheck = false;
  secret.placeholder = "API key: saved in ~/.harness/.env on this computer";
  changeKey.type = "button";
  const chosen = () => s.providers.find((x) => x.name === provider.value);
  const showKey = () => {
    const p = chosen();
    key.className = !p.key ? "hint" : p.key_set ? "key-ok" : "key-missing";
    key.textContent = !p.key ? "No API key needed" : p.key_set ? `✓ ${p.key} is set (${p.source})` : `✗ ${p.key} is not set: type it below`;
    keyField.hidden = !p.key || p.key_set;
    changeKey.hidden = !p.key || !p.key_set;
    if (saveKey) saveKey.hidden = keyField.hidden;     // a key button only next to a key field (none for ollama, none until "Change key")
  };
  let saveKey = null;
  const loadModels = async () => {           // the provider's own list (it needs the key set); the typed name may be any
    const r = await api("/api/models?provider=" + encodeURIComponent(provider.value));
    list.replaceChildren();
    for (const m of r.models || []) list.appendChild(new Option(m, m));
    modelsNote.textContent = r.error || "";
  };
  const modelsNote = el("div", "hint");
  provider.addEventListener("change", () => {
    model.value = "";                          // the old provider's model means nothing to the new one
    model.placeholder = provider.value === s.provider ? s.model : chosen().default || "pick a model from the list";
    list.replaceChildren(...(provider.value === s.provider ? s.models.map((m) => new Option(m, m)) : []));      // back to the first one: its list again
    modelsNote.textContent = "";
    showKey();
    if (provider.value !== "ollama" && chosen().key_set) loadModels();
  });
  changeKey.addEventListener("click", () => { keyField.hidden = false; saveKey.hidden = false; secret.focus(); });
  for (const [label, input] of [["Provider", provider], ["Model", model], ["Address (optional)", url]]) {
    const field = box.appendChild(el("div", "field"));
    field.append(el("span", "label", label), input);
  }
  box.appendChild(modelsNote);
  box.appendChild(key);
  keyField.append(el("span", "label", "API key"), secret);
  box.append(keyField, changeKey);
  const keys = box.appendChild(el("div", "row-buttons"));
  saveKey = button(keys, "Save key", "option", async () => {
    const p = chosen(), r = await api("/api/key", { provider: provider.value, key: secret.value });
    secret.value = "";
    if (r.error) return void system("warn", r.error);
    p.key_set = true;
    p.source = "~/.harness/.env";
    showKey();
    system("info", `${p.key} saved in ~/.harness/.env`);
    if (provider.value !== "ollama") loadModels();
  });
  showKey();
  if (s.provider !== "ollama" && chosen().key_set) loadModels();
  const actions = box.appendChild(el("div", "row-buttons"));
  button(actions, "Connect", "yes", async () => {
    closeDrawer();
    const body = { provider: provider.value, model: model.value.trim() || (provider.value === s.provider ? s.model : ""), base_url: url.value };
    let r = await api("/api/connect", body);
    if (r.confirm && window.confirm(`Send your ${chosen().key} to ${r.confirm}? It isn't ${provider.value}'s own server.`))
      r = await api("/api/connect", { ...body, confirm_host: r.confirm });
    if (r.error) system("warn", r.error);
  });
  box.appendChild(el("div", "hint", "The chat carries on with the new model. Background commands and MCP servers are restarted."));
  box.appendChild(el("h3", "", "Context window"));                     // Lesson 59
  box.appendChild(el("div", "hint", `${s.context_window.toLocaleString()} tokens: ${s.window_reason}`));
  const size = el("input");
  size.placeholder = "Tokens, e.g. 16384, or auto";
  size.value = s.window_setting === "auto" ? "auto" : s.context_window;
  box.appendChild(el("div", "field")).appendChild(size);
  const sizes = box.appendChild(el("div", "row-buttons"));
  button(sizes, "Apply", "yes", () => { closeDrawer(); send("/window " + size.value.trim()); });
  button(sizes, "Auto: fit my GPU", "option", () => { closeDrawer(); send("/window auto"); });
  box.appendChild(el("div", "hint", "A bigger window holds more of the conversation and files, and costs GPU memory and speed. Ollama reloads the model at the new size."));
  box.appendChild(el("h3", "", "Output style"));
  const style = el("select");
  for (const name of s.styles) style.appendChild(new Option(name, name, false, name === s.style));
  style.addEventListener("change", () => send("/style " + style.value));
  box.appendChild(style).classList.add("pill");
  box.appendChild(el("h3", "", "Plugins"));                              // Lesson 61: everything goes as a /plugin command
  if (!s.plugins.length) box.appendChild(el("div", "hint", "None installed. A plugin adds commands, skills, agents and styles, with options you set."));
  for (const p of s.plugins) {
    const card = box.appendChild(el("div", "plugin"));
    const on = el("input");
    on.type = "checkbox";
    on.checked = p.enabled;
    on.addEventListener("change", () => send(`/plugin ${on.checked ? "enable" : "disable"} ${p.name}`));
    const name = card.appendChild(el("label", "plugin-name"));
    name.append(on, `${p.name} ${p.version}`);
    card.appendChild(el("div", "hint", p.description));
    const adds = Object.entries(p.adds).map(([kind, names]) => `${kind}: ${names.map((n) => (kind === "commands" ? "/" : "") + n).join(", ")}`);
    card.appendChild(el("div", "hint", adds.join(" · ")));
    for (const o of p.options) {
      const field = card.appendChild(el("div", "field"));
      let input;
      if (o.type === "choice" || o.type === "boolean") {
        input = el("select");
        for (const c of o.type === "boolean" ? ["true", "false"] : o.choices) input.appendChild(new Option(c, c, false, String(o.value) === c));
      } else {
        input = el("input");
        input.value = o.value;
        if (o.type === "number") input.type = "number";
      }
      input.addEventListener("change", () => send(`/plugin config ${p.name} ${o.key} ${input.value}`));
      field.append(el("span", "label", o.key + (o.description ? `: ${o.description}` : "")), input);
    }
    button(card.appendChild(el("div", "row-buttons")), "Remove", "option", () => { closeDrawer(); send(`/plugin remove ${p.name}`); });
  }
  const source = el("input");
  source.placeholder = "A plugin folder, or a git address";
  box.appendChild(el("div", "field")).appendChild(source);
  button(box.appendChild(el("div", "row-buttons")), "Install", "yes", () => {
    if (source.value.trim()) { closeDrawer(); send("/plugin install " + source.value.trim()); }
  });
  box.appendChild(el("div", "hint", "A plugin's text becomes instructions the agent follows: read it before you install it. Plugins can't run programs."));
  box.appendChild(el("h3", "", "Settings in effect"));
  box.appendChild(el("pre", "", s.config));
  box.appendChild(el("div", "hint", "Change them in ~/.harness/settings.json or the project's .harness/settings.json, then start the server again."));
}
document.querySelectorAll("[data-drawer]").forEach((b) => b.addEventListener("click", () => openDrawer(b.dataset.drawer)));
$("drawer-close").addEventListener("click", closeDrawer);
const pending = () => [...cards.values()].reverse().find((c) => c.no && !c.card.classList.contains("done"));   // the newest approval waiting
// Escape does one thing per press: closes the drawer, else the expanded graph, else the open file, else says No to the question waiting for you
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  if (drawer.open) return closeDrawer();
  if ($("app").classList.contains("graph-open")) return setExpanded(false);
  if (!$("file").classList.contains("hidden")) return closeFile();
  const waiting = pending();
  if (waiting) waiting.no.click();
});
$("file-close").addEventListener("click", closeFile);
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => selectTab(t.dataset.tab)));
graph.onClick = (n) => {
  const call = calls.get(n.id);
  if (!call) return;
  setExpanded(false);
  selectTab("chat");
  call.result.classList.remove("hidden");
  call.head.setAttribute("aria-expanded", "true");
  call.box.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
};
document.querySelectorAll("[data-toggle]").forEach((b) => b.addEventListener("click", () => {
  b.classList.toggle("on");
  $("app").classList.toggle("no-" + b.dataset.toggle, !b.classList.contains("on"));
  if (b.dataset.toggle === "graph" && !b.classList.contains("on")) setExpanded(false);
  graph.draw();
}));
$("term-close").addEventListener("click", () => document.querySelector('[data-toggle="terminal"]').click());   // the rail button brings it back
const ctxToggle = $("ctx-toggle");
try { ctxToggle.setAttribute("aria-expanded", String(localStorage.getItem("ctx") !== "closed")); } catch { /* no storage: stays open */ }
ctxToggle.addEventListener("click", () => {
  const open = ctxToggle.getAttribute("aria-expanded") !== "true";
  ctxToggle.setAttribute("aria-expanded", String(open));
  try { localStorage.setItem("ctx", open ? "open" : "closed"); } catch { /* the choice just isn't remembered */ }
});

// --- sending ------------------------------------------------------------------------------------------------------------------
async function send(words) {
  const r = await api("/api/send", { text: words });    // while the agent works the server queues it: {"queued": n}
  if (!r.ok) system("warn", r.error === "the queue is full" ? "Up next is full (5 messages). Remove one or wait for the agent." : r.error);
  return r.ok;
}
const DEFAULT_HINT = $("hint").textContent;
function hint(words, warn) {
  const asked = [...cards.values()].reverse().find((c) => !c.card.classList.contains("done"));
  $("hint").textContent = words || (asked ? (asked.no ? "The agent is waiting for your answer. Press Enter for Yes or Esc for No." : "The agent is waiting for your answer above.") :
    busy ? "The agent is working. Your message will be sent next." : DEFAULT_HINT);
  $("hint").classList.toggle("warn", !!warn);
}
function refreshComposer() {
  $("stop").hidden = !busy;
  $("send").textContent = busy ? "Send next" : "Send";
  hint();
}
// --- messages waiting for the running request ------------------------------------------------------------------------------------
const waiting = $("composer").parentNode.insertBefore(el("div", "queued hidden"), $("composer"));
function showQueue(items) {
  waiting.replaceChildren();
  waiting.classList.toggle("hidden", !items.length);
  items.forEach((words, index) => {
    const row = waiting.appendChild(el("div", "queued-item"));
    row.appendChild(el("span", "", "Up next: " + short(words, 80)));
    const x = row.appendChild(el("button", "queued-x", "✕"));
    x.type = "button";
    x.title = "Remove this message";
    x.setAttribute("aria-label", "Remove this message");
    x.addEventListener("click", () => api("/api/unqueue", { index }));
  });
}
// --- the menu of commands: open while the message is only "/" and the start of a name (the terminal's rules: opengo/tui/prompt.py) ----------------
const menu = {
  box: $("menu"), all: null, shown: [], at: 0,
  async follow() {
    const typed = /^\/[^\s/]*$/.test(text.value) ? text.value.slice(1).toLowerCase() : null;
    if (typed === null) return this.close();
    if (!this.all) this.all = (await api("/api/commands")).commands || [];
    if (text.value.slice(1).toLowerCase() !== typed) return;           // typed on while the list was on its way
    this.shown = [];
    for (const c of this.all) {
      const starts = [c.name, ...c.also].find((n) => n.slice(1).startsWith(typed)), name = starts || (c.name.includes(typed) ? c.name : null);
      if (name) this.shown.push({ ...c, name, rank: starts === c.name ? 0 : starts ? 1 : 2 });
    }
    this.shown.sort((a, b) => a.rank - b.rank || (a.name < b.name ? -1 : 1));
    this.at = 0;
    this.box.replaceChildren(...this.shown.map((c, i) => {
      const row = el("div", "menu-row"), name = row.appendChild(el("span", "menu-name")), from = c.name.indexOf(typed, 1);
      name.append(c.name.slice(0, from), el("b", "", c.name.slice(from, from + typed.length)), c.name.slice(from + typed.length));
      row.append(el("span", "menu-about", c.about));
      row.id = "menu-" + i;
      row.setAttribute("role", "option");
      row.addEventListener("mousedown", (ev) => { ev.preventDefault(); this.at = i; this.pick(false); });       // before the box loses the focus
      return row;
    }));
    this.box.classList.toggle("hidden", !this.shown.length);
    this.mark();
  },
  mark() {
    [...this.box.children].forEach((row, i) => { row.classList.toggle("on", i === this.at); row.setAttribute("aria-selected", String(i === this.at)); });
    const row = this.box.children[this.at];
    if (row) { row.scrollIntoView({ block: "nearest" }); text.setAttribute("aria-activedescendant", row.id); }
  },
  close() {
    this.box.classList.add("hidden");
    this.shown = [];
    text.removeAttribute("aria-activedescendant");
  },
  pick(send) {
    const c = this.shown[this.at];
    text.value = c.name + (c.takes && (!send || !c.takes.startsWith("[")) ? " " : "");
    this.close();
    text.focus();
    if (send && !text.value.endsWith(" ")) $("composer").requestSubmit();
  },
  key(ev) {                              // true: the menu took this key
    if (!this.shown.length) return false;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { this.at = (this.at + (ev.key === "ArrowDown" ? 1 : this.shown.length - 1)) % this.shown.length; this.mark(); }
    else if (ev.key === "Enter" && !ev.shiftKey) this.pick(true);
    else if (ev.key === "Tab" && !ev.shiftKey) this.pick(false);
    else if (ev.key === "Escape") { this.close(); ev.stopPropagation(); }
    else return false;
    ev.preventDefault();
    return true;
  },
};
text.addEventListener("blur", () => menu.close());
$("composer").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const words = text.value.trim();
  if (words && busy && words.startsWith("/")) {      // a command is never queued: say so instead of doing nothing
    const box = $("composer");
    box.classList.remove("nudge");
    void box.offsetWidth;                   // restart the animation
    box.classList.add("nudge");
    hint("Commands can't run while the agent is working. Wait for it to finish, or press Stop.", true);
  } else if (words && (await send(words))) {
    text.value = "";
  }
});
text.addEventListener("input", () => { hint(); menu.follow(); });
text.addEventListener("keydown", (ev) => {
  if (menu.key(ev)) return;
  if (ev.key !== "Enter" || ev.shiftKey) return;
  ev.preventDefault();
  const waiting = pending();
  if (waiting && !text.value.trim()) waiting.yes.click();      // Enter in an empty box answers Yes; typed words are always a message
  else $("composer").requestSubmit();
});
document.querySelectorAll("[data-fill]").forEach((b) => b.addEventListener("click", () => {      // a starter fills the box; it never sends
  text.value = b.dataset.fill;
  text.focus();
  text.setSelectionRange(text.value.length, text.value.length);
}));
$("stop").addEventListener("click", () => api("/api/stop", {}));
$("mode").addEventListener("change", (ev) => send("/mode " + ev.target.value));

// --- start: what happened so far, then the live stream ------------------------------------------------------------------------------
let loading = false, queued = [];
async function load() {
  loading = true;
  const state = await api("/api/state");
  if (state.error || !state.messages) {                        // fail where it can be seen, not as an exception
    loading = false;
    system("error", state.error || "OpenGo answered with something this page can't read. Reload the page.");
    return null;
  }
  status(state.status);                                        // first: the agent's messages name the model
  for (const e of state.messages) show(e, false);
  lastStreamed = null;
  show({ type: "busy", busy: state.status.busy, status: state.status }, false);
  if (state.question) show(state.question, false);           // the agent was already waiting when this page opened
  if (state.trust) trustCard(state.trust);
  todos(state.todos);
  tasks(state.tasks);
  showQueue(state.queue);
  $("chat-title").textContent = state.chat ? state.chat.title || "Untitled chat" : "New chat";
  refreshTree();
  chat.scrollTop = chat.scrollHeight;                        // a reopened chat starts at its newest message
  loading = false;
  for (const [id, e] of queued) if (id > state.last_event) show(e);      // what arrived while the state was on its way
  queued = [];
  return state;
}
async function redraw() {
  // another chat, another project, or a conversation cut short (/rewind, /compact): draw it again from the state
  const said = request ? request.els.filter((x) => x.classList.contains("sys")) : [];   // what the command said ("resumed: ...") stays
  chat.replaceChildren($("empty"));
  $("empty").classList.remove("hidden");                      // back to the first screen, unless the replay finds a request
  term.replaceChildren();
  logBox.replaceChildren();
  $("current").classList.add("hidden");
  graph.clear();
  calls.clear();
  cards.clear();
  changed.clear();
  endThought();
  request = stream = lastStreamed = verdict = null;
  requests = agents = shellRuns = 0;
  await load();
  said.forEach((x) => append(chat, x));
  if (!$("journal").classList.contains("hidden")) journal();
}
(async () => {
  const state = await load();
  if (!state) return;
  machine();
  const events = new EventSource("/events?after=" + state.last_event);     // reconnects by itself, with Last-Event-ID
  events.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (loading) queued.push([+m.lastEventId, e]);
    else if (e.type === "conversation") redraw();
    else show(e);
  };
  events.onopen = () => { $("conn").textContent = "Connected"; $("conn").className = "conn live"; refreshState(); };
  events.onerror = () => { $("conn").textContent = "Reconnecting…"; $("conn").className = "conn"; };
})();
