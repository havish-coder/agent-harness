"""A fix is proved when the same test failed before it, passes after it, and is still the same test. The harness runs it; the model's word is not asked."""
import pytest

from opengo import fixproof
from opengo.fixproof import FixProof, is_test_command, is_test_file, judge, line, reason, without_fix
from opengo.messages import ToolCall
from opengo.providers.fake import ScriptedProvider, text, tool_calls
from opengo.security.permissions import CHANGES, Decision
from opengo.tui.plain import PlainUI
from opengo.web.server import event_json, transcript
from tests.test_plan import make_session
from tests.test_proof_flow import Rec

FAIL = "exit code 1 (failure) · 0.1 s · in .\n--- stderr ---\nFAIL: test_add\nAssertionError: -1 != 3\n\nRan 1 test in 0.001s\n"
PASS = "exit code 0 (success) · 0.1 s · in .\n--- stderr ---\nRan 1 test in 0.001s\n\nOK\n"
BUG, FIXED = "def add(a, b):\n    return a - b\n", "def add(a, b):\n    return a + b\n"
TEST = "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
COMMAND = "python -m unittest test_calc"


@pytest.mark.parametrize("command, yes", [
    ("python -m unittest", True), ("python -m pytest -q tests/test_a.py", True), ("pytest", True), ("python test_calc.py", True), ("cd app && npm test", True),
    ("go test ./...", True), ("node --test", True), ("PYTHONPATH=. pytest -x 2>&1", True), ("py -3 -m pytest", True), ("cargo test", True),
    ("python app.py", False), ("pytest | tail -5", False), ("pytest; echo done", False), ("pytest || true", False), ("pytest && echo ok", False), ("cat test_calc.py", False),
    ("grep pytest setup.cfg", False), ("pip install pytest", False)])
def test_which_commands_run_tests_and_show_their_result(command, yes):
    assert is_test_command(command) is yes


def test_which_files_are_tests():
    assert all(map(is_test_file, ("test_a.py", "a_test.go", "tests/helpers.py", "src/a.spec.ts", "CartTest.java", "tests.py")))
    assert not any(map(is_test_file, ("app.py", "latest.py", "contest.py", "attestation.md", "src/spectrum.py")))


@pytest.mark.parametrize("result, got", [
    (FAIL, "failed"), (PASS, "passed"), ("exit code 1 (failure)\nNo module named pytest", None), ("exit code 0 (success)\nRan 0 tests in 0.0s", None),
    ("exit code 5 (failure)\nno tests ran in 0.01s", None), ("TIMED OUT after 60 s", None), ("exit code 127 (failure)\npytest: command not found", None),
    ("exit code 0 (success)\n3 skipped in 0.1s", None), ("exit code 0 (success)\n2 passed, 1 skipped in 0.1s", "passed"), ("Started background task bg-1", None)])
def test_only_a_run_that_tested_something_counts(result, got):
    assert judge(result) == got


def test_the_reason_is_the_line_that_says_why():
    assert reason(FAIL) == "AssertionError: -1 != 3" and reason("exit code 1\nE       assert 4 == 10\n1 failed") == "assert 4 == 10"
    assert reason("exit code 1\nE   \x1b[31massert\x07 1 == 2\x1b[0m") == "assert 1 == 2"          # nothing that could drive the terminal


def proof(tmp_path, *events):
    """A FixProof told these: a result text for the test command, or the name of an edited file."""
    (tmp_path / "test_calc.py").write_text(TEST, encoding="utf-8")
    p = FixProof()
    for e in events:
        p.ran(COMMAND, e, tmp_path) if e.startswith("exit") else p.edited(e)
    return p


def test_proved_only_with_the_failure_the_change_and_the_pass_in_that_order(tmp_path):
    assert proof(tmp_path, FAIL, "calc.py", PASS).verdict(tmp_path) == (COMMAND, "proved", "before the fix: AssertionError: -1 != 3; it passes now and the tests are unchanged")
    assert proof(tmp_path, "calc.py", PASS).verdict(tmp_path) is None                  # nothing failed: nothing to prove
    assert proof(tmp_path, FAIL).verdict(tmp_path) is None and proof(tmp_path, FAIL, "test_calc.py", PASS).verdict(tmp_path) is None     # no code changed
    assert "still fails" in proof(tmp_path, FAIL, "calc.py", FAIL).verdict(tmp_path)[2]
    assert "not run again" in proof(tmp_path, FAIL, "calc.py", PASS, "calc.py").verdict(tmp_path)[2]
    assert "doesn't show the old bug" in proof(tmp_path, "calc.py", FAIL, "calc.py", PASS).verdict(tmp_path)[2]


def test_a_test_that_changed_proves_nothing(tmp_path):
    p = proof(tmp_path, FAIL, "calc.py", PASS)
    (tmp_path / "test_calc.py").write_text(TEST.replace("3)", "-1)"), encoding="utf-8")
    assert p.verdict(tmp_path)[1:] == ("not proved", "it passes now, but test_calc.py changed after it failed: compare the test")
    (tmp_path / "test_calc.py").unlink()
    assert p.verdict(tmp_path)[1] == "not proved"


# --- the model edited first: the test is tried in a copy without the fix -----------------------------------------------------

def project(tmp_path, now=FIXED):
    root = tmp_path / "proj"
    (root / "node_modules").mkdir(parents=True)
    for name, body in {"calc.py": now, "test_calc.py": TEST, ".env": "KEY=x", "node_modules/big.js": "x"}.items():
        (root / name).write_text(body, encoding="utf-8")
    return root


def runner(seen):
    """Stands in for the test command: passes when the copy's calc.py adds."""
    def run(folder):
        seen.append(sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()))
        return PASS if "a + b" in (folder / "calc.py").read_text(encoding="utf-8") else FAIL
    return run


def test_the_test_fails_without_the_fix_so_it_is_proved_and_the_project_is_untouched(tmp_path):
    root, seen = project(tmp_path), []
    before = {root / "calc.py": BUG.encode(), root / "new.py": None, root / "test_calc.py": b"old test"}
    (root / "new.py").write_text("", encoding="utf-8")
    assert without_fix(root, before, runner(seen)) == ("proved", "without the fix: AssertionError: -1 != 3; with it the test passes")
    assert seen == [["calc.py", "new.py", "test_calc.py"], ["calc.py", "test_calc.py"]]       # no .env, no dependencies; a new file is gone without the fix
    assert (root / "calc.py").read_text(encoding="utf-8") == FIXED


def test_what_the_copy_can_not_show_is_never_a_proof(tmp_path):
    root = project(tmp_path)
    old = {root / "calc.py": BUG.encode()}
    assert without_fix(root, old, lambda folder: FAIL) is None                               # it needs something the copy lacks: failing means nothing
    assert without_fix(root, old, lambda folder: PASS)[0] == "not proved"                    # the test doesn't notice the bug
    assert without_fix(root, {root / "calc.py": None}, runner([])) is None                    # a new program had no bug
    assert without_fix(root, {root / "test_calc.py": b""}, runner([])) is None                # only a test was written
    results = iter([PASS, "exit code 1 (failure)\nNo module named pytest"])
    assert without_fix(root, old, lambda folder: next(results)) is None


def test_a_big_project_is_not_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(fixproof, "MAX_COPY_FILES", 1)
    root = project(tmp_path)
    assert without_fix(root, {root / "calc.py": BUG.encode()}, lambda folder: pytest.fail("ran")) is None


def test_which_command_is_worth_trying_without_the_fix(tmp_path):
    assert proof(tmp_path, "calc.py", PASS).unshown() == COMMAND
    assert proof(tmp_path, "calc.py", FAIL, "calc.py", PASS).unshown() == COMMAND             # it failed, but only after the first edit
    for events in ((FAIL, "calc.py", PASS), (PASS,), ("calc.py", PASS, "calc.py"), ("calc.py", PASS.replace("0.1 s", "45.0 s"))):
        assert proof(tmp_path, *events).unshown() is None                                    # shown already, nothing changed, changed since, too slow
    for command in ("cd /home/me/app && pytest", "cd C:/app && pytest", "pytest ../other"):
        p = FixProof(changed=["calc.py"])
        p.ran(command, PASS, tmp_path)
        assert p.passing and p.unshown() is None                                             # it would test the real project, not the copy


# --- in a session, with a scripted model and real test runs ----------------------------------------------------------------

def shell(command=COMMAND):
    return tool_calls(ToolCall("r", "run_shell", {"command": command}))


def edit(old="a - b", new="a + b", path="calc.py"):
    return [tool_calls(ToolCall("g", "read_file", {"path": path})), tool_calls(ToolCall("e", "edit_file", {"path": path, "old_string": old, "new_string": new}))]


def fix(tmp_path, monkeypatch, *replies, ask="calc.py is wrong, repair it", mode="bypass", **settings):
    s = make_session(tmp_path, monkeypatch, mode=mode, ui=Rec(), files={"calc.py": BUG, "test_calc.py": TEST}, plan_steps=False, **settings)
    s.agent.provider = ScriptedProvider([*replies])
    s.agent.run(ask)
    return s, [d for k, d in s.ui.events if k == "fix_proof"], s.ui.proofs()


def test_the_harness_runs_the_test_again_and_says_proved(tmp_path, monkeypatch):
    s, verdicts, runs = fix(tmp_path, monkeypatch, shell(), *edit(), text("Fixed."))
    assert runs == [(COMMAND, "passed")] and [v[1] for v in verdicts] == ["proved"] and "-1 != 3" in verdicts[0][2]
    assert s.agent.nudges == 0


def test_a_fix_that_does_not_work_goes_back_to_the_model_with_the_output(tmp_path, monkeypatch):
    s, verdicts, runs = fix(tmp_path, monkeypatch, shell(), *edit(new="a * b"), text("Fixed, all tests pass."), *edit(old="a * b"), text("Now it is."))
    assert runs == [(COMMAND, "failed"), (COMMAND, "passed")] and verdicts[0][1] == "proved"
    assert any("still fails" in (m.content or "") and "2 != 3" in m.content for m in s.agent.messages if m.role == "user")


def test_a_run_by_the_model_itself_is_enough(tmp_path, monkeypatch):
    _, verdicts, runs = fix(tmp_path, monkeypatch, shell(), *edit(), shell(), text("Fixed."), ask="fix calc.py")
    assert runs == [] and verdicts[0][1] == "proved"


def test_a_command_that_would_be_asked_for_another_reason_is_left_to_the_model(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec(), files={"calc.py": BUG, "test_calc.py": TEST}, plan_steps=False)
    s.fix.ran(COMMAND, FAIL, s.ws.root, s.permissions.taint.reads)
    s.fix.edited("calc.py")
    for decision, reads in ((Decision("deny", "a rule"), 0), (Decision("ask", "this chat has read content you may not trust"), 0), (Decision("ask", CHANGES), 1)):
        monkeypatch.setattr(s.permissions, "decide", lambda *a, d=decision: d)
        s.permissions.taint.reads = reads
        assert "Run it again with run_shell" in s.prove_fix() and s.ui.proofs() == []
    s.permissions.taint.reads = 0
    assert "still fails" in s.prove_fix() and s.ui.proofs() == [(COMMAND, "failed")]          # the plain question was answered when the command first ran


def test_a_run_without_a_result_is_not_tried_twice_and_does_not_break_the_request(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, mode="bypass", ui=Rec(), files={"calc.py": BUG, "test_calc.py": TEST}, plan_steps=False)
    tool, runs = s.agent.tools.get("run_shell"), []

    def broken(command, timeout=None):
        runs.append(command)
        if len(runs) == 1:
            return FAIL
        raise OSError("no shell")
    monkeypatch.setattr(tool, "fn", broken)
    s.agent.provider = ScriptedProvider([shell(), *edit(), text("Fixed."), text("I can't run it.")])
    assert s.agent.run("calc.py is wrong, repair it") == "I can't run it." and len(runs) == 2
    assert [d[1:] for k, d in s.ui.events if k == "fix_proof"] == [("not proved", "it was not run again after the last change")]


def test_a_model_that_edits_first_still_gets_its_proof(tmp_path, monkeypatch):
    s, verdicts, runs = fix(tmp_path, monkeypatch, *edit(), shell(), text("Fixed."), ask="fix calc.py")
    assert [v[1] for v in verdicts] == ["proved"] and "without the fix: AssertionError: -1 != 3" in verdicts[0][2] and runs == []
    assert (s.ws.root / "calc.py").read_text(encoding="utf-8") == FIXED


def test_the_copy_is_only_for_reported_bugs_and_never_beside_a_sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr("opengo.session.without_fix", lambda *a: pytest.fail("ran"))
    assert fix(tmp_path / "a", monkeypatch, *edit(), shell(), text("Done."), ask="make add return the sum")[1] == []
    s = fix(tmp_path / "b", monkeypatch, text("Hello."), ask="fix calc.py")[0]
    s.sandbox, s.fix = object(), FixProof(changed=["calc.py"], passing=COMMAND)
    assert s.test_without_fix() is None


def test_a_model_told_to_change_nothing_is_not_pushed_to_fix_its_edit(tmp_path, monkeypatch):
    s, _, _ = fix(tmp_path, monkeypatch, shell(), *edit(new="a * b"), text("It fails."), ask=REPORT + " Don't change any file.")
    assert s.agent.nudges == 0


def test_off_and_a_plain_request_say_nothing(tmp_path, monkeypatch):
    assert fix(tmp_path / "a", monkeypatch, shell(), *edit(), text("Done."), prove_fixes=False)[1:] == ([], [])
    assert fix(tmp_path / "b", monkeypatch, text("It subtracts."), ask="what does calc.py do?")[1:] == ([], [])


REPORT = "Run the tests with `python -m unittest` and tell me if they pass."


@pytest.mark.parametrize("ask, sent_back", [
    (REPORT + " Don't change any file.", False), (REPORT, False), ("Run the tests without changing anything.", False), ("Do the tests pass? Do not touch the code.", False),
    ("Run the tests and fix what fails. Don't change the tests.", True), ("Run the tests and fix calc.py, but don't change anything else.", True), ("run the tests", True)])
def test_a_failed_command_is_not_a_reason_to_fix_what_was_only_asked_about(tmp_path, monkeypatch, ask, sent_back):
    s, _, _ = fix(tmp_path, monkeypatch, shell(), text("test_add fails."), text("test_add fails: add subtracts."), ask=ask)
    assert bool(s.agent.nudges) is sent_back


def test_how_it_is_shown(capsys):
    good, bad = (COMMAND, "proved", "before the fix: x; it passes now"), (COMMAND, "not proved", "it still fails: x")
    assert line(good).startswith("✓ Proved: `python") and line(bad).startswith("✗ Not proved: `python")
    ui = PlainUI()
    ui("fix_proof", good)
    ui.answer("Done.")
    out = capsys.readouterr().out
    assert out.index("Done.") < out.index("✓ Proved")                        # after the answer, so nothing buries it
    assert event_json("fix_proof", bad) == {"type": "fix_proof", "command": COMMAND, "proved": False, "why": "it still fails: x"}


def test_a_reloaded_page_shows_the_verdict_with_its_own_answer_only(tmp_path, monkeypatch):
    """The page draws a reload from the messages, which hold no verdict. Matched by text, a later "Done." would have looked proved."""
    s, _, _ = fix(tmp_path, monkeypatch, shell(), *edit(), text("Done."), text("Done."))
    s.agent.run("thanks")
    events = transcript(list(s.agent.messages), s.not_run, s.verdicts)
    assert [e["type"] for e in events if e["type"] in ("user", "fix_proof", "answer")] == ["user", "fix_proof", "answer", "user", "answer"]
    assert next(e for e in events if e["type"] == "fix_proof")["proved"] is True
