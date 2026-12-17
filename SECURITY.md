# Security Policy

Agent Harness lets a language model run tools on your computer. Treat it like any program
that can read your files, change them, run commands and fetch web pages.

## Current security model (v0.8)
- **Path jail.** File tools only reach the workspace (and folders you list in `additional_directories`),
  however a path is written: `..`, absolute paths, drive letters, links, Windows junctions and device names.
- **Permissions.** Anything that changes something asks, unless you choose a mode (`accept-edits`, `plan`,
  `bypass`) or write allow, ask and deny rules. The strictest answer wins; protected places (`.git`, `.harness`,
  CI folders, ...) always ask. A project's settings can tighten this, never loosen it.
- **Shell commands are read before they run**: compound commands are split, hidden commands inside `$(...)`
  and `bash -c` are found, risks are listed in the question, and secret environment variables are removed.
- **Untrusted content** (web pages, and files in folders you haven't trusted) is fenced as data, and after the
  agent has read it, blanket approvals pause.
- **Web pages** are fetched from public servers only, with the checked address connected to, redirects checked.
- **Secrets** are hidden from tool results and exports; an audit log, hooks of your own, and per-chat limits
  (calls, cost) are available. Commands can run in an OS sandbox on Linux and macOS (not on Windows).
- **What the agent writes down is marked.** Notes it saves, its progress journal and chat summaries record whether untrusted content had
  been read when they were written; those that were are loaded fenced and make the chat that reads them untrusted. Memory files and the
  journal are protected paths, and in a folder you haven't trusted, a project's own notes are read as information.
- **Undo is yours, not the model's.** `/undo` and `/rewind` are commands the model can't call; they never overwrite a file you changed
  since, and files changed by commands can't be undone (copies are kept only for `edit_file` and `write_file`).
- **Saved chats hold what the agent read**, in your user folder, with secrets hidden by shape and removed after 30 days; `--no-save` writes none.
- **Workflows add no way around the rules.** Sub-agents share your permissions, taint record and limits; a background command is
  `run_shell`, judged like any other; plan mode refuses changes in the permission layer and ends only with your answer; a skill is
  text, never a permission; the agent's questions are labelled, limited and warned about after untrusted reading.
- **Plugins are text only, and yours.** A plugin adds commands, skills, agents and styles; it can't run a program, add a hook or an
  MCP server, or change a permission. Only you install one, it never replaces a name already taken, and secret-looking option values
  are refused. Read a plugin before installing it: its text becomes instructions the agent follows.
- **MCP servers come only from your user settings.** Their tools always ask (a server's claim that a tool only reads is ignored), what
  they return is untrusted content unless you mark the server trusted, and a server gets a secret environment variable only if you name it.
- **A `settings.local.json` that git tracks** came with the repository: until you trust the folder it has a project file's limits.
- **A worktree separates files, not permissions**: commands run in one still reach the rest of your disk.
- **The web UI** (`harness --web`) listens on 127.0.0.1 only and needs a new key at every start, kept in a `SameSite=Strict`, `HttpOnly`
  cookie; it refuses requests that name another host or come from another site, and sends a Content-Security-Policy. Nothing the model
  writes runs in the page, and pictures in answers are never loaded. Approvals in the page are the terminal's, decided by the same rules.
- Details, and what each defense does *not* cover, are in [docs/security.md](docs/security.md).

Earlier basics still hold:
- By default every tool call that changes something (edits, writes, shell commands) asks for your
  approval first, showing a diff for file changes. Shell commands run with your rights (minus
  secret environment variables): read them before approving.
- API keys belong in environment variables or a git-ignored `.env` file; settings files that
  contain something that looks like a key are refused. A project's `.env` can set only the
  providers' API keys; every other name in it is ignored.
- A project's own settings (`<workspace>/.harness/settings.json`) can't set anything that runs a
  program (`status_line`; hooks only in a folder you trust), grant access or approvals, or switch
  a protection off. Settings that change where prompts are sent (`provider`, `base_url`) are
  shown as a warning at startup. Project commands and styles can't replace the built-in ones.

Use a dedicated workspace folder and don't point the agent at folders containing secrets.

See [docs/security.md](docs/security.md) for the threat model: what is protected, from whom,
and which defense covers which threat.

## Reporting a vulnerability
Please **don't open a public issue** for a security problem. Use GitHub's private
vulnerability reporting ("Security" tab → "Report a vulnerability") on
<https://github.com/havish-coder/agent-harness>. Include steps to reproduce and the version
or commit you tested.

## Supported versions
Only the latest release receives fixes while the project is below 1.0.
