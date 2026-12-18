"""'Stuck' is the same ERROR coming back, not the same arguments: a small model rewrites its code and gets the same failure."""
import pytest

from harness import cli
from harness.agent import MAX_SAME_ERROR, SAME_ERROR_NOTE, Agent
from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.security.taint import fence
from harness.stuck import failure_signature
from harness.tools.base import tool
from tests.test_proof_flow import WATCH, drive, program, step

# --- the signature ------------------------------------------------------------------------------------------------------------------

EDITED = "Edited a.py (1 line changed). SYNTAX ERROR in a.py, line 12: invalid syntax (expected ':'). Fix this first."


def test_what_is_a_failure():
    assert failure_signature("read_file", "def f(): pass") is None
    assert failure_signature("write_file", "Created a.py (3 lines). a.py has no syntax errors.") is None
    assert failure_signature("run_shell", "exit code 0 (success) · 0.1 s · in .\n(no output)") is None
    assert failure_signature("read_file", "Error: no such file") == "error: no such file"
    assert failure_signature("write_file", EDITED) == "syntax error line 12: invalid syntax (expected ':'). fix this first."      # inside an "Edited ..." result
    assert failure_signature("read_file", fence("Error: no such file", "file")) == "error: no such file"      # fenced results are read unfenced
    shell = "exit code 1 (failure) · 0.3 s · in .\n--- stderr ---\nTraceback\n  File \"a.py\", line 3\nValueError: bad value"
    assert failure_signature("run_shell", shell) == "exit 1: valueerror: bad value"
    assert failure_signature("run_shell", "TIMED OUT after 5 s; stopped").startswith("timeout")
    assert failure_signature("read_file", shell) is None                  # only run_shell has an exit code


def test_what_changes_between_attempts_is_taken_out():
    a = failure_signature("read_file", r"Error: no C:\Users\bob\tmpab12cd\x.py after 12345 ms (id 0xdeadbeef)")
    b = failure_signature("read_file", "Error: no /home/al/proj/tmpzz9/x.py after 99999 ms (id 0x1234)")
    assert a == b == "error: no <path> after N ms (id <id>)"
    assert failure_signature("read_file", "Error: bad value 42") != failure_signature("read_file", "Error: bad value 43")      # small numbers matter


def test_line_numbers_are_kept_inside_a_request_and_dropped_between_tries():
    other = EDITED.replace("line 12", "line 30")
    assert failure_signature("write_file", EDITED) != failure_signature("write_file", other)
    assert failure_signature("write_file", EDITED, lines=False) == failure_signature("write_file", other, lines=False)
    assert "line N" in failure_signature("write_file", EDITED, lines=False)


# --- inside one request -------------------------------------------------------------------------------------------------------------

@tool(read_only=True)
def build(code: str) -> str:
    """Build."""
    return {"a": "Error: boom", "b": "Error: other"}.get(code[0], "ok")


@tool(read_only=True)
def look(path: str) -> str:
    """Read."""
    return "the file"


@tool(read_only=True)
def run_shell(command: str) -> str:
    """Run."""
    return "exit code 0 (success) · 0.1 s · in .\nok"


def run(codes):
    """Each code is a build argument, or "look" / "shell" for a read or a command that works in between."""
    named = {"look": ("look", {"path": "x"}), "shell": ("run_shell", {"command": "python x.py"})}
    calls = [tool_calls(ToolCall(f"c{i}", *named.get(c, ("build", {"code": c})))) for i, c in enumerate(codes)]
    a = Agent(ScriptedProvider([*calls, text("done")]), [build, look, run_shell], "sys", stream=False)
    return a, a.run("go"), [m.content for m in a.messages if m.role == "tool"]


def test_the_second_same_error_gets_a_note_even_with_other_arguments():
    _, _, results = run(["a1", "a2", "a3"])                  # three different calls, one error
    assert SAME_ERROR_NOTE not in results[0] and SAME_ERROR_NOTE in results[1] and SAME_ERROR_NOTE in results[2]


def test_a_different_error_or_a_command_that_works_starts_the_count_again():
    _, _, results = run(["a1", "b1", "a2", "shell", "a3"])
    assert not any(SAME_ERROR_NOTE in r for r in results)


def test_a_read_between_tries_does_not_start_the_count_again():
    """Seen live: write, error, read the file, write, the same error."""
    _, _, results = run(["a1", "a2", "look", "a3"])
    assert SAME_ERROR_NOTE in results[3] and SAME_ERROR_NOTE not in results[2]          # ... and the read itself gets no note


def test_four_in_a_row_ends_the_request_as_stuck():
    a, answer, results = run([f"a{i}" for i in range(9)])
    assert a.stop_reason == "stuck" and "same error 4 times" in answer and len(results) == MAX_SAME_ERROR


def test_the_exact_repeat_note_is_not_doubled():
    _, _, results = run(["a1", "a1"])                         # the same call: note_repeats speaks, we stay quiet
    assert "exactly this call 2 times" in results[1] and SAME_ERROR_NOTE not in results[1]


# --- across a step's tries ----------------------------------------------------------------------------------------------------------

def audited(s):
    got = []
    s.audit = lambda kind, **kw: got.append((kind, kw))
    return got


def bad(code):
    return f"import sys\nraise SystemExit({code})\n"


@pytest.mark.parametrize("codes, expected", [((3, 3), [None, True]), ((3, 4), [None, None])])
def test_the_same_proof_failure_twice_is_stuck_and_a_different_one_is_not(tmp_path, monkeypatch, codes, expected):
    s = drive(tmp_path, monkeypatch, [*step(bad(codes[0]), 1), *step(bad(codes[1]), 1), *step(program(2), 2), *step(program(3), 3), text("Checked.")])
    got = audited(s)
    cli.run_turn(s, WATCH, "build a mini git")
    assert [kw.get("stuck") for kind, kw in got if kind == "proof" and kw["verdict"] == "failed"][:2] == expected
    assert s.proving.stuck is False                          # the later, passing checks reset it
