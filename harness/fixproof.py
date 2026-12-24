"""Proof that a fix works: the same test command failed before the change and passes after it, with the same tests.

A model says "fixed, all tests pass" whether or not it is so. The harness sees every test command the model runs, so it can tell without asking
the model for anything (a small model rarely calls a tool that only reports). `FixProof` is the memory of one request:

- `ran` is told about every command. One that ran tests and failed is remembered with why it failed and a hash of each test file;
- `edited` is told about every file the model wrote;
- `pending` is the command whose last result no longer counts, because code changed after it: the session runs it again before the answer stands;
- `verdict` says "proved" or "not proved", and why.

What "proved" does not say: that the test covers the whole bug, or that nothing else broke. See ADR 0081.
"""
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

RUNNER = re.compile(r"""^\s*(?:cd\s+[^&|;<>`$]+&&\s*)?(?:\w+=\S+\s+)*                      # cd folder &&, NAME=value
    (?:(?:\S*python[\d.]*(?:\.exe)?|py)\s+(?:-(?!m\b)[\w.]+\s+)*(?:-m\s+(?:pytest|unittest)\b|\S*(?:test_\w*|\w*_tests?|tests?)\.py\b)
     |(?:uv\s+run\s+)?pytest\b | (?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b | node\s+(?:\S+\s+)*--test\b | npx\s+(?:jest|vitest)\b
     |go\s+test\b | cargo\s+test\b | dotnet\s+test\b | (?:mvn|gradle|\./gradlew)\s+(?:\S+\s+)*test\b | make\s+(?:test|check)\b)""", re.X)
HIDES_EXIT = re.compile(r"\||;|\n|(?<!&)&(?![&>\d])|&&\s*(?:echo|true)\b")      # the exit code would be another command's
# A failure of the command, not of a test; and a success that tested nothing.
NOT_RUN = re.compile(r"No module named '?(?:pytest|unittest|tests?\b|test_)|Ran 0 tests|no tests ran|NO TESTS RAN|No tests? found|no test files|collected 0 items"
                     r"|command not found|is not recognized as|can't open file|No such file or directory: '?\S*test|file or directory not found|Missing script", re.I)
REASONS = (re.compile(r"^E\s+(\S.*)"), re.compile(r"^((?:\w+\.)*\w*(?:Error|Exception)\b.*)"), re.compile(r"^(.*(?:\bexpected\b|\bassert|--- FAIL|not ok).*)", re.I))
TEST_FOLDERS = {"test", "tests", "spec", "specs", "__tests__"}
TEST_NAME = re.compile(r"(?:^|[._-])(?:tests?|spec)(?:[._-]|$)|\wTests?\.\w+$")
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".harness", "dist", "build", "target"}
CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f]")
MAX_FILES = 500                      # test files hashed: a bigger project is checked on its first 500


def line(data: tuple[str, str, str]) -> str:
    """The verdict as every interface shows it, after the answer."""
    command, verdict, why = data
    return f"{'✓ Proved' if verdict == 'proved' else '✗ Not proved'}: `{command}`: {why}"


def is_test_command(command: str) -> bool:
    """A command that runs tests, and whose exit code is theirs."""
    return bool(RUNNER.match(command)) and not HIDES_EXIT.search(command.replace("2>&1", ""))


def is_test_file(path: str) -> bool:
    *folders, name = re.split(r"[\\/]+", path)
    return bool(TEST_FOLDERS & {f.lower() for f in folders}) or bool(TEST_NAME.search(name))


def test_hashes(root: Path) -> dict[str, str]:
    """The project's test files, each with a hash of what is in it."""
    found: dict[str, str] = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(folder, name)
            rel = path.relative_to(root).as_posix()
            if name.endswith((".pyc", ".log")) or not is_test_file(rel):
                continue
            try:
                found[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            if len(found) >= MAX_FILES:
                return found
    return found


def judge(result: str) -> str | None:
    """"failed" or "passed" for the result of a test command; None when no test ran."""
    status = re.match(r"exit code (-?\d+)", result)
    if status is None or NOT_RUN.search(result) or status[1] in ("126", "127", "9009"):
        return None
    if status[1] != "0":
        return "failed"
    return None if re.search(r"\b\d+ skipped\b", result) and not re.search(r"\b\d+ passed\b", result) else "passed"


def reason(result: str) -> str:
    """The line that says best why the test failed. It is shown in a terminal: no control characters."""
    lines = [y for x in result.splitlines() if (y := CONTROL.sub("", x).strip())]
    for pattern in REASONS:
        if found := next((m for x in lines if (m := pattern.match(x))), None):
            return found[1][:160]
    return (lines[-1] if len(lines) > 1 else "it exited with an error")[:160]


@dataclass
class FixProof:
    command: str = ""                                        # the test command that failed first
    why: str = ""                                            # why it failed then
    tests: dict[str, str] = field(default_factory=dict)      # the test files then: path -> hash
    original: bool = True                                    # it failed on the user's code, before the model had changed any
    state: str = ""                                          # its latest result: "failed" or "passed"
    last_why: str = ""
    stale: bool = False                                      # something changed since that result
    reads: int = 0                                           # untrusted reads when it was last run (security/taint.py)
    changed: list[str] = field(default_factory=list)         # code files the model wrote in this request
    touched: bool = False                                    # one of them after the failure
    given_up: bool = False                                   # the harness couldn't get a result from it: it isn't tried again in this request

    def ran(self, command: str, result: str, root: Path, reads: int = 0) -> None:
        """A command ran in this request. Only one that ran tests says anything."""
        got = judge(result) if is_test_command(command) else None
        if got is None or (not self.command and got == "passed"):
            self.stale = self.stale or self.state == "failed"               # another command may have changed files
            return
        if not self.command:
            self.command, self.why, self.tests, self.original = command, reason(result), test_hashes(root), not self.changed
        elif command != self.command:
            return
        self.state, self.stale, self.reads = got, False, reads
        self.last_why = reason(result) if got == "failed" else ""

    def edited(self, path: str) -> None:
        self.stale = True
        if not is_test_file(path):
            self.touched = self.touched or bool(self.command)
            if path not in self.changed:
                self.changed.append(path)

    def pending(self) -> str | None:
        """The test command to run again: it failed, code was changed after that, and its last result is older than the last change."""
        return self.command if self.command and self.touched and self.stale and not self.given_up else None

    def verdict(self, root: Path) -> tuple[str, str, str] | None:
        """(command, "proved" or "not proved", why). None when there is nothing to say: no test failed, or no code was changed after it."""
        if not self.command or not self.touched:
            return None
        if self.stale:
            return self.command, "not proved", "it was not run again after the last change"
        if self.state == "failed":
            return self.command, "not proved", f"it still fails: {self.last_why}"
        now = test_hashes(root)
        if other := [p for p, h in self.tests.items() if now.get(p) != h]:
            return self.command, "not proved", f"it passes now, but {', '.join(other[:3])} changed after it failed: compare the test"
        if not self.original:
            return self.command, "not proved", "it passes now, but it first failed after the code had been changed, so it doesn't show the old bug"
        return self.command, "proved", f"before the fix: {self.why}; it passes now and the tests are unchanged"
