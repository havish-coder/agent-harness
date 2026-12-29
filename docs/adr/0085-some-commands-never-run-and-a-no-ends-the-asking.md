# 0085. Some commands never run, a question says what a command reaches, and a no ends the asking

- **Status:** Accepted
- **Date:** 2026-12-29

## Context
In a real chat with a cloud model, a user felt the agent was unsafe. The audit log showed that nothing ran without a yes, and that the harness still behaved badly:
- After a refused web search the agent tried to write to `C:\ProgramData`. After a refused download it asked to search the whole disk. The refusal said "ask the user
  what they want instead"; the model looked for another way.
- Those questions said only "it can change things" and "deletes files (rm)". Nothing said that the command left the project.
- The user asked for a guide to run the code and got one. The harness saw the word "run", noticed that a file had changed, and told the model to run it. The model
  searched the disk for a compiler.
- OpenGo was started in `C:\Desktop`, which was trusted. It could read every project there, `.env` files too, without asking.

A review found two more. `bypass` ran `rm -rf /`. A rule that denies `git push*` didn't stop `git -C . push`.

## Decision
1. **What erases the computer is refused in every mode** (`opengo/security/danger.py`): a recursive delete of the root, a drive, the home folder or a system folder; formatting
   or overwriting a disk; a fork bomb. In bash, PowerShell and `cmd`, also inside `bash -c`, `$(...)` and `sudo`. No rule allows it. You can run it yourself with `!`.
   Switching the computer off, and a delete that turns into `rm -rf /` when a variable is empty, ask in every mode.
2. **Deny rules see through git's options** (`-C`, `--git-dir`, `--no-pager` ...), and so do the warnings. When a deny or ask rule exists and a command hides what it runs
   (`x=push; git $x`), it asks, in `bypass` too.
3. **A question says when a command leaves the project**, first in its list: `looks outside your project: /`, `changes files outside your project: ...`.
4. **Reading a file that usually holds passwords or keys asks** (`.env`, `*.pem`, `id_rsa`, `credentials.json` ...; not `.env.example`). A yes covers that file only. `grep` over a folder
   leaves these files out and says so. `bypass` still reads them, and the values are still hidden.
5. **A plain no ends the asking for that request.** Anything else that needs a yes is refused without a question, for sub-agents too, and the model is told to finish and say what it
   needed. Reading goes on. `n: why` is the way to say "no, do it like this": then it carries on.
6. **A request for a guide is answered, not carried out.** "Guide me to run this" or "how do I test it?" no longer gets the "run it" reminder. A cloud model is also told to do no more than was asked.
7. **Starting in a folder of projects gives a warning** that names them.

## Alternatives
- **End the request at a no**, as some agents do. Simpler, but the model couldn't say what it had and what it needed.
- **Refuse everything outside the project.** The sandbox does that where there is one. Without it, too much ordinary work reads outside (`/tmp`, a tool's folder).
- **Ask before every read in a folder of projects.** Dozens of questions teach people to answer yes.
- **Drop the "run it" reminder.** It was measured to help small models finish a fix.

## Consequences
- The list reads text. A script that erases the disk isn't seen, nor is a program that does it from inside (`python -c`). It stops a model's mistake, not an attack.
- A script without anyone to ask (`opengo -p`) can no longer read `.env` unless a rule allows it: `read_file(.env)`.
- One no to a small thing now stops a longer job. The question says so: `[n]o, stop (n: why = no, do this instead)`.
- The line for cloud models was not measured. The prompt of a local model is unchanged.
