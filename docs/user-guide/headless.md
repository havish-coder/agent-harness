# Headless mode

`harness -p PROMPT` runs one request with no terminal and prints the result, so a script or a CI job can use the agent.
It builds the same session as the terminal: your settings, memory files, hooks and permission rules all apply, and the
run is saved as a chat unless you pass `--no-save`. A slash command works as the prompt too (`harness -p "/memory"`).

**Nobody can be asked.** There is no approver, so a call that would ask (a file change, a command) is refused and the
model is told so. Allow changes with `--mode accept-edits`, `--yes` (only in a throwaway folder), or an allow rule in your
settings. In a folder you haven't trusted, what the agent reads counts as untrusted content and blocks those blanket approvals after the first read; the refusal says so. Run `/trust` once in that folder (or pass `--trust` for this run only) if it's your own project. The `ask_user` tool is not offered.

```bash
harness -p "Summarise README.md"
harness -p "Add a docstring to main()" --mode accept-edits --output-format json
echo "What changed?" | harness -p - --output-format stream-json
```

## Flags

| Flag | Meaning |
|---|---|
| `-p`, `--print PROMPT` | Run this request and exit. `-` reads the prompt from stdin. |
| `--output-format text` | The default. Only the final answer on stdout; warnings and errors on stderr. |
| `--output-format json` | One JSON object at the end (fields below). |
| `--output-format stream-json` | One JSON object per line for each event as it happens, then a last line with `"type": "result"`. |
| `--max-cost USD` | Stop when the chat has cost this much (the `limits.cost` setting, for this run). Stops with `stop_reason: "limit"`. |
| `--max-steps N` | Stop after N model calls (`stop_reason: "max_steps"`). |
| `--mode`, `--yes`, `--no-save`, `--provider`, `--model` | As in the terminal. |

`--output-format` without `-p` is an error.

## Exit code

| Code | When |
|---|---|
| 0 | `stop_reason` is `completed` |
| 1 | anything else (`max_steps`, `limit`, `context_full`, `error`, `blocked`, `max_tokens`), or the session could not start |
| 130 | interrupted with Ctrl+C |

## The json object

| Field | Meaning |
|---|---|
| `result` | The final answer (or, for a slash command that never called the model, what it printed). |
| `stop_reason` | Why the request ended; the values are in the [events reference](../reference/events.md#stop-reasons). |
| `steps` | Model calls made for this request. |
| `usage` | `input_tokens` and `output_tokens`, summed over those calls. |
| `cost_usd` | Dollars spent, or `null` when the model's price is unknown. |
| `chat_id` | The saved chat's id (resume it with `-r`), or `null` with `--no-save`. |

## stream-json events

Each line is `{"type": KIND, ...}`: `text_delta`, `tool_call` (`id`, `name`, `args`), `tool_result` (`id`, `name`, `text`
cut to 4,000 characters, `chars` the full length, `error`), `tool_denied`, `tool_refused`, `model_reply` (token counts),
`context`, `todos`, `note` and others, the same shapes the [web page](web-ui.md) receives. The last line is the json
object above with `"type": "result"`.
