# The web UI

The same agent, in your browser: the same settings, tools, permissions, chats and slash commands as the terminal app,
with the answer streamed into a page.

## Starting it
```bash
opengo --web
```

The server starts on port 8765 (a free one, if another terminal already has 8765; the address printed is always the real one), prints an address and opens it in your browser:

```text
OpenGo in your browser: http://127.0.0.1:8765/?key=1Qe8...
(only this computer can open it; Ctrl+C here stops the server)
```

Every other flag works as in the terminal: `opengo --web --workspace ~/code/shop --model qwen3:8b`, `--mode plan`,
`--worktree fix-cart`, `--context-window 16384`.

| Flag | |
|---|---|
| `--web` | serve on port 8765, or on a free port when that is taken (`--web 8765` is the same) |
| `--web 9000` | another port; it is an error if it is taken. `--web 0` picks a free one |
| `--no-browser` | print the address, don't open a browser |

Stop the server with **Ctrl+C** in its terminal. The session ends as it does in the terminal: the progress journal is
updated if there is one, and background commands and MCP servers are stopped.

## The page
```text
  ○peng●  …\corner-shop / main / New chat                 Needs your answer   ● Connected
┌ rail ┬ Explorer ─────┬ Conversation | File | Journal ──┬ Control Center ──────┐
│  ▣   │ [Search files]│ Context 3.2k of 8.2k tokens (39%)│ Model   qwen3:4b-…   │
│  ✣   │ data/         │ ❷ Fix the cart total             │ Mode    [default ▾]  │
│  ▭   │ project/  M   │ ③ read_file  cart.py             ├ Plan ────────────────┤
│      │ recipes/      │ ④ edit_file  cart.py             │ Run Graph  Expand    │
│      │               │ ◎ …answer…                       │  ❶─◎─┬─┬─┬─┬─┬─┬─┐   │
│      │               │ Proved   python -m pytest -q     │  ❷─③─④─◎─┼─┼─┼─┼─┤   │
│      │               │ [ Ask the agent to build, fix …] │  ├─┼─┼─┼─┼─┼─┼─┼─┤   │
│      │               ├ Terminal ────────────────────────┤ Event Log            │
└──────┴───────────────┴──────────────────────────────────┴──────────────────────┘
```

The page is drawn as a game of Go. **You play black, the agent plays white**, and every step has a number: step 4 in the conversation is stone 4
on the board. The colour of wood always means *your move* (a question waiting for you, Send), blue that something is running, green and red
that it passed or failed.

- **Conversation**: your requests on black stones, the answers (Markdown: tables, code with highlighting, math as Unicode characters) on a white
  stone with a ring, and each tool call on a numbered white stone: the tool, what it was about, its size (or *failed*, or *not run*) and a
  chevron. The stone is ringed in blue while the call runs and in wood while it waits for you, red if it failed, and hollow if it
  didn't run. When a request fixed a bug, **Proved** or **Not proved** stands under the answer, with the test that says so
  ([proof that a fix works](terminal.md#proof-that-a-fix-works)). Click a call, or press Enter on it, to read the
  result. The message box is under the conversation and stays there whichever tab is open; the line under it lists the keys. A message
  you send while the agent works waits as **Up next** (up to 5; **✕** takes one back). A new chat starts with three starters
  (*Build a page*, *Fix a bug*, *Explain this project*) that fill the box without sending.
- **Context bar** (top of the conversation): how full the context window is, split into Instructions, Tools, You, Agent and Tool
  results. Click it to fold it away. It is hidden while a file or the journal is open.
- **File**: click a file in the explorer, or a path in a tool call, to read it here (the first 200 KB; secrets such as API
  keys are hidden, as in the agent's own results). Close it with the **×** at the top right of the file, or press **Esc**.
- **Explorer**: the workspace, as the agent's tools see it (`.git`, `node_modules` and the like left out). Files the
  agent changed in this session are marked **M**. **Search files…** looks through the whole project by name or path
  (every word you type must be in the path; files your `.gitignore` lists are not searched); **Esc** clears it.
- **Run Graph** (in the right column): the run as a Go board. Each request is a black stone at the left edge, starting a new row; its steps follow
  along the row, which turns back at the edge, so each stone touches the one before it. The answer has a ring, a sub-agent a triangle, and its
  own calls are small stones without numbers. A stone is red if the step failed, dashed if it didn't run, and the answer's stone turns green
  when the fix was proved; a request you stopped fades. Click a stone to see its result; hover over it for its name. A stone **never moves** once
  it is played, and the board grows downwards. **Follow** (the default) keeps the newest row in view; **Fit** shows the whole run. The mouse
  wheel zooms where you point, dragging pans, and either one leaves Follow until you click it again. **Expand** makes the board fill the
  middle of the page, with a name under every stone; **Close** or **Esc** brings it back.
- **Terminal**: the commands the agent ran and what they printed, and background commands that ended. The **✕** hides it; the
  rail button brings it back. Messages from the harness are in the conversation and the Event Log, not here.
- **Control Center**: the model (click it to open Settings), the permission mode (changing it runs `/mode`; the line under it says what
  the mode means), how full the context window is, the speed of the last reply, the GPU memory in use (when there is an NVIDIA GPU),
  the cost, the number of requests, and the current request with what the agent is doing now. **Plan**: the agent's todo list.
  **Background**: commands running in the background (only shown when there are some). **Event Log**: every step, with the time.
- The top bar shows the workspace, its git branch (when the folder is in a git repository) and the chat; the chat button opens the chats
  drawer. The status says *Ready*, *Working* or *Needs your answer*.
- The rail on the left hides or shows the explorer, the run graph and the terminal. On a narrow screen the panels stack, with
  the conversation first.

## Chats, projects and models
The two buttons at the bottom of the rail open drawers:

- **Chats and projects**: **+ New chat** starts a new conversation (the one you were in stays saved); click a saved chat to carry on with it;
  **Rename** names this one. Below, the **projects** you have used: click one to open it (its own chats, settings, memory and journal). A
  folder you haven't used before is opened from the command line: `opengo --web --workspace FOLDER`. The page can't open any other folder.
- **Settings**: **Connect your LLM** chooses the provider, the model (every provider's own list is offered once its key is set) and, if you need one, another server
  address. The conversation carries on with the new model. The drawer says whether the provider's key is set and where it comes from; if
  it isn't, an **API key** password field saves it in `~/.harness/.env` ([providers and keys](providers.md)). Background commands and MCP
  servers keep running. Below: the **context window** (its size and why; type a size
  and **Apply**, or **Auto: fit my GPU**: [a bigger window](context.md#a-bigger-window)), the output style, your **plugins** (a switch
  and a form for each one's options, and a box to install one: [plugins](plugins.md)), and every setting in effect with where
  it came from (edit them in the settings files, [configuration](configuration.md)).
- The **Journal** tab shows the project's [progress journal](journal.md): **Start** keeps one, **Update now** writes it, **Stop** stops
  reading and writing it (the file stays).

These are the terminal's commands underneath (`/reset`, `/resume`, `/rename`, `/style`, `/progress ...`): you can also type them. When the
conversation changes under the page (another chat, `/rewind`, `/compact`), every open tab draws it again.

## Using it
- Type **/** for the menu of commands, as in the terminal: type on to narrow it, ↑ ↓ and Enter, or click. What a thinking model thinks is one line,
  *Thought for 12 s*: click it to read the rest (a reload of the page drops it).
- Type a request and press **Enter** (Shift+Enter for a new line). Slash commands work as in the terminal: `/cost`,
  `/context`, `/mode plan`, `/model qwen3:8b`, `/undo` ... (`/bye` doesn't: close the tab).
- **Stop** (next to Send while the agent works; Send then says *Send next*) ends the request, as Esc does in the terminal: what the request added to
  the conversation is removed. A long command that is already running finishes first.
- One request at a time. You can open the page in several tabs: they all show the same session, and any of them can send.
- Reloading the page, or a dropped connection, loses nothing: the page loads the conversation and carries on from the last
  event it saw. The graph is redrawn from the conversation; only a sub-agent's own steps aren't (the conversation keeps its
  report, not its steps).
- Nothing in an answer runs in the page: HTML the model writes is shown as text, pictures are never loaded (the words
  *[image: ...]* stand in for them), and links open only `http` and `https` addresses, in a new tab. The page loads nothing
  from other sites.

### Approvals and questions
What runs without asking, what asks and what is refused are decided exactly as in the terminal
([permissions](permissions.md)). When a call asks, a card appears in the conversation:

```text
? edit_file wants to run
--- a/project/shop/cart.py
+++ b/project/shop/cart.py
@@ -13,5 +13,5 @@
-        return sum(price for _, price, qty in self.items)
+        return sum(price * qty for _, price, qty in self.items)
[ Yes ]  [ Always allow every edit_file call (this session) ]  [ No, do this instead: ____ ] [ No ]
```

- An edit shows its **diff** (new lines green, removed lines red); a command shows the **command**; other tools their arguments.
- When the permissions explain themselves, the card says why it asks and lists the risks they found (*deletes files*, *rewrites
  history* ...) in red, as the terminal does. A call that may destroy data says so.
- **Always allow** appears when the permissions can offer a rule: for a command, that exact command; for an edit tool, every call of
  it; for a web page, that site. It lasts until the server stops. For an edit tool it is left out once the chat has read
  content you may not trust ([untrusted content](untrusted-content.md)): a rule for a whole tool would let that content act without asking.
- **No, do this instead**: type what you want in the box and press Enter (or **No**): the agent is told *The user said: ...* in place of
  running the call, and carries on from your words. An empty box is a plain No.
- Keys: **Enter** is Yes in the empty message box; once you have typed something, Enter sends your message, **Esc** is No.
  Esc closes an open drawer, the expanded graph or file first, so a later press answers the question.
- The agent's own questions (`ask_user`) show their choices as buttons, or a box for a typed answer. Plan mode shows the proposed
  plan and asks *Go ahead with this plan?* The progress journal's offer is a question too.
- While the agent waits, the tab's title starts with ● and the waiting call pulses amber in the graph. The question waits as long
  as it takes; every open tab shows it, and the first answer counts.
- **Stop** while a question waits answers it *no* and stops the request.
- Pressing Enter while the agent works queues a request as **Up next**. A `/command` is never queued: the box shakes and the line under it says so.

## Who can open it
- The server listens on **127.0.0.1**: other computers on your network can't reach it.
- Every request needs the **key** in the printed address. The first visit swaps it for a cookie and removes it from the
  address bar, so it isn't left in your history or shared in a screenshot. A new server makes a new key.
- Requests that name another site in their `Host` header are refused. This stops a web page you visit from pointing a
  domain at 127.0.0.1 and talking to the server through it (DNS rebinding).
- Other sites open in your browser can't use it: the cookie is never sent with their requests, a request that says it comes
  from another site is refused, and so is anything that isn't JSON (what an HTML form sends). The page can't be put in a frame
  on another site (where a hidden *Yes* could be under your click), and it runs only its own scripts.
- `--web` opens your browser through a private file that redirects to the address, so the key isn't on the browser's command line,
  where other users of the computer could read it. The file is deleted when the server stops.

Anyone with the address (key included) can drive the agent and answer its questions, with your permissions, until the
server stops: don't paste it anywhere.

## Troubleshooting
| You see | Do |
|---|---|
| `error: can't listen on port 8765 ...` | another program (or another harness) uses the port: `--web 0`, or another number |
| *This page needs the key* | open the full address the server printed (it ends with `?key=...`) |
| the status says *reconnecting…* | the server stopped or restarted; start it again and open the new address |
| `wrong Host` | open `127.0.0.1` or `localhost` with the port, not another name |

See also: [the web API](../reference/web-api.md) for what the page and the server say to each other.
