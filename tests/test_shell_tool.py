"""Lesson 13: the shell tool reports exit codes, keeps the end of long output, and enforces timeouts."""
import sys
import tempfile
import time

import pytest

from harness.tools.shell import (
    DROPPED,
    KEEP_BYTES,
    OUTPUT_BUDGET,
    clip,
    detect_shell,
    make_shell_tools,
    read_ends,
)
from harness.workspace import Workspace

PY = f'"{sys.executable}"' if " " in sys.executable else sys.executable
if detect_shell().name.startswith(("PowerShell", "Windows PowerShell")):
    PY = "& " + PY          # PowerShell needs the call operator for a quoted program path


@pytest.fixture
def run(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "hello.txt").write_text("hi", encoding="utf-8")
    shell = {t.name: t for t in make_shell_tools(Workspace(tmp_path))}["run_shell"]
    return shell.fn


def py(code: str) -> str:
    return f"{PY} -c \"{code}\""


def test_success_and_output(run):
    out = run(command=py("print('hello')"))
    assert out.startswith("exit code 0 (success)")
    assert "--- stdout ---\nhello" in out


def test_real_exit_codes_and_stderr(run):
    out = run(command=py("import sys; print('oops', file=sys.stderr); sys.exit(3)"))
    assert out.startswith("exit code 3 (failure)")
    assert "--- stderr ---\noops" in out


def test_utf8_output(run):
    assert "café ✓" in run(command=py("print('caf\\u00e9 \\u2713')"))


def test_runs_in_the_workspace_root(run):
    out = run(command=py("import os; print(sorted(os.listdir()))"))
    assert "['sub']" in out and "in ." in out


def test_no_stdin(run):
    out = run(command=py("input('password: ')"))
    assert "EOFError" in out and "exit code 1" in out


def test_timeout_kills_the_command(run):
    start = time.monotonic()
    out = run(command=py("import time; time.sleep(30)"), timeout=2)
    assert out.startswith("TIMED OUT after 2 s")
    assert time.monotonic() - start < 15


def test_no_output(run):
    assert run(command=py("pass")).endswith("(no output)")


def test_clip_keeps_more_of_the_end():
    text = "".join(f"line {i}\n" for i in range(5000))
    out = clip(text, 1000)
    assert out.startswith("line 0\n") and out.rstrip().endswith("line 4999")
    head, _, tail = out.partition("... [")
    assert len(tail) > 2 * len(head)
    assert len(clip("short", OUTPUT_BUDGET)) == 5


def test_description_names_the_shell(tmp_path):
    tool = make_shell_tools(Workspace(tmp_path))[0]
    assert "Shell: " in tool.description
    assert not tool.is_read_only({"command": "ls"})      # every command needs approval (for now)


def test_interrupt_kills_the_command(tmp_path, monkeypatch):
    import subprocess

    from harness.tools import shell as shell_mod
    made = []

    class Interrupting(subprocess.Popen):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

        def wait(self, timeout=None):       # stands in for the user pressing Ctrl+C one second in
            if timeout is not None and timeout > 5:
                try:
                    super().wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                raise KeyboardInterrupt
            return super().wait(timeout=timeout)

        def communicate(self, *a, **k):
            return self.wait(timeout=k.get("timeout") or 60)

    monkeypatch.setattr(shell_mod.subprocess, "Popen", Interrupting)
    with pytest.raises(KeyboardInterrupt):
        shell_mod.run_command(detect_shell(), py("import time; time.sleep(30)"), tmp_path, 60)
    deadline = time.monotonic() + 5
    while made[0].poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    assert made[0].poll() is not None


def test_huge_output_is_not_held_in_memory(run):
    import tracemalloc
    tracemalloc.start()
    start = time.monotonic()
    out = run(command=py("for i in range(400000): print(i, 'x' * 90)"), timeout=60)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 50_000_000 and time.monotonic() - start < 10
    assert "\n0 xxx" in out and "399999 xxx" in out        # the start and the end survive
    assert "cut" in out and len(out) < OUTPUT_BUDGET + 1_000


def test_read_ends_splits_a_multibyte_character_at_the_cut():
    data = b"a" * (KEEP_BYTES - 1) + "日".encode() + b"b" * (2 * KEEP_BYTES)     # 日 is 3 bytes: it straddles the cut
    with tempfile.TemporaryFile() as f:
        f.write(data)
        out = read_ends(f)
    assert DROPPED.format(len(data) - 2 * KEEP_BYTES) in out
    assert "�" in out                                    # the broken character shows as the replacement mark, not a crash


def test_exactly_two_keep_budgets_is_whole_and_one_more_byte_is_cut():
    with tempfile.TemporaryFile() as f:
        f.write(b"x" * (2 * KEEP_BYTES))
        whole = read_ends(f)
    assert len(whole) == 2 * KEEP_BYTES and "bytes of output not read" not in whole
    with tempfile.TemporaryFile() as f:
        f.write(b"x" * (2 * KEEP_BYTES + 1))
        cut = read_ends(f)
    assert DROPPED.format(1) in cut


def test_stderr_gets_the_same_head_and_tail_cut(run):
    out = run(command=py("import sys; sys.stderr.write('e'*200000)"))
    assert "--- stderr ---" in out and "cut" in out
    assert "e" * 200_000 not in out and len(out) < OUTPUT_BUDGET + 1_000
