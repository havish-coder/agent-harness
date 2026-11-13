"""Scale S3: the five graph questions as tools, so the model asks for a few lines instead of reading whole files.

The index is brought up to date lazily: before a question, unless it was updated in the last two seconds (a model that asks three
things in a row pays for one refresh, and a file the agent just edited is in the index by its next question). The same tools are
what `harness graph serve` offers over MCP (`server.py`).
"""
import threading
import time
from contextlib import closing
from pathlib import Path

from harness.graph import query
from harness.graph.index import connect, update
from harness.tools.base import Tool, tool
from harness.tools.fs import as_workspace
from harness.workspace import Workspace

REFRESH_SECONDS = 2


def make_graph_tools(workspace: Path | Workspace) -> list[Tool]:
    ws = as_workspace(workspace)
    lock, last = threading.Lock(), [float("-inf")]

    def ask(question, *args):
        with lock:                                         # tools may run on several threads; one refresh at a time
            if time.monotonic() - last[0] > REFRESH_SECONDS:
                update(ws.root)
                last[0] = time.monotonic()
        with closing(connect(ws.root)) as con:
            return question(con, *args)

    # content_kind "file": signatures and docstrings are text from your files, fenced like read_file's output.
    flags = {"read_only": True, "concurrency_safe": True, "clearable": True, "content_kind": "file"}

    @tool(**flags)
    def context_for(task: str, n: int = 8) -> str:
        """Start here to find where something is: the files and line ranges most relevant to a task described in words, best first.
        Then read_file just those ranges. Cheaper than grep and reading whole files.

        Args:
            task: What you are looking for, e.g. "retry after a rate limit" or "where the token count is estimated".
            n: How many files to return.
        """
        return ask(query.context_for, task, n)

    @tool(**flags)
    def find_symbol(name: str) -> str:
        """Where a function, class or method is defined: path:line, kind and signature. Exact names first, then partial matches.

        Args:
            name: The symbol's name, e.g. "estimate_tokens" or "Session.build_prompt".
        """
        return ask(query.find_symbol, name)

    @tool(**flags, deferrable=True)
    def read_symbol(name: str) -> str:
        """Read one function, class or method by name, with numbered lines, without the rest of its file.

        Args:
            name: The symbol's name, e.g. "estimate_tokens" or "Session.build_prompt".
        """
        return ask(query.read_symbol, ws, name)

    @tool(**flags, deferrable=True)
    def related(path: str) -> str:
        """What a file imports, which files import it, and which files use the functions and classes it defines.

        Args:
            path: File path relative to the workspace root.
        """
        return ask(query.related, path)

    @tool(**flags, deferrable=True)
    def repo_map(budget_tokens: int = 1500) -> str:
        """A map of the project: the files other files depend on most, each with its top-level functions and classes.

        Args:
            budget_tokens: About how many tokens the map may take.
        """
        return ask(query.repo_map, budget_tokens)

    return [context_for, find_symbol, read_symbol, related, repo_map]
