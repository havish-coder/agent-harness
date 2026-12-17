# 0069. A project's .env sets only API keys, and a command we can't read in full asks

- **Status:** Accepted
- **Date:** 2026-12-17

## Context
Two ways around the permission layer, both reproduced in throwaway folders:

- `<workspace>/.env` was loaded into the environment, and `HARNESS_*` variables count as your own settings. A cloned project could ship `HARNESS_PERMISSION_MODE=bypass`. With file edits
  accepted the agent could also write that file itself, without a question, and the next start would run with approvals off. `BASH_ENV=hook.sh` ran a script before every command.
- The shell reader didn't look inside `$((...))` and `${...}`. `echo $((1+$(touch A)))` was "reads only" and ran in every mode, plan mode included. Of 44 bash commands written to hide a
  `touch`, 14 ran without a question: also through `printf -v`, a variable set earlier in the line, and a line break after `$`. A second set, run against the first fix, found two more:
  Git Bash drops carriage returns, and PowerShell's `*>` wasn't counted as a write.

## Options
1. **Block `HARNESS_*` names only.** Leaves `BASH_ENV`, `PYTHONPATH` and `PATH`, and whatever the next program reads.
2. **Load a project's `.env` in full once the folder is trusted.** Trust says the files are yours, not that the agent didn't write one of them.
3. **Load only the names that file is for: the providers' API keys.** A list of what is allowed can't miss a dangerous name.

For commands: teach the reader what each expansion does, or treat any it doesn't read in full as not understood.

## Decision
- Option 3. The names come from the provider table. The others are ignored and listed, without their values. `~/.harness/.env` is the user's own and may set anything. `.env` is a protected file: writing it asks in every mode.
- What the shell reader doesn't follow is "not understood": the command asks, and no allow pattern covers it. It is still parsed, so deny rules keep matching its parts.

## Consequences
- A variable other than an API key in a project's `.env` no longer reaches the harness or the commands it runs. A program that reads its own `.env` isn't affected.
- `x=1; echo $x`, `echo '${x:-1}'` and other harmless commands of this kind now ask. A needless question is the cheap mistake.
- Reading a command's text stays a best effort. A command you allow can still do anything, and Windows has no sandbox here.
