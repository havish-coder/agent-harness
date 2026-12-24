# Configuration

Every option can be set in a file, so you don't have to type flags each time. Settings are
read from several places; later ones override earlier ones:

| # | Layer | File | Use it for |
|---|---|---|---|
| 1 | defaults | (built in) | |
| 2 | **user** | `~/.harness/settings.json` | your preferences on this machine, for every project |
| 3 | **project** | `<workspace>/.harness/settings.json` | settings everyone on the project shares; commit it |
| 4 | **local** | `<workspace>/.harness/settings.local.json` | your personal overrides for one project; don't commit it |
| 5 | environment | `HARNESS_<NAME>` variables | scripts, CI, one-off changes |
| 6 | flags | `--model`, `--max-steps`, ... | this run only |

(`~` is your home folder, e.g. `C:\Users\you`. Set `HARNESS_HOME` to use another folder
instead of `~/.harness`.)

## Example
`~/.harness/settings.json`:
```json
{
  "provider": "ollama",
  "model": "qwen3:4b-instruct",
  "max_steps": 25
}
```

`my-project/.harness/settings.local.json` (just for you, in one project):
```json
{
  "provider": "groq",
  "model": "llama-3.3-70b-versatile",
  "fallback_model": "llama-3.1-8b-instant"
}
```

See every setting in the [configuration reference](../reference/configuration.md).

## See what's in effect
```bash
harness --show-config
```
```text
provider        'groq'                       (local)
model           'llama-3.3-70b-versatile'    (local)
max_steps       25                           (user)
stream          True                         (default)
...
```
Each line says which layer the value came from.

## Mistakes are caught early
- An unknown setting is a **warning** with a suggestion:
  `warning: project: unknown setting 'temprature' (did you mean 'temperature'?)`
- A wrong type or invalid JSON is an **error** naming the file and the line.

## Prices
The agent knows the prices of Anthropic's Claude models (as of 2026-10-06) and treats models on
your computer as free. For any other model, add its price, in US dollars per million tokens
(the numbers below are only an example):

```json
{
  "prices": {
    "llama-3.3-70b": {"input": 0.59, "output": 0.79},
    "my-model": {"input": 1.0, "output": 4.0, "cache_read": 0.1, "cache_write": 1.25}
  }
}
```

Names match by prefix, so `llama-3.3-70b` also covers `llama-3.3-70b-versatile`. Price tables
from different layers add up. Check your provider's pricing page for current numbers.

## API keys: never in settings files
Settings files are meant to be shared and committed, so they must not hold secrets. A setting
named like `api_key`, `token` or `password`, or a value that looks like an API key, is refused.

Keys go in environment variables (see [models](models.md)), or in a `.env` file:

```text
# ~/.harness/.env  (for all projects)    or    <workspace>/.env  (for one project)
GROQ_API_KEY=gsk_...
ANTHROPIC_API_KEY=sk-ant-...
```

`.env` files are loaded at startup: first `~/.harness/.env`, then the workspace's. A variable
that is already set in your environment is never overridden. If the workspace's `.env` isn't
ignored by git, you get a warning, because one `git add .` would publish your keys. Add `.env`
to the project's `.gitignore`.

**A project's `.env` can only set the providers' API keys** (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`,
`OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`). The file comes with the project, so any other name in it is ignored and you are told
which: `HARNESS_PERMISSION_MODE` there would switch your approvals off, and `BASH_ENV` would run a script before every command.
Put other variables in `~/.harness/.env`, which is yours and may set anything. Your own program can still read the project's
`.env` itself, as it always does.

## A warning about shared project settings
`provider` and `base_url` decide **where your prompts, your code and your API key are sent**. A project's
`.harness/settings.json` (and a `settings.local.json`, which a repository could ship too) may not set them
(for example in a repository you just cloned): you'll see

```text
warning: project settings can't set 'base_url' (it decides where your prompts and your API key are sent); ignored. Put it in your user settings
```

and the setting is ignored. Put them in `~/.harness/settings.json`, the environment or a flag. Even then a key goes only to its own
provider's server unless you confirm another one: [providers and keys](providers.md#a-key-goes-only-where-it-belongs).

Settings that would let a project run a program on your computer (`status_line`), reach your
other folders (`additional_directories`) or skip your approvals (`permission_mode`, `allow`
[rules](permissions.md)) are **ignored** in project settings, with a warning. Put them in your
user or local settings.

`settings.local.json` is yours only while it stays out of git. It sits in the project folder,
so a repository could ship one with `"permission_mode": "bypass"` or a hook in it. If git
tracks the file and you haven't [trusted](untrusted-content.md) the folder, the harness says so
and treats it as project settings: the settings above are ignored, its allow rules too, and its
hooks don't run.

```text
warning: settings.local.json is tracked by git, so it came with the repository: it counts as project settings while this folder isn't trusted (/trust, then restart, if the project is yours)
```

If the project is yours, run `/trust`, then restart the harness. Or untrack the file with
`git rm --cached .harness/settings.local.json`. A file git doesn't track (one you wrote, or the
one the harness saves `"journal": "off"` to) needs no trust.

## When a file is damaged

A file the harness reads that can't be read or parsed is an **error, never "empty"**. Only a file that doesn't exist counts as empty. The harness says which file and why (`<path> is damaged (<reason>): fix it or move it away; nothing was written to it`), and **never writes over it**: a command that would save into it (`/window`, `/style`, `/trust`, `/plugin enable` ...) prints one `error:` line and changes nothing, so you can repair the file by hand (or move it away) and try again. A file another program has open is reported as `locked by another program: try again` after three short retries.

What happens to each file:

| File | When it is damaged |
|---|---|
| `settings.json`, `settings.local.json`, `hardware.json` | the command that saves a setting stops with the message; starting up fails with `settings error` as before |
| `trusted-folders.json` | no folder counts as trusted until it is fixed (a warning at start-up); `/trust` refuses to save |
| `plugins.json` | no plugins load (so one you disabled can't come back), with a warning; plugin commands refuse to save |
| the progress journal (`.harness/progress.md`) | not read, not written: the journal is off for that run, with one warning |
| a saved note (a `.md` file in the project's notes folder) | listed as damaged by `/memory` and `recall`; the agent can't replace it and `/memory trust` refuses |

A journal you wrote yourself, without the harness's six headings, is not damaged: before the harness writes it the first time, it copies it to `progress.md.bak` (once, never overwritten) and says so.

Caches the harness can rebuild (the environment facts, the MCP tool cache, `engine.json`) are moved to `<name>.damaged`, rebuilt, and a line says so once. The benchmark result in `hardware.json` is simply not saved while the file is damaged.

## What to commit
In your own projects, commit `.harness/settings.json` and ignore the rest:

```text
# .gitignore
.env
.harness/settings.local.json
```
