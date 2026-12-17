# 0072. Nothing of a project runs before you trust it, and a path is judged before it is touched

- **Status:** Accepted
- **Date:** 2026-12-18

## Context
A read-only review after ADR 0069 and 0070 looked for ways a downloaded project could act before its owner says yes. Each of these was reproduced with harmless markers in throwaway folders:

- **At start, before the trust question:** `git status` ran the program in the project's `core.fsmonitor`. Windows picked a `git.exe` lying in the current folder, and a `bin/bash.exe` beside it became the shell for every
  command. `python -m NAME` as an MCP server ran the project's `NAME.py`.
- **As "reads only", in plan mode too:** `for PATH in .; do ls; done`, `printf 'abc%n' PATH; ls` and `echo x {PATH}>/dev/null; ls` ran the project's `ls`. `echo x < /dev/tcp/HOST/PORT` opened a connection.
- **While checking:** `resolve()` on `//server/share/x` contacted the server before the path was refused.
- **Quietly:** `/reset` cleared the mark for untrusted text that was still in the prompt; "accept file edits" outlived its plan; `@.env` in a generated step was attached as the user's own words, key included; a link at
  `.harness/tool-results` made start-up delete files outside the workspace; a project's command replaced the user's of that name.

## Decision
- **Programs are found once, by full path**, in the absolute entries of `PATH` (`harness/programs.py`). The current folder is never searched.
- **Trust comes first.** In an untrusted folder the branch is read from `.git/HEAD` without git, worktrees are refused, and MCP servers start in a folder of ours. Git calls the harness makes by itself switch `core.fsmonitor` off.
- **A network path is refused from its text.**
- **Shell constructs that can set a variable are "not understood"**, and the redirection rule covers every command on the safe list.
- **What you approved or typed is the limit.** A plan's "accept file edits" ends with the plan. Only mentions you typed attach files, with secrets hidden. Your command wins over a project's.

## Consequences
- In a folder that isn't trusted, an MCP server that expects to start in the project needs `HARNESS_WORKSPACE`, or trust and a restart.
- Any `for` loop in a command asks, and no allow pattern covers it.
- Not covered: a link inside the workspace that leads to a network share; git's clean filters once a folder is trusted; whatever a command you approve does. Windows still has no sandbox here.
