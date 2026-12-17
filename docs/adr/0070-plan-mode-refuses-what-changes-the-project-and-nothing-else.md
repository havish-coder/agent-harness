# 0070. Plan mode refuses what changes the project, and nothing else

- **Status:** Accepted
- **Date:** 2026-12-17

## Context
Plan mode was "read-only tools, plus the web" (ADR 0067). That got two things wrong. `ls` through `run_shell` was refused although it changes nothing, and a small model reaches for `ls` first.
And `./echo hi` ran, because the reader takes the directory off a program's name: a file called `echo` in the project counted as the harmless command.

The rule wanted is one question per call: does it change the state of the project? Yes: refused. No: available.

## Options
1. **Let the model decide**, or ask it to be careful. The refusal has to hold however it was persuaded (ADR 0043).
2. **Call the well-known viewers safe.** They aren't: `cat {..,.}/x`, `cat < ../x`, `cd sub && cat link/x`, `grep -R`, `grep -f ../x` and `wc --files0-from` all read outside the folder. All were tried.
3. **A short list of programs, each with the options it may have**, and every other word a plain path inside the workspace.

## Decision
- Option 3, for bash: `ls`, `cat`, `head`, `tail`, `wc`, `grep`. A word the shell would expand, another option, a redirection, a wrapper or a `cd` in the same line makes it an ordinary command. Not `find`, `sort`, `rg`, `tree`
  or `git`: they have options that write files or run programs. A program given by its path is never on the list.
- A tool says whether it changes the project (`changes_project`, true unless it says otherwise, so an MCP tool is refused). The web, notes and stopping a background task say no: plan mode lets them ask.
- The same list applies in every mode: what is safe in plan mode is safe in the others.

## Consequences
- `ls` and `cat` no longer ask in the default mode. They show what `read_file` shows, through the same hiding of secrets and the same marking as untrusted.
- A `grep` for a pattern with special characters asks, or is refused in plan mode, even when it is quoted. The `grep` tool takes any pattern.
- In PowerShell nothing changes: its `ls` and `cat` are other commands with other rules.
