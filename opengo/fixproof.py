"""Proof that a fix works: the same test command failed before the change and passes after it, with the same tests.

A model says "fixed, all tests pass" whether or not it is so. The harness sees every test command the model runs, so it can tell without asking
the model for anything (a small model rarely calls a tool that only reports). `FixProof` is the memory of one request:

- `ran` is told about every command. One that ran tests and failed is remembered with why it failed and a hash of each test file;
- `edited` is told about every file the model wrote;
- `pending` is the command whose last result no longer counts, because code changed after it: the session runs it again before the answer stands;
- `verdict` says "proved" or "not proved", and why.

A good model often edits first and tests afterwards, so no failure is ever seen. `without_fix` then finds out what the test says about the code as it was: in a
throwaway copy of the project it runs the test with the fix, and again with the agent's files put back.

What "proved" does not say: that the test covers the whole bug, or that nothing else broke. See ADR 0081.
"""
import hashlib
import os
import re
import shutil
import tempfile
from collections.abc import Callable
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
ELSEWHERE = re.compile(r"""(?:^|[\s"'=:])(?:/|~|[A-Za-z]:[\\/])|\.\.""")      # an absolute path or "..": in the copy it would still test the real project
MAX_COPY_FILES, MAX_COPY_BYTES = 3_000, 50_000_000
SLOW = 20.0                          # seconds: a slower test command isn't run twice more just to look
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


def copy_project(root: Path, to: Path) -> bool:
    """The project without its dependencies, caches, links and .env files; False when it is too big to copy."""
    files = size = 0
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not Path(folder, d).is_symlink()]
        target = to / Path(folder).relative_to(root)
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            path = Path(folder, name)
            if path.is_symlink() or not path.is_file() or name.startswith(".env"):
                continue
            files, size = files + 1, size + path.stat().st_size
            if files > MAX_COPY_FILES or size > MAX_COPY_BYTES:
                return False
            shutil.copy2(path, target / name)
    return True


def without_fix(root: Path, originals: dict[Path, bytes | None], run: Callable[[Path], str]) -> tuple[str, str] | None:
    """("proved" or "not proved", why): does the test that passes now fail on the code as it was? `originals`: the files the agent wrote, before it did (None:
    a new file). Tests stay as they are now. None when the copy can't tell: the test doesn't pass there even with the fix, so its failure would mean nothing."""
    code = {p.relative_to(root): old for p, old in originals.items() if p.is_relative_to(root) and not is_test_file(p.relative_to(root).as_posix())}
    if not any(old is not None for old in code.values()):
        return None                                                     # only new files: there was no code to be wrong
    with tempfile.TemporaryDirectory(prefix="harness-fix-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp, root.name or "project")
        try:
            if not copy_project(root, copy) or judge(run(copy)) != "passed":
                return None
            for rel, old in code.items():
                if old is None:
                    (copy / rel).unlink(missing_ok=True)
                else:
                    (copy / rel).write_bytes(old)
            for cache in list(copy.rglob("__pycache__")):               # Python compares time and size only: a quick swap could run the fixed code again
                shutil.rmtree(cache, ignore_errors=True)
            result = run(copy)
        except OSError:
            return None
    got = judge(result)
    if got == "failed":
        return "proved", f"without the fix: {reason(result)}; with it the test passes"
    return ("not proved", "it also passes in a copy without the fix, so it may not cover the bug") if got == "passed" else None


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

    passing: str = ""                                        # a test command that passed after code was changed, when none had failed before

    def ran(self, command: str, result: str, root: Path, reads: int = 0) -> None:
        """A command ran in this request. Only one that ran tests says anything."""
        got = judge(result) if is_test_command(command) else None
        if got == "passed" and not self.command:
            quick = re.search(r"· ([\d.]+) s ·", result)
            self.passing, self.reads = command if self.changed and not (quick and float(quick[1]) > SLOW) else "", reads
            return
        if got is None:
            self.stale = self.stale or self.state == "failed"               # another command may have changed files
            return
        if not self.command:
            self.command, self.why, self.tests, self.original = command, reason(result), test_hashes(root), not self.changed
        elif command != self.command:
            return
        self.state, self.stale, self.reads = got, False, reads
        self.last_why = reason(result) if got == "failed" else ""

    def edited(self, path: str) -> None:
        self.stale, self.passing = True, ""
        if not is_test_file(path):
            self.touched = self.touched or bool(self.command)
            if path not in self.changed:
                self.changed.append(path)

    def pending(self) -> str | None:
        """The test command to run again: it failed, code was changed after that, and its last result is older than the last change."""
        return self.command if self.command and self.touched and self.stale and not self.given_up else None

    def unshown(self) -> str | None:
        """A test command that passes now and was never seen to fail on the user's own code: `without_fix` can find out. None when there is none, or when it
        names a place outside the project."""
        later = self.command if self.touched and not self.original and self.state == "passed" and not self.stale else ""
        command = self.passing or later
        return command if command and not ELSEWHERE.search(command) else None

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
