# Slash commands

Type `/` and press Tab to see them. Commands either do something in the app straight away, or
send a ready-made request to the model.

## Built-in
| Command | Does |
|---|---|
| `/help` | list all commands, including your own |
| `/reset` (`/new`, `/clear`) | start a new chat; the one you were in stays saved ([chats](chats.md)) |
| `/memory` | the HARNESS.md notes the agent was given and the notes it saved, and whether each counts as yours; `/memory reload`, `/memory forget NAME`, `/memory trust NAME` ([memory](memory.md), [saved notes](auto-memory.md)) |
| `/remember TEXT` | add a line to this project's `HARNESS.md` (`--local`: just yours, `--user`: every project) |
| `/init` | have the agent look at the project and write a `HARNESS.md` |
| `/progress [start\|stop\|update\|clear\|trust]` | the project's progress journal: show it, turn it on or off, update it now ([journal](journal.md)) |
| `/agents [reload]` | the sub-agents the agent can hand jobs to ([sub-agents](sub-agents.md)) |
| `/tasks [stop ID \| output ID [LINES]]` | the commands running in the background ([background tasks](background-tasks.md)) |
| `/skills [reload]` | the skills the agent can load; each is also a command ([skills](skills.md)) |
| `/plugin [install PATH\|URL \| enable\|disable\|remove NAME \| config NAME [KEY VALUE]]` | plugins: someone's commands, skills, agents and styles, set up with your options ([plugins](plugins.md)) |
| `/todo [clear]` | the agent's todo list for this request ([todo](todo.md)) |
| `/plan [TASK\|show\|off]` | plan mode: the agent proposes, you approve; with a task, turns it on and sends the task ([plan mode](plan-mode.md)) |
| `/undo [show\|force]` | put back the files the last request changed; a file you edited since is left alone unless `force` ([undo](undo.md)) |
| `/rewind [N [code\|chat\|both] [show\|force]]` | list this chat's requests, or go back to before request N: its files, the conversation, or both ([undo](undo.md)) |
| `/continue` | carry on with a request that was cut off when the harness closed: the agent first checks the current state of what it was changing ([chats](chats.md#a-request-that-never-finished)) |
| `/advisor [on\|off]` | turn the [advisor](advisor.md) on or off for this session, or show its settings and how many reviews ran |
| `/doctor` | check the installation: settings, damaged files, the provider's key (never shown), Ollama and the model, git; the same as `opengo doctor` without `--fix` ([CLI](../reference/cli.md#opengo-doctor)) |
| `/btw QUESTION` | a side question: the model answers from the conversation so far, with no tools, and neither the question nor the answer is kept. On the web page it also works while a request runs |
| `/why` | the last 10 calls that didn't run, newest first: who said no (a rule and its file, the mode, the workspace edge, a hook, or you), why, and what to change |
| `/chats` | the saved chats of this project |
| `/resume N` | go back to a saved chat: its number in `/chats`, a word from its title, or the start of its id |
| `/rename TITLE` | name this chat |
| `/fork [TITLE]` | copy this chat into a new one and carry on there |
| `/cost` | tokens and cost so far, per model |
| `/config` | the settings in effect and which file each came from |
| `/model [name]` | show the model, or switch to another one; the conversation is kept |
| `/provider [NAME [MODEL] [--base-url URL]]` | list the providers and where each key comes from, or switch provider; the conversation is kept ([providers](providers.md)) |
| `/key NAME [--forget]` | set or replace a provider's API key (asked for hidden, saved in `~/.harness/.env`), or remove it |
| `/models [PROVIDER]` | the models a provider's server offers |
| `/tools` | the tools the agent can use, and which ones only read |
| `/mcp [NAME]` | the MCP servers, whether each is running, how many tools it gives, and its log; with a name, that server's tools and what the model is told about each ([MCP servers](mcp.md)) |
| `/style [name]` | list [output styles](styles-and-status.md), or switch to one |
| `/mode [name]` | show the [permission modes](permissions.md), or switch to one |
| `/trust`, `/untrust` | trust this folder, or stop: [untrusted content](untrusted-content.md) |
| `/thinking` | what the model thought during the last request; **Ctrl+O** at the prompt opens it on a page of its own |
| `/hud` | a full-screen live view: the context board, GPU load and memory, speed, tokens, cost, the time; refreshes every second, any key returns ([the look](terminal.md#the-look)) |
| `/context` | where the conversation's tokens go, against the model's window ([details](context.md)) |
| `/window [tokens\|auto]` | the context window's size and why; `/window 16384` (or `16k`) changes it for the session, `/window auto` sizes it for your GPU again ([details](context.md#change-it-while-you-work-window)) |
| `/engine [direct\|ollama]` | who runs the local model; `direct` keeps long chats fast on a small GPU ([details](context.md#the-direct-engine-a-long-chat-on-a-small-gpu)) |
| `/compact [what to keep in mind]` | replace the older conversation with a summary now, optionally telling the summary what matters ([details](context.md#summarising-the-conversation-compact)) |
| `/prompt [full]` | the system prompt's sections and what each costs; `full` prints the text the model reads ([details](context.md#the-system-prompt)) |
| `/audit [N\|verify]` | the [audit log](audit-and-limits.md): recent entries, or check the chain |
| `/limits` | what this chat has used against its [limits](audit-and-limits.md#limits) |
| `/hooks` | the [hooks](hooks.md) in your settings and whether each runs |
| `/taint [clear]` | what untrusted content this chat has read; clear it |
| `/permissions [allow\|ask\|deny\|remove RULE]` | the permission rules and where each came from; add or remove one for this session |
| `/export [md\|tex\|pdf] [file] [--last]` | save the chat or the last answer ([details](math-and-export.md)) |
| `/fix-tests [focus]` | asks the agent to run the tests, fix failures and repeat until they pass |
| `/explain @path` | asks the agent to explain a file or folder |
| `/bye` (`/exit`, `/quit`) | quit |

To send a message that starts with a slash, type two: `//etc/hosts is…` sends `/etc/hosts is…`.

## Run a command yourself: `!`

A line that starts with `!` runs a shell command at once, with no model turn and no permission question
(you typed it): `!git status`, `!pytest -x`. It uses the same shell, [sandbox](sandbox.md), network setting,
secret scrubbing and 60 s timeout as the agent's `run_shell`, runs in the workspace folder, and is written to the
[audit log](audit-and-limits.md) as a `bang` entry. You see the exit code and output (the end of long output, up
to 7,000 characters). The agent is told the same with your next message, so it knows what you saw. `!` alone shows
how it works. In the web page it works the same way.

## Why `/fix-tests` exists
Small models rarely check their own work unless the request tells them to (see
[the terminal guide](terminal.md#ask-for-verification)). `/fix-tests` is that instruction, written
once: run the tests, fix what fails, run them again, at most three rounds, then report.

## Your own commands
A command is a Markdown file. Its text is the request sent to the model; `$ARGUMENTS` is replaced
by whatever you type after the command, and `$1`, `$2`, ... by single words.

```markdown
---
description: Explain a file to a beginner
argument-hint: <file>
---
Explain $ARGUMENTS to someone new to programming. Go step by step and quote the lines you
are talking about.
```

Save it as `teach.md` in one of:

| Folder | Available |
|---|---|
| `~/.harness/commands/` | in every project (yours only) |
| `<workspace>/.harness/commands/` | in this project; commit the folder to share commands with others. One with the name of a built-in command or of yours is skipped, with a warning |

Then use it: `/teach @project/shop/cart.py`. `@mentions` in the arguments attach files as usual.

Rules:
- Names use lowercase letters, digits and `-` (the file name without `.md`).
- If the text has no `$ARGUMENTS` or `$1`, anything you type after the command is added at the end.
- Your user commands may replace built-in prompt commands. **Project** commands can never replace a
  built-in command: a repository you cloned can't change what `/reset` or `/help` does.
- A command only sends text to the model. Anything the model then wants to do still goes through
  the usual [permissions](permissions.md).
