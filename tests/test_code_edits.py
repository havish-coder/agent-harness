"""Stage G-d: code shown for a Python file that is there is saved with write_function (D1); "\\n" written as two characters is turned into line breaks (D2);
a program that printed its usage text gets a hint (D3). tests/replies/step6_reply.md is the real reply of a step that never reached its file."""
import codecs
from pathlib import Path

import pytest

from harness.agent import next_hint
from harness.messages import Message
from harness.plan import LATER_STEP, STEP_REQUEST
from harness.providers.fake import ScriptedProvider, text
from harness.session import EDIT_NUDGE
from harness.tools import base
from tests.test_todo import make_session

REAL = (Path(__file__).parent / "replies" / "step6_reply.md").read_text(encoding="utf-8")
FILE = '''import os


class G:
    def __init__(self):
        self.refs_dir = ".minigit/refs"

    def init_repo(self):
        os.makedirs(self.refs_dir, exist_ok=True)

    def main(self, args):
        if args.command == "init":
            self.init_repo()
'''
STEP = "minigit.py | add the branch command, which writes a ref file under .minigit/refs/heads | python minigit.py branch feature | prints Branch"
ASK = "fix minigit.py: the branch command is missing"
BLOCK = "```python\ndef log(self):\n    print('log')\n```"


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    monkeypatch.setattr(base, "SCALE", base.SCALE)


def setup(tmp_path, monkeypatch, content=FILE, name="minigit.py", read=True, **settings):
    s = make_session(tmp_path, monkeypatch, **settings)
    s.agent.stream = False
    p = s.ws.root / name
    data = content.encode("utf-8") if isinstance(content, str) else content
    p.write_bytes(data)
    if read:
        s.ws.record_read(p, data=data)
    return s


def calls(s, reply, ask=ASK):
    """What code_to_save makes of a reply to this request."""
    s.agent.messages.append(Message.user(ask))
    s.agent.turn_start = len(s.agent.messages) - 1
    return s.code_to_save(reply)


def test_the_real_reply_of_step_6_becomes_two_edits(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    s.plan_size = 9
    request = STEP_REQUEST.format(k=6, n=9, step=STEP, how=LATER_STEP)
    s.agent.provider = ScriptedProvider([text(REAL), text("Done."), text("Done."), text("Done.")])
    s.agent.approve = lambda call, tool, decision=None: True
    s.agent.run(request)
    got = (s.ws.root / "minigit.py").read_text(encoding="utf-8")
    assert "def branch(self, name)" in got and "elif args.command == 'branch'" in got and "def init_repo" in got and got.count("def main(") == 1
    assert "class G:" in got and got.index("def branch") > got.index("class G:")


def test_a_retry_request_fires_too(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    assert [c.name for c in calls(s, f"Here it is:\n{BLOCK}", "Step 2 failed: fix the error in minigit.py")] == ["write_function"]


def test_only_a_changed_file_with_a_fresh_read_gets_calls(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch, read=False)
    assert calls(s, BLOCK) == []                                    # unread: the nudge comes instead
    s = setup(tmp_path / "b", monkeypatch)
    (s.ws.root / "minigit.py").write_text(FILE + "# edited elsewhere\n", encoding="utf-8")
    assert calls(s, BLOCK) == []                                    # stale
    s = setup(tmp_path / "c", monkeypatch)
    assert len(calls(s, BLOCK)) == 1
    assert s.ws.reads[s.ws.root / "minigit.py"].ranges == {(None, None)}      # nothing was marked read by the check


def test_fragments_broken_code_and_failing_merges_make_no_call(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    for body in ("```python\nx = 1\nprint(x)\n```", "```python\ndef log(self:\n    pass\n```", "```python\ndef init_repo(self):\n    # ...rest\n    return 1\n```",
                 "```bash\ndef log(self):\n    pass\n```"):
        assert calls(s, body) == [], body


def test_not_in_plan_mode_not_for_other_files_not_without_the_tool(tmp_path, monkeypatch):
    assert calls(setup(tmp_path, monkeypatch, mode="plan"), BLOCK) == []
    s = setup(tmp_path / "b", monkeypatch, content="<p>x</p>\n", name="page.html")
    assert calls(s, BLOCK, "fix page.html please") == []
    s = setup(tmp_path / "c", monkeypatch)
    s.agent.tools.shown = lambda tool: tool.name != "write_function"
    assert calls(s, BLOCK) == []


def test_crlf_and_bom_files(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch, content=codecs.BOM_UTF8 + FILE.replace("\n", "\r\n").encode())
    assert len(calls(s, BLOCK)) == 1


def test_two_blocks_for_one_function_keep_the_later(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    out = calls(s, "```python\ndef log(self):\n    print(1)\n```\nbetter:\n```python\ndef log(self):\n    print(2)\n```")
    assert [c.arguments["code"].count("print(2)") for c in out] == [1]


def test_examples_and_other_files_are_not_edits(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    assert calls(s, f"For example:\n{BLOCK}") == [] and calls(s, f"Usage, e.g.:\n\n{BLOCK}") == []
    assert calls(s, f"In utils.py:\n{BLOCK}") == [] and calls(s, BLOCK.replace("\n", "\n# helpers.py\n", 1)) == []
    assert len(calls(s, f"In minigit.py:\n{BLOCK}")) == 1


def test_no_call_leaves_the_nudge_and_denied_or_cut_replies_make_none(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    s.agent.provider = ScriptedProvider([text("```python\nx = 1\ny = 2\nz = 3\n```"), text("ok"), text("ok"), text("ok")])
    s.agent.run(ASK)
    assert any(EDIT_NUDGE.format(name="minigit.py")[:60] in (m.content or "") for m in s.agent.messages)
    s = setup(tmp_path / "b", monkeypatch)
    s.agent.provider = ScriptedProvider([text(BLOCK), text("ok"), text("ok"), text("ok")])
    asked = []
    s.agent.approve = lambda call, tool, decision=None: asked.append(call) or False
    s.agent.run(ASK)
    assert len(asked) == 1 and "def log" not in (s.ws.root / "minigit.py").read_text(encoding="utf-8")


# --- D2 -------------------------------------------------------------------------------------------------------------------

def tools(s):
    return s.agent.tools.get("write_file"), s.agent.tools.get("write_function")


def test_literal_backslash_n_in_python_is_fixed_with_a_note(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    write_file, write_function = tools(s)
    out = write_file.fn(path="new.py", content="import os\\nprint(os.name)\\n")
    assert "turned them into line breaks" in out and (s.ws.root / "new.py").read_text(encoding="utf-8") == "import os\nprint(os.name)\n"
    out = write_function.fn(path="minigit.py", code="def log(self):\\n    print('x')\\n")
    assert "turned them into line breaks" in out and "def log(self):\n        print('x')" in (s.ws.root / "minigit.py").read_text(encoding="utf-8")


def test_code_that_parses_is_left_alone_and_so_are_other_multi_line_files(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    write_file, _ = tools(s)
    out = write_file.fn(path="a.py", content='print("x\\n")\n')
    assert "Note" not in out and (s.ws.root / "a.py").read_text(encoding="utf-8") == 'print("x\\n")\n'
    out = write_file.fn(path="a.html", content="<p>a</p>\\n<p>b</p>\\n")
    assert "turned them" in out and (s.ws.root / "a.html").read_text(encoding="utf-8") == "<p>a</p>\n<p>b</p>\n"
    out = write_file.fn(path="b.html", content="<p>a\\n</p>\n<p>b\\n</p>\n")
    assert "Note" not in out and "\\n" in (s.ws.root / "b.html").read_text(encoding="utf-8")


def test_edit_file_is_never_unescaped(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch, content="a = 1\n")
    s.agent.tools.get("edit_file").fn(path="minigit.py", old_string="a = 1", new_string="a = '\\n'")
    assert (s.ws.root / "minigit.py").read_text(encoding="utf-8") == "a = '\\n'\n"


# --- D3 -------------------------------------------------------------------------------------------------------------------

class Check:
    def __init__(self, verdict, output, expected="prints ok"):
        self.result = type("R", (), {"verdict": verdict, "output": output, "why": "it failed."})()
        self.proof = type("P", (), {"command": "python minigit.py branch x", "expected": expected})()
        self.broke = 0


@pytest.fixture
def _session(tmp_path, monkeypatch):
    return setup(tmp_path, monkeypatch)


@pytest.mark.parametrize("output,verdict,expected,said", [
    ("Usage: python minigit.py init", "failed", "prints ok", True),
    ("  usage: minigit [-h]\nminigit: error: argument command: invalid choice: 'x'", "failed", "prints ok", True),
    ("error: argument command: invalid choice: 'x'", "failed", "prints ok", True),
    ("Usage: python minigit.py init", "failed", "prints Usage", False),
    ("Usage: python minigit.py init", "proved", "prints ok", False),
    ("Traceback ...", "failed", "prints ok", False)])
def test_failure_text_says_when_the_usage_text_came_out(_session, output, verdict, expected, said):
    why = _session.failure_text(Check(verdict, output, expected))["why"]
    assert ("printed its usage text" in why) is said and why.startswith("it failed.")


def test_run_shell_hint_only_for_a_failed_run_with_usage():
    bad = "exit code 2 (failure)\nUsage: python minigit.py init"
    assert next_hint("run_shell", bad).endswith("check how main reads the arguments for the command you ran.")
    assert next_hint("run_shell", bad) == next_hint("run_shell", bad)
    assert next_hint("run_shell", "exit code 0 (success)\nUsage: x") == "exit code 0 (success)\nUsage: x"
    assert next_hint("read_file", bad) == bad
