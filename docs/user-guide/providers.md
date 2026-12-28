# Providers and API keys

A *provider* is the service that runs the model: Ollama on your computer, or a cloud service such as Gemini, Claude,
OpenAI, Groq, OpenRouter or NVIDIA ([the list](models.md#providers)). You can pick one when you start (`--provider`, `--model`,
`--base-url`) and change it **while you chat**, in the terminal and in the web page. The conversation is kept.

## Switching in the terminal

```text
/provider                                  the providers, where each key comes from, and what you use now
/provider gemini gemini-3.5-flash-lite     switch (the model is optional for Ollama and Claude, required for the others)
/provider openai gpt-4.1 --base-url http://localhost:8000/v1     an OpenAI-compatible server of your own
/key gemini                                set or replace the key (asked for hidden)
/key gemini --forget                       remove it from ~/.harness/.env
/models                                    the models this provider offers (/models groq asks another one)
```

`/provider` with no argument looks like this (no key is ever shown):

```text
  ollama         no key needed
  anthropic      key ANTHROPIC_API_KEY: missing
* gemini         key GEMINI_API_KEY: ~/.harness/.env
  groq           key GROQ_API_KEY: environment (wins over the one saved in ~/.harness/.env)
now: gemini · gemini-3.5-flash-lite · window 1,000,000 (auto: 1,000,000 (the model's window))
```

If the provider needs a key and you have none, `/provider NAME ...` asks for it with a hidden prompt (nothing is echoed), saves it,
and switches. There is deliberately **no `/key NAME VALUE` form**: a key typed on a command line stays in terminal history. Lines that
start with `/key` or `/provider` are also left out of the prompt's history file.

## Switching in the web page
Open the settings drawer (the gear). Choose a provider; the drawer says whether its key is set and where from. If it isn't, an
**API key** field appears (a password field): type the key and press **Save key**. It is sent once to the harness running on your
computer, saved, and the field is cleared; the page never gets it back. Press **Change key** to replace one that is set. The
**Model** box offers the provider's own list (it needs the key first) and accepts any name you type. **Connect** switches, and the chat
carries on.

`/provider`, `/key` typed into the page's chat say *use the settings drawer*: the page's chat can't take a hidden answer.

## Where a key is kept
- **Environment variables** (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, for web search `EXA_API_KEY` and `PARALLEL_API_KEY`,
  `ANTHROPIC_API_KEY`): as before. A variable that is set **wins** over a saved key, and `/provider` says so.
- **`~/.harness/.env`**: where `/key` and the drawer save a key (`NAME=value`, one line each; other lines and comments in the file
  are kept). It is **plain text**. It is made readable only by you where the system allows it: mode `0600` on Linux and macOS;
  on Windows the harness runs `icacls` to remove inherited permissions and grant only your account, and **if that fails
  nothing tells you**, so check the file's properties if the computer is shared. Nothing is saved in a project folder, and never in
  `settings.json` (a key there is refused).
- Only the five key names above can be saved, and the value must be 8 to 512 characters of letters, digits and `. _ - ~ + / = :`
  (no spaces, quotes or `#`).

To forget a key: `/key NAME --forget`, or delete its line from `~/.harness/.env`. A key set in your shell is not touched.

## A key goes only where it belongs
A key is sent only to **its provider's own server** (Gemini's key to `generativelanguage.googleapis.com`) or to **your own
computer** (`localhost`, `127.0.0.1`, `::1`). For any other address (a proxy, a gateway, another company's server) it is **not
sent** until you confirm that host:

- in the terminal: `Send your OPENAI_API_KEY to gateway.example? It isn't openai's own server.` (`y` or `n`);
- in the page: a confirmation dialog when you press Connect.

The answer holds for this session, for that provider and that host only. The address in **your own** settings, environment or
flags counts as confirmed (you wrote it). A **project's** `.harness/settings.json` and `settings.local.json` may not set `provider`
or `base_url` at all: a repository you cloned could otherwise point the agent, and your key, at someone else's server. You are
warned and the value is ignored. The same rule covers `/models`: asking a server for its model list sends the key too.

## What the harness does to keep a key private
- Every key the process holds (from the environment, from `~/.harness/.env`, or one you just typed) is **hidden wherever it would
  show**: in what a tool prints to the model, in the audit log, in an export, in an error message (`[REDACTED: api key]`), even if
  the key has no recognisable shape.
- The agent **cannot read or write `~/.harness/.env`** with its file tools or a command that names it (denied, in every
  permission mode, not even asked). A command that reaches the file without naming it (`cd ~/.harness && cat .env`) is not caught by
  this rule: its output is still redacted, and the [sandbox](sandbox.md) is what confines commands.
- The audit log records `key_set provider=gemini`, never the key. The key is not in chats, settings, the model's context, or the
  page's answers.
- Error texts from a server (some echo what you sent) pass through the redactor before they are shown.

## The context window of a cloud model
A cloud model keeps its **full window** by default (`context_window` is `auto`): 1,000,000 for Gemini and the current Claude and GPT
models. OpenRouter and NVIDIA say how big each of their models is; for the others the harness goes by the model's name. `/provider` and
the drawer show it: `window 1,000,000 (auto: ...)`.

A model nobody knows the size of gets **128,000** and says `unknown model: set context_window`. Set the number yourself with
`/window 256000` (or the `context_window` setting); a number you set always wins. On a free tier that counts tokens per minute, a smaller
`context_budget` keeps a long chat under the limit ([context](context.md#clearing-the-results-of-earlier-requests)). A local model (Ollama,
LM Studio) keeps its own rules: [context](context.md).

## What happens to the chat when you switch
- Messages are kept, and the new model sees them. The system prompt is rebuilt, the token counter starts again, the window and the
  tools' size limits follow the new window.
- A tool call's provider-specific fields (Gemini's *thought signature*) are dropped from the history: they mean nothing to another
  provider.
- `fallback_model`, `plan_model`, `summary_model` and `utility_model` name the old provider's models, so they are cleared for the session when the
  provider changes (and you are told). Switching to a different model of the *same* provider keeps them.
- A `context_window` number (for example the one `opengo setup` chose for your local model) is set back to `auto` when the provider
  changes, so a cloud model gets its own full window; set a number again with `/window N` after the switch.
- Calls made before the switch stay priced as the provider they ran on (a local model stays free in `/cost`).
- **Known limit**: Gemini 3 wants the thought signature of its own earlier tool calls. Switching *to* Gemini 3 in a chat where
  other providers made tool calls may be refused with an error that mentions `thought_signature`; run `/compact` or `/reset`, then go on.
- If the switch fails (no key, an unknown provider, a host you didn't confirm) nothing changes: you stay on the provider you had.
- The switch lasts for this session. To make it permanent, set `provider`, `model` and `base_url` in `~/.harness/settings.json`.

## Troubleshooting
| You see | Because |
|---|---|
| `provider 'gemini' needs an API key: /key gemini, or set the GEMINI_API_KEY environment variable` | no key yet |
| `your GEMINI_API_KEY is not sent to host: it isn't this provider's own server` | an address you haven't confirmed |
| `couldn't list models: HTTP 401` | the key is wrong or not allowed to list models (the reply's text is not shown) |
| `couldn't switch to openai: ... needs a model name` | `/provider openai gpt-4.1`: these providers have no default model |
| a key you removed still works | a variable in your shell, or the running session still holds it: restart |
