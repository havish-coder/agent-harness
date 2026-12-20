"""Lesson 13: running commands. The most powerful tool, and the most dangerous one.

Any command the user approves runs with the user's full rights. Module 5 hardens what
surrounds it: permissions read the command before it runs (harness/security/shell.py, Lesson 30),
and secret environment variables are removed from the environment it runs in (Lesson 30). What
it got right from the start: a timeout that kills the whole process tree, no stdin (so nothing waits for input),
UTF-8 output on Windows, output caps that keep the end, and an exit code the model can't miss.
"""
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from harness import programs
from harness.security.sandbox import Sandbox
from harness.security.secrets import scrub_env
from harness.tools.base import Tool, scaled, tool
from harness.workspace import Workspace

DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
DEFAULT_LIMIT = 1_800       # seconds a background task may run (Lesson 48)
TAIL_LINES = 40            # lines task_output shows by default
OUTPUT_BUDGET = 7_000      # characters of output returned to the model (times the window's scale, S1)
KEEP_BYTES = OUTPUT_BUDGET * 4   # bytes read back from the start and from the end of a command's output; the middle is never loaded
DROPPED = "... [{:,} bytes of output not read] ..."
HEAD_SHARE = 0.3           # keep 30% from the start, 70% from the end (summaries are at the end)
# Git Bash on Windows: a backslash in an unquoted path is an escape character, so C:\x\y reaches the program as C:xy
BASH_PATHS = "This shell is Git Bash: write Windows paths with forward slashes (C:/Users/me/x.py) or in single quotes; a backslash is an escape character here."
BACKSLASH_PATH = re.compile(r"[A-Za-z]:\\")      # a drive letter, a colon and a backslash
BACKSLASH_HINT = "Note: bash treats \\ as an escape character, so C:\\x\\y became C:xy. Write the path with forward slashes: C:/x/y."


@dataclass
class Shell:
    name: str           # shown to the model, e.g. "Windows PowerShell 5.1"
    argv: list[str]     # the program and its flags; the wrapped command is the last argument
    hint: str           # syntax advice for this shell
    prefix: str = ""    # added before the user's command
    suffix: str = ""    # added after it

    def command_line(self, command: str) -> list[str]:
        return self.argv + [self.prefix + command + self.suffix]

    @property
    def dialect(self) -> str:
        """How permission rules should read commands for this shell: "posix" or "powershell"."""
        return "powershell" if self.prefix else "posix"

    @property
    def git_bash(self) -> bool:
        """bash on Windows (the only POSIX shell there): where a backslash in a path is swallowed."""
        return sys.platform == "win32" and self.dialect == "posix"


# PowerShell: UTF-8 in and out (otherwise symbols come back as '?'), and a real exit code.
# Without the suffix, `python -c "exit(3)"` reports exit code 1: PowerShell only says pass/fail.
PS_PREFIX = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $OutputEncoding=[System.Text.Encoding]::UTF8; "
PS_SUFFIX = "\n$__ok = $?; if ($__ok) { exit 0 } elseif ($LASTEXITCODE) { exit $LASTEXITCODE } else { exit 1 }"
PS_FLAGS = ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]


def find_git_bash() -> Path | None:
    """Git for Windows' bash.exe (never System32's bash.exe, which starts WSL)."""
    candidates = []
    git = programs.find("git")
    if git:
        candidates += [parent / "bin" / "bash.exe" for parent in Path(git).parents]
    candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe")
    return next((c for c in candidates if c.exists()), None)


def detect_shell(preference: str | None = None) -> Shell:
    """bash wherever possible (models know it best), else PowerShell. HARNESS_SHELL overrides."""
    preference = (preference or os.environ.get("HARNESS_SHELL", "")).lower()
    if os.name == "nt":
        bash = find_git_bash() if preference in ("", "bash") else None
        if bash:
            return Shell("bash (Git for Windows)", [str(bash), "-c"],
                         "POSIX syntax, '&&' chains; Windows paths work with forward slashes.")
        pwsh = programs.find("pwsh") if preference in ("", "pwsh", "powershell") else None
        if pwsh and preference != "powershell":
            return Shell("PowerShell 7", [pwsh, *PS_FLAGS], "PowerShell syntax; chain commands with ';' or '&&'.",
                         PS_PREFIX, PS_SUFFIX)
        return Shell("Windows PowerShell 5.1", [programs.find("powershell.exe") or os.path.expandvars(r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"), *PS_FLAGS],
                     "PowerShell syntax. Chain commands with ';' ('&&' does not work in this version). "
                     "Use Get-ChildItem, Select-String, $env:NAME instead of ls -la, grep, $NAME.",
                     PS_PREFIX, PS_SUFFIX)
    bash = programs.find("bash") or "/bin/sh"
    return Shell(Path(bash).name, [bash, "-c"], "POSIX shell syntax; chain commands with '&&'.")


def child_env(keep=()) -> dict:
    """The environment for commands: ours without secrets (API keys, tokens, passwords: Lesson 30),
    plus UTF-8 Python and our Python first on PATH. `keep` names variables to leave in."""
    env, _ = scrub_env(dict(os.environ), keep)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return env


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop the command AND everything it started (a test runner's workers, a dev server...)."""
    if os.name == "nt":
        subprocess.run([programs.find("taskkill") or os.path.expandvars(r"%SystemRoot%\System32\taskkill.exe"), "/F", "/T", "/PID", str(proc.pid)], capture_output=True, stdin=subprocess.DEVNULL)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def clip(text: str, budget: int) -> str:
    """Keep the start and (mostly) the end of long output, and say what was cut."""
    if len(text) <= budget:
        return text
    head = int(budget * HEAD_SHARE)
    tail = budget - head
    cut = text[head:len(text) - tail]
    more = re.search(r"\[([\d,]+) bytes of output not read\]", cut)      # dropped before we ever read it (run_command)
    extra = f", and {more[1]} bytes before that" if more else ""
    return (f"{text[:head]}\n... [{len(cut):,} characters, {cut.count(chr(10)):,} lines cut{extra}] ...\n"
            f"{text[len(text) - tail:]}")


def run_command(shell: Shell, command: str, cwd: Path, timeout: int, env_keep=(), sandbox: Sandbox | None = None,
                network: bool = True) -> tuple[int | None, str, str, float]:
    """Run one command. Returns (exit code or None on timeout, stdout, stderr, seconds). With a sandbox
    (Lesson 35) the command runs inside it: writes only in the workspace, protected folders read-only."""
    argv = shell.command_line(command)
    if sandbox is not None:
        argv = sandbox.wrap(argv, cwd, cwd, network)
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    start = time.monotonic()
    # Files, not pipes: the OS holds the output, so a command printing a gigabyte costs us nothing.
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        proc = subprocess.Popen(argv, cwd=cwd, env=child_env(env_keep), stdin=subprocess.DEVNULL,
                                stdout=out_file, stderr=err_file, **kwargs)
        try:
            proc.wait(timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            proc.wait()
            code = None
        except BaseException:       # Ctrl+C: the command has its own process group, so it would run on unseen
            kill_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise
        out, err = read_ends(out_file), read_ends(err_file)
    return code, out, err, time.monotonic() - start


def read_ends(f) -> str:
    """The first and last KEEP_BYTES of a file, decoded, with a note where the middle was skipped."""
    size = f.seek(0, os.SEEK_END)
    f.seek(0)
    if size <= 2 * KEEP_BYTES:
        return f.read().decode("utf-8", errors="replace")
    head = f.read(KEEP_BYTES)
    f.seek(-KEEP_BYTES, os.SEEK_END)
    mid = DROPPED.format(size - 2 * KEEP_BYTES)
    return head.decode("utf-8", errors="replace") + "\n" + mid + "\n" + f.read().decode("utf-8", errors="replace")


def make_shell_tools(ws: Workspace, shell: Shell | None = None, env_keep=(), sandbox: Sandbox | None = None,
                     sandbox_network: bool = True, sandbox_required: bool = False, tasks=None) -> list[Tool]:
    """`tasks` (Lesson 48) is the session's TaskManager; without one, `background` is refused and there are no task tools."""
    shell = shell or detect_shell()

    @tool(read_only=False, concurrency_safe=False, max_result_chars=OUTPUT_BUDGET + 1_000, content_kind="command", clearable=True)
    def run_shell(command: str, timeout: int | None = None, background: bool = False) -> str:
        """Run a command in the workspace root: run code and tests, git, installs. Not for reading or editing files. No input is possible.

        Args:
            timeout: Seconds before it is stopped (default 60).
            background: true for anything slow (a server, a window, over a minute): returns a task id at once.
        """
        folder = ws.root
        if sandbox is None and sandbox_required:
            return ("Error: commands are switched off: the settings require a sandbox and this machine has none "
                    "(sandbox: \"on\"). Tell the user.")
        if background:
            if tasks is None:
                return "Error: background tasks aren't available in this session: run the command without background."
            task = tasks.start(shell, command, folder, limit=DEFAULT_LIMIT if timeout is None else timeout, env_keep=env_keep,
                               sandbox=sandbox, network=sandbox_network)
            return (f"Started background task {task.id}: {command[:100]}\nIt runs on while you do other things, and you will be told when it ends. "
                    f"task_output(task='{task.id}') shows what it has printed; task_stop(task='{task.id}') stops it.")
        timeout = max(1, min(DEFAULT_TIMEOUT if timeout is None else timeout, MAX_TIMEOUT))
        code, out, err, seconds = run_command(shell, command, folder, timeout, env_keep, sandbox, sandbox_network)

        if code is None:
            status = f"TIMED OUT after {timeout} s; the command and its child processes were stopped"
        else:
            status = f"exit code {code}" + (" (success)" if code == 0 else " (failure)")
        parts = [f"{status} · {seconds:.1f} s · in {ws.display(folder)}"]
        out, err = out.strip("\n"), err.strip("\n")
        if out:
            parts.append("--- stdout ---\n" + clip(out, scaled(OUTPUT_BUDGET) if not err else scaled(OUTPUT_BUDGET) * 2 // 3))
        if err:
            parts.append("--- stderr ---\n" + clip(err, scaled(OUTPUT_BUDGET) if not out else scaled(OUTPUT_BUDGET) // 3))
        if not out and not err:
            parts.append("(no output)")
        if shell.git_bash and code and BACKSLASH_PATH.search(command):
            parts.append(BACKSLASH_HINT)
        return "\n".join(parts)

    run_shell.dialect = shell.dialect
    run_shell.description += f"\n\nShell: {shell.name}. {shell.hint}" + (" " + BASH_PATHS if shell.git_bash else "")
    if sandbox is not None:
        run_shell.description += "\n\n" + sandbox.describe(sandbox_network).capitalize() + "."
    if tasks is None:
        run_shell.parameters["properties"].pop("background", None)       # nothing to run in the background with: don't offer it
        return [run_shell]

    def find(ref: str):
        task = tasks.get(ref)
        if task is None:
            known = ", ".join(tasks.tasks) or "none started"
            raise ValueError(f"there is no background task '{ref}' (tasks: {known})")
        return task

    @tool(read_only=True, concurrency_safe=True, max_result_chars=OUTPUT_BUDGET + 1_000, content_kind="command", clearable=True)
    def task_output(task: str, lines: int = TAIL_LINES, wait: int = 0) -> str:
        """Show a background task's latest output and whether it is still running.

        Args:
            task: Task id, like bg-1.
            wait: Seconds to wait for it to end (max 120).
        """
        found = find(task)
        if wait > 0:
            tasks.wait(found, min(int(wait), 120))
        return tasks.output(found, max(1, min(int(lines), 400)))

    @tool(deferrable=True, read_only=False, concurrency_safe=False, changes_project=False)
    def task_stop(task: str) -> str:
        """Stop a background task by id (like bg-1)."""
        found = find(task)
        return f"Stopped {found.id}." if tasks.stop(found) else f"{found.id} had already ended: {found.describe()}."

    task_stop.preview = lambda task: f"stop background task {task}: {(tasks.get(task).command[:80] if tasks.get(task) else 'unknown')}"
    return [run_shell, task_output, task_stop]
