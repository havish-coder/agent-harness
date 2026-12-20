# 0077. A small model gets a smaller prompt, not fewer tools

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
The harness's real blocker is the 4B local model. On the mini-GitHub task, qwen3:4b never beat 1/10, while a cloud model scored 7/10 on
the same harness. Every line of the system prompt is sent with every model call. The model has a 32K window on a 4 GB GPU, so whatever
the prompt spends on optional material (project memory, the journal, saved notes, the skills list) is space the conversation can't use.

Openclaw handles this with a "small" model profile for models up to 20B. The profile shortens the instructions, moves optional tool
definitions behind tool search, and caps the files it injects. We studied it on 2026-12-19 (`OPENCLAW-RESEARCH.md`, a local file).

Two of our own measurements limit what we can copy:
- Lesson 07 found that a conditional, branchy system prompt made qwen3:4b-instruct use its tools 0 times out of 8. A short, direct prompt
  got 12 out of 12.
- `scripts/mcp_lab.py`, noted in `Session.apply_tool_search`, found that a small model told only a tool's name didn't search for it.
  Hiding tools behind `tool_search` takes them away from a small model.

## Options
1. **Openclaw's whole profile:** shorter instructions, deferred tools and capped files. It would shrink the prompt most, but it changes
   the text we measured, and it hides tools from a model that won't search for them.
2. **Caps only:** keep the role, the "how you work" text, the last word and the tool set exactly as they are. Lower the prompt's share of
   the window and cap the optional sections. This saves less, but it changes nothing we measured as working.
3. **Nothing:** leave the prompt alone and rely on the trim-then-drop budget we already have. The budget only acts when the prompt
   overflows, so a small model still pays for optional material that fits.

## Decision
Option 2. A new setting, `profile`, takes `auto` (the default), `small` or `full`.
- **`small`:**
  - The prompt may use 15% of the window instead of 25%.
  - Project memory is capped at 2,000 characters, the journal at 1,500, the saved-notes index at 1,000 and the skills list at 800.
  - The existing shrinkers do the cutting, and a cut says how much was left out.
  - The role, the "how you work" text and the last word stay byte-identical, and the tools offered don't change.
- **`auto`:** chooses `small` when the provider is local Ollama and `/api/show` reports a parameter size of 8B or less (`details.parameter_size`,
  for example `4.0B`). An unknown size, any error, or a cloud provider gives `full`. The size is asked once per model per process.
- **Following the active model:** the profile follows the model in use, so `/model`, plan mode's `plan_model` and `/provider` rebuild the
  prompt. `/prompt` and `/context` name the profile and the reason.

Measured on a folder with a 6,000-character `HARNESS.md` and a journal, at a 32,768-token window:

| Profile | System prompt | Project memory | Journal |
|---|---|---|---|
| `full` | about 2,786 tokens | 1,268 | 973 |
| `small` | about 1,548 tokens | 585 | 418 |

`full` is byte-identical to the prompt before this change (the same SHA-256).

## Consequences
- On a small local model, about 1,200 tokens of a 32K window go back to the conversation on a project with memory and a journal.
- Memory past the cap is not in the prompt. The model has to read `HARNESS.md` for the rest, and a small model may not. That trade is
  deliberate, and the cut says so.
- One `/api/show` call is made per model per process, with a 5-second timeout. If Ollama is slow at that moment, the profile is `full`.
- Switching mid-chat to a model with another profile changes the start of the prompt, so the server reads the conversation once more.
- Whether the smaller prompt makes the model *better*, not only cheaper, is not yet measured. A scenario eval pack is the way to measure
  it.
