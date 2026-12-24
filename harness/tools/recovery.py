"""Stage H: the way out of trouble, as tools the model chooses (it used to be the harness's forced retries).

A plan is built in one request, the model keeps its own todo list. When it fails it can ask the harness for help (`harness_help`: which tool fits what went
wrong) and use: `search_error` (look the error up, only its cleaned words leave), `undo_file` (put a file back as it was before the model's last change),
`start_over` (a fresh chat from the build request) and `check_command` (run `python FILE.py ARGS` in a clean copy of the folder and judge it, as the
harness's own proofs do). The session wires what needs it (the chat, the web, the permissions) as callbacks.
"""
import re
from collections.abc import Callable

from harness.proofs import Bench, Declined, parse_proof
from harness.tools.base import Tool, tool
from harness.tools.edit import digest

NAMES = ("search_error", "undo_file", "start_over", "check_command")      # the tools harness_help makes visible
HELP_MARK = "Harness help:"
# (tool, words in the problem that bring its line first, the line)
ADVICE = (
    ("search_error", r"same|again|twice|error|exception|traceback",
     "search_error(error): the same error again: look it up, then change your approach; don't repeat the same fix."),
    ("undo_file", r"broke|broken|worse|undo|revert",
     "undo_file(path): a file you made worse: put it back as it was before your last change to it."),
    ("start_over", r"circles|lost|loop|confus|forgot|start over",
     "start_over(what_went_wrong): going round in circles, or lost: the chat is cut back to the build request; your files and todo list stay."),
    ("check_command", r"work|really|correct|verify|sure",
     "check_command(command, expect): is it really working? Runs `python FILE.py ARGS` in a clean copy of the folder and judges it."),
    ("todo_write", r"left|next|todo|done", "your todo list (todo_write): what is left."),
)
SYNTAX_LINE = "a syntax error: fix that exact line (read the file first) and nothing else."
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".harness"}
MAX_PY, MAX_PY_BYTES = 200, 1_000_000
NOT_RUN = ("Error: check_command runs only `python FILE.py ARG...` (joined with && if needed): a .py file of this folder or one folder down, "
           "no -c or -m, no | ; > < ` $ ( ) .. or absolute paths. Use run_shell for anything else.")


def playbook(have: set[str], focus: str) -> str:
    """The tools that fit, one line each, the ones that match `focus` (the problem, the last failure) first."""
    rows = [(not re.search(rx, focus, re.I), line) for name, rx, line in ADVICE if name in have]
    rows.sort(key=lambda row: row[0])                              # stable: the matching ones first, in the order above
    lines = [line for _, line in rows]
    if "syntax" in focus.lower():
        lines.insert(0, SYNTAX_LINE)
    return f"{HELP_MARK} pick the tool that fits what went wrong.\n" + "\n".join(f"- {line}" for line in lines)


class Undo:
    """Stands in for the file history in the edit tools: remembers each file as it was before the last write (and what the write left), then passes it on."""

    def __init__(self, ws, inner=None):
        self.ws, self.inner, self.before = ws, inner, {}
        self.first: dict = {}                 # this request's files as they were before the agent's first write (None: it wasn't there): fixproof.py

    def record(self, p, before, after, tool, created_dirs=()):
        self.before[p] = (before, digest(after))
        self.first.setdefault(p, before)
        return self.inner.record(p, before, after, tool, created_dirs) if self.inner else True

    def restore(self, path: str) -> str:
        p = self.ws.path(path)
        name = self.ws.display(p)
        if p not in self.before:
            return f"Error: no change to {name} was made in this session, so there is nothing to undo."
        before, after = self.before[p]
        if before is None:
            return f"Error: {name} didn't exist before your write, so there is no earlier version: write it again, or leave it."
        now = p.read_bytes() if p.is_file() else None
        if now is None or digest(now) != after:
            return f"Error: {name} changed since your last write (by the user or another program), so it is not put back."
        if self.inner:
            self.inner.record(p, now, before, "undo_file")             # /undo stays right
        p.write_bytes(before)
        del self.before[p]
        self.ws.reads.pop(p, None)                                     # the harness wrote it: the model must read it again
        return f"Put {name} back as it was before your last change to it. Read it again before you edit it."


def py_files(ws) -> list[str]:
    """The .py files of the folder and one level down, as a proof names them (a clean copy is made of these)."""
    folders = [ws.root, *sorted(d for d in ws.root.iterdir() if d.is_dir() and not d.is_symlink() and d.name not in SKIP_DIRS and not d.name.startswith("."))]
    found = [f for d in folders for f in sorted(d.glob("*.py")) if f.is_file() and not f.is_symlink() and f.stat().st_size <= MAX_PY_BYTES]
    return [f.relative_to(ws.root).as_posix() for f in found][:MAX_PY]


def run_check(ws, command: str, expect: str, allow: Callable[[str], bool]) -> str:
    """Run the command the way a harness proof runs (a fresh folder, no shell) and say what happened. `allow(command)`: may it run?"""
    files = py_files(ws)
    proof = parse_proof("", command.strip(), expect, files)
    if proof is None:
        return NOT_RUN
    try:
        with Bench(ws, files) as bench:
            result = bench.check(proof, lambda _proof, text: allow(text))
    except Declined:
        return "Error: the command isn't allowed here (a rule says no, or the sandbox is on): check it with run_shell instead."
    if result.verdict == "proved":
        head = "PASSED: it did what was expected."
    elif result.verdict == "failed":
        head = f"FAILED: {result.why}."
    else:
        head = "RAN: exit 0, no error." + (" (what you expect isn't one the harness can judge: use `prints TEXT`, `creates PATH` or `page shows TEXT`)"
                                           if expect and not proof.kind else "") + (f" {result.why}" if result.why else "")
    return f"{head}\nOutput:\n{result.output[-1_500:] or '(none)'}"


def make_recovery_tools(ws, undo: Undo, help: Callable[[str], str], search: Callable[[str, str], str], allow: Callable[[str], bool],
                        over: Callable[[str], str]) -> list[Tool]:

    @tool(read_only=True)
    def harness_help(problem: str = "") -> str:
        """Ask the harness for help when you are stuck, lost, or the same error keeps coming back. It lists the tools that fit and when to use each.

        Args:
            problem: what is wrong, in a few words (optional).
        """
        return help(problem)

    @tool(read_only=False, changes_project=False, deferrable=True, subject=None, content_kind="web", clearable=True)
    def search_error(error: str, command: str = "") -> str:
        """Look an error up on the web. Only the error's own words are sent, never paths, names or values. Use it when the same error comes back.

        Args:
            error: the error text, e.g. the last lines of a traceback.
            command: the command that gave it (optional).
        """
        return search(error, command)

    @tool(destructive=True, deferrable=True)
    def undo_file(path: str) -> str:
        """Put a file back as it was before your last change to it. Use it when a change made things worse. A file you created can't be put back.

        Args:
            path: the file.
        """
        return undo.restore(path)

    @tool(read_only=True, deferrable=True)      # ponytail: it changes the chat, not a file or the world, so it doesn't ask
    def start_over(what_went_wrong: str) -> str:
        """Start again with a fresh chat: it is cut back to the build request, your files and todo list stay. Use it when you are going round in circles.

        Args:
            what_went_wrong: what you tried and why it didn't work, so the next try is different.
        """
        return over(what_went_wrong)

    @tool(read_only=False, changes_project=False, deferrable=True, content_kind="command")
    def check_command(command: str, expect: str = "") -> str:
        """Check that a program really works: runs `python FILE.py ARGS` in a clean copy of the folder (several joined with &&) and judges it.

        Args:
            command: e.g. `python app.py add milk`.
            expect: what it must show: `prints TEXT`, `creates PATH` or `page shows TEXT` (optional: then only the exit code counts).
        """
        return run_check(ws, command, expect, allow)

    return [harness_help, search_error, undo_file, start_over, check_command]
