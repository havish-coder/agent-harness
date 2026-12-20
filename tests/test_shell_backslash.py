"""Git Bash on Windows swallows a backslash in a path: the tool says so up front, and again when a command with such a path fails."""
import sys

import pytest

from harness.tools.shell import BACKSLASH_HINT, BASH_PATHS, Shell, make_shell_tools
from harness.workspace import Workspace

# Python stands in for the shell: the command is Python code. A prefix makes the Shell read as PowerShell, a plain one as bash.
BASH = Shell("bash (Git for Windows)", [sys.executable, "-c"], "")
POWERSHELL = Shell("PowerShell 7", [sys.executable, "-c"], "", prefix="\n")


def tool(tmp_path, shell, platform, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    return make_shell_tools(Workspace(tmp_path), shell)[0]


def test_the_description_names_the_escape_only_for_bash_on_windows(tmp_path, monkeypatch):
    assert BASH_PATHS in tool(tmp_path, BASH, "win32", monkeypatch).description
    assert BASH_PATHS not in tool(tmp_path, POWERSHELL, "win32", monkeypatch).description
    assert BASH_PATHS not in tool(tmp_path, BASH, "linux", monkeypatch).description


@pytest.mark.parametrize("command, hinted", [
    ("import sys; print(r'C:\\Users\\x'); sys.exit(1)", True),       # fails, backslash path
    ("import sys; print(r'C:\\Users\\x')", False),                   # passes
    ("import sys; print('C:/Users/x'); sys.exit(1)", False),         # fails, forward slashes
])
def test_the_hint_follows_a_failing_command_with_a_backslash_path(tmp_path, monkeypatch, command, hinted):
    assert (BACKSLASH_HINT in tool(tmp_path, BASH, "win32", monkeypatch).fn(command)) is hinted


def test_powershell_and_other_platforms_get_no_hint(tmp_path, monkeypatch):
    command = "import sys; print(r'C:\\Users\\x'); sys.exit(1)"
    assert BACKSLASH_HINT not in tool(tmp_path, POWERSHELL, "win32", monkeypatch).fn(command)
    assert BACKSLASH_HINT not in tool(tmp_path, BASH, "linux", monkeypatch).fn(command)
