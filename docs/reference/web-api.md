# Web API reference

What the page and `harness --web` say to each other ([ADR 0051](../adr/0051-a-standard-library-web-server-with-server-sent-events.md)).
Everything is JSON over HTTP on `127.0.0.1`; every request needs the key (see [who can open it](../user-guide/web-ui.md#who-can-open-it)).

## Endpoints
| Method and path | Body | Answer |
|---|---|---|
| `GET /?key=KEY` | | `303` to `/`, with the cookie `harness_key_PORT` (`HttpOnly; SameSite=Strict`) |
| `GET /` | | the page |
| `GET /static/NAME` | | the page's script and style (only the files that ship with it) |
| `GET /api/state` | | `{"status": {...}, "messages": [event, ...], "last_event": N, "todos": [...], "tasks": [...], "question": {...} or null, "queue": ["...", ...], "chat": {"id", "title"} or null}` |
| `GET /events?after=N` | | the event stream from event `N + 1` on (see below) |
| `POST /api/send` | `{"text": "..."}` | `{"ok": true}` when it started; `{"ok": true, "queued": N}` when a request is running and the text is a request (it waits in the queue, which holds 5); `409` while a request runs for a `/command` or when the queue is full; `400` for no text |
| `POST /api/unqueue` | `{"index": 0}` | take that message out of the queue. `{"ok": true}`, `400` when nothing is queued there |
| `POST /api/stop` | `{}` | `{"stopping": true}`, or `false` when nothing runs. The queue is kept and does not start: you decide |
| `POST /api/trust` | `{"trust": true}` or `false` | answer the once-per-folder question (`/api/state` has `trust`: the question, or `null` once answered or trusted). `{"ok": true}`; `400` when nothing is asked or `trust` isn't a boolean, `409` while a request runs |
| `POST /api/answer` | `{"id": "q3", "answer": ..., "reason": "..."}` | answer the waiting question: `"yes"`, `"no"` or `"always"` (if offered) for an approval, an option's key (or `""`) for a choice, text (at most 10,000 characters: an edited plan) for text. `reason` (optional, at most 500 characters) goes with a `"no"` to an approval: the model is told "The user said: ...". `{"ok": true}`, `400` for an answer it can't be, `409` when that question isn't waiting (answered already, or stopped) |
| `GET /api/chats` | | `{"current", "saving", "workspace", "chats": [{"id", "title", "age", "messages", "model"}], "projects": [{"path", "name", "current"}]}` |
| `GET /api/journal` | | `{"mode", "active", "exists", "updated", "by", "tainted", "body"}` (secrets hidden) |
| `GET /api/settings` | | `{"provider", "model", "base_url", "providers": [{"name", "key", "key_set"}], "models", "styles", "style", "context_window", "config"}`: `key` is the name of the variable, `key_set` whether it is set; the value is never sent |
| `POST /api/project` | `{"path"}` | open a project used before (one of `/api/chats`' `projects`); `400` for any other path, `409` while a request runs |
| `POST /api/connect` | `{"provider", "model", "base_url"}` | a new session with this provider and model (`""` for the defaults); the chat carries on. `400` for an unknown provider, long text or an address that isn't `http(s)`; a missing key is reported as an `error` event and nothing changes |
| `GET /api/files?path=P` | | `{"path", "entries": [{"name", "path", "dir"}]}`: folder `P` of the workspace (`""` for its root), folders first, without the folders the tools skip (`.git`, `node_modules` ...); `403` outside the workspace, `404` if it isn't a folder |
| `GET /api/find?q=WORDS` | | `{"results": [{"name", "path"}], "truncated"}`: the files of the whole workspace whose path holds every word (any case), at most 50, in folder order; skips what `glob` skips (`.git`, `node_modules` ..., `.gitignore`d files) and links that lead outside; looks at 20,000 files at most (`truncated`: more matches, or the limit was reached). An empty `q` finds nothing |
| `GET /api/machine` | | `{"gpu": {"load", "used", "total"} or null, "branch": "main" or null}`: GPU load in percent, memory in bytes (NVIDIA only); the branch from `.git/HEAD` of the workspace or a parent, a short hash when detached. The page polls it every 5 s while visible; it is not in `/api/state` because `nvidia-smi` can take a second |
| `GET /api/file?path=P` | | `{"path", "text", "truncated"}` (the first 200 KB, secrets hidden), or `{"path", "binary": true}`; `403` outside the workspace, `404` if it isn't a file |

Refusals: `403` when the `Host` header isn't `127.0.0.1:PORT` or `localhost:PORT`; `401` without the key. For a POST: `403` when an
`Origin` header names anything but this server; `415` unless `Content-Type` is `application/json`; `413` for a body over 1 MB; `400` for a
body that isn't a JSON object.

Every answer carries `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self';
base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `Cross-Origin-Opener-Policy: same-origin` and `Cross-Origin-Resource-Policy: same-origin`, and no CORS headers.

`status` is what the status line shows: `provider`, `model`, `context_tokens`, `context_window`, `cost` (`null` when the
price is unknown), `style`, `mode`, `tasks_running`, `workspace`, `turns`, `busy`, `parts` (estimated tokens of the context by
`system`, `tools`, `user`, `assistant` and `results`), `mode_help` (what each permission mode means).

`todos` is the todo list (`[{content, status}]`), `tasks` the background commands (`[{id, command, text, running}]`), `question` the
question the agent is waiting on (the `question` event below), if any.

`messages` is the conversation so far, as the same events the stream carries (`user`, `answer`, `tool_call`,
`tool_result`), preceded by what the server said at start-up (`info`, `warn`). Draw them, then stream from `last_event`.

## The event stream
`GET /events` is [Server-Sent Events](https://html.spec.whatwg.org/multipage/server-sent-events.html): one block per event,

```text
id: 42
data: {"type": "tool_call", "id": "c1", "name": "read_file", "args": {"path": "notes.txt"}}

```

and a `: ping` comment every 15 s when nothing happens. A client that reconnects sends `Last-Event-ID: 42` (the browser's
`EventSource` does it by itself) and gets everything after 42 that the server still has (the newest 5,000 events).

| `type` | Fields | When |
|---|---|---|
| `user` | `text` | a request was accepted (shown in every open page), or the harness sent one for you: after you accept a plan, the request that carries it out |
| `busy` | `busy`, `status` (when it ends) | a request started or ended |
| `context` | `tokens`, `window`, `level`, `parts` (as in `status`) | before each model call ([context](../user-guide/context.md)) |
| `model_call` | | the model is being asked |
| `text_delta` | `text` | a piece of the answer |
| `thinking_delta` | `text` | a piece of a thinking model's reasoning |
| `model_reply` | `input_tokens`, `output_tokens`, `speed` (`" · 42 tok/s"`, or `""` when the provider reports no timing), `tok_s` (a number, or `null` without timing) | a reply is complete |
| `tool_call` | `id`, `name`, `args` | the model asked for a call |
| `tool_result` | `id`, `name`, `text` (first 4,000 characters), `chars`, `error` | after every call, run or not |
| `tool_denied`, `tool_refused` | `id`, `reason` | you said no; the permissions refused it |
| `answer` | `text`, `markdown` (math converted to Unicode: draw this one) | the final answer of a request |
| `usage` | `text` | tokens and cost of the request |
| `todos` | `items`: `[{content, status}]` | the todo list changed |
| `task` | `id`, `command`, `text` | a background command ended |
| `subagent` | `name`, `what` (`start`, `tool_call`, `end`), `info` | a sub-agent started, called a tool, finished |
| `question` | `id`, `kind`; for `approval`: `call_id`, `tool`, `args`, `preview` (the diff), `reason`, `notes`, `destructive`, `always` (what "always" would allow, or `null`); for `choice`: `question`, `options` (`{key: label}`); for `text`: `question`, `default` (the text the box starts with: the plan, when you edit one) | the agent waits for an answer (`POST /api/answer`) |
| `answered` | `id`, `answer` (`true`/`false` for text: whether something was typed), `reason` (a `"no"` that said why) | a question was answered, or Stop answered it |
| `plan` | `text`, `markdown` | plan mode proposes a plan; a `choice` question follows |
| `queue` | `items`: `[text, ...]` | the queue of messages waiting for the running request changed; when a request ends the first one starts (not after Stop). The terminal keeps its type-ahead instead |
| `conversation` | | the conversation was replaced or cut (another chat or project, `/rewind`, `/compact`): draw it again from `/api/state` |
| `rolled_back` | | a request that failed or was stopped was removed from the conversation |
| `note` | `text` | the harness did something worth a line: cleared old results, summarised, a limit, hid a secret |
| `info`, `warn`, `error` | `text` | messages, as the terminal prints them |

The `events.md` [reference](events.md) describes the agent events these come from.
