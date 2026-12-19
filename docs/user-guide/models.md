# Choosing a model and provider

The agent can run on a model on your own computer (free, private, slower) or on a cloud
service (an account and an API key, faster and stronger models).

```bash
harness                                              # Ollama, qwen3:4b-instruct (the default)
harness --model qwen3:4b --think                     # another Ollama model; show its reasoning
harness --provider anthropic                         # Claude (claude-sonnet-5-5 by default)
harness --provider groq --model llama-3.3-70b-versatile
harness --provider openrouter --model qwen/qwen3-coder
harness --provider lmstudio --model your-loaded-model
```

## Providers
| `--provider` | Runs on | API key variable | Default address |
|---|---|---|---|
| `ollama` (default) | your computer, via Ollama's native API | none | `http://localhost:11434` |
| `anthropic` | Anthropic (Claude models) | `ANTHROPIC_API_KEY` | `https://api.anthropic.com` |
| `ollama-openai` | your computer, via Ollama's OpenAI-compatible API | none | `http://localhost:11434/v1` |
| `lmstudio` | your computer, via LM Studio | none | `http://localhost:1234/v1` |
| `openai` | OpenAI | `OPENAI_API_KEY` | `https://api.openai.com/v1` |
| `groq` | Groq | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` |
| `openrouter` | OpenRouter (many models) | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1` |
| `gemini` | Google Gemini (compatibility endpoint) | `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` |

`ollama` and `anthropic` use their vendors' own APIs. Every other provider uses the OpenAI Chat
Completions format, so any other compatible server works too: pick the closest provider and
pass `--base-url`.

Cloud providers need `--model`. The model must support **tool calling**; most current chat
models do.

## API keys
Keys are never flags (they would end up in your shell history). They come from environment variables, or
from `~/.harness/.env`, where `/key NAME` and the web page's settings drawer save them
([providers and keys](providers.md) has the whole story). Set one for the current terminal session:

```text
set GROQ_API_KEY=gsk_...            (Windows cmd)
$env:GROQ_API_KEY = "gsk_..."       (PowerShell)
export GROQ_API_KEY=gsk_...         (bash)
```

To avoid setting them in every terminal, put them in a `.env` file (see
[configuration](configuration.md#api-keys-never-in-settings-files)).

Several providers have free tiers with rate limits. When a provider says you're sending too
much, the error says `429 (rate limited)`.

## Prompt caching with Claude
With `--provider anthropic`, the agent marks the system prompt, the tool definitions and the
newest message as cacheable. On the next step of the same task, everything before the new
message is read from Anthropic's cache instead of being processed again, which is cheaper and
faster. Nothing to configure; very short prompts (below a model-specific minimum) aren't cached.

## Checking a model
Before blaming the harness for a model's bad work, check the model:

```text
harness --check-model qwen3:4b-instruct
PASS  pong  1.2s  1 call  answered pong
PASS  two-step  9.8s  3 calls  read both files and returned the value
FAIL  edit  41.0s  8 calls  stopped: max_steps
2 of 3 passed: this model struggles with tool use
```

- **`pong`** checks the connection. It sends one message with no tools.
- **`two-step`** needs a value the model can only get by reading `catalog.json` and then the file `catalog.json` names. The value is new on
  each run, so a pass proves the model read the files. Any tool counts as reading (`read_file`, `grep`, `glob`, or `cat` in a
  command). Guessing fails, and so does stopping after the first read. A FAIL line ends with the calls the model made, for example
  `calls: glob(*.json), read_file(rec-95.json)`.
- **`edit`** asks for a one-line change to a small Python file. It fails if the file doesn't change, if the result doesn't parse, or if
  the model says nothing at the end.

Each check runs in its own temporary folder, which is deleted afterwards. The checks write no chat, journal or memory, have a limit of
8 model calls and 3 minutes each, and the command exits with code 1 if any check fails. `--provider` and `--base-url` work as usual. A
model that fails `two-step` will fail real work too, whatever the harness does.

## When a reply repeats itself
Small models sometimes write the same lines over and over. The harness watches every reply, streamed or not, on every provider. When
the end of a reply keeps repeating, the harness stops it and tells the model, at most twice in a request. After that, the request ends
with `stop_reason` `loop`. The repeated part is not kept in the chat: it is replaced by `[repetitive output stopped by the harness]`, so
later replies have nothing to copy. A tool call whose arguments repeat themselves is never run.

## Local models: Ollama native vs. compatible
Prefer `ollama` over `ollama-openai`. The native API lets the agent set the context window
(sized for your GPU, or the size you set: [a bigger window](context.md#a-bigger-window)); through the compatible endpoint Ollama uses its default, **4,096 tokens** on this
setup, and quietly drops the oldest part of longer conversations. Switching between the two
also makes Ollama reload the model.
