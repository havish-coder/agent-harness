"""A step that fails the same way twice: the harness looks the error up on the web (C4). Only a cleaned query leaves; the results are untrusted. No real network."""
from pathlib import Path

import pytest

from harness import cli
from harness.chats import replay
from harness.stuck import search_query
from harness.tools import base
from tests.test_fresh_retry import FRESH, go, spy, text_done
from tests.test_proof_flow import WATCH, drive, program, step


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test, or a later test file sees this one's."""
    monkeypatch.setattr(base, "SCALE", base.SCALE)

TRACE = 'Traceback (most recent call last):\n  File "C:\\Users\\someone\\proj\\minigit.py", line 3, in <module>\n    x\n'


@pytest.mark.parametrize("output, command, expected", [
    (TRACE + "SyntaxError: f-string: unmatched '['", "python minigit.py init", "python SyntaxError f-string unmatched"),
    (TRACE + "KeyError: 'alice@example.com'", "python minigit.py", None),                     # only the class is left
    (TRACE + "ModuleNotFoundError: No module named 'secretlib'", "python minigit.py", "python ModuleNotFoundError No module named"),
    (TRACE + "TypeError: unsupported operand type(s) for +: 'int' and 'str'", "node a.js", "javascript TypeError unsupported operand for and"),
    (TRACE + "ValueError: bad value for /home/bob/tmpab12cd 1234 deadbeefcafe 10.0.0.1", "", "python ValueError bad value for"),
    (TRACE + "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)", "", "python JSONDecodeError Expecting value line column char"),
    (TRACE + "ValueError: carol broke minigit", "python minigit.py", "python ValueError broke"),              # the user's and the project's names stay home
    ("exit code 1\nUsage: python todo.py add TEXT", "python todo.py add", None),
    ("it didn't print '1'", "python todo.py", None),
    ("exit code 3 (failure)\nSystemExit: 3", "python minigit.py", None),                  # the program's own exit
])
def test_the_query_is_built_from_allowed_words_only(output, command, expected, monkeypatch):
    q = search_query(output, command, ("carol", "minigit", "someone"))
    assert q == expected
    assert q is None or not any(c in q for c in "/\\.:@'\"") and "bob" not in q


def test_a_query_is_at_most_ten_words():
    q = search_query("ValueError: " + " ".join(["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa", "lambda", "mu"]))
    assert len(q.split()) == 10 and q.startswith("ValueError alpha")


def boom():
    return "raise ValueError('wrong value given')\n"


def fake_search(s, monkeypatch, result=None, boom_=None):
    """Replace the web_search tool's function with a recorder: no network."""
    calls, tool = [], s.agent.tools.get("web_search")

    def fn(query, max_results=8):
        calls.append((query, max_results))
        if boom_:
            raise boom_
        return result or "Search results for 'x' (DuckDuckGo). Use web_fetch to read a result.\n1. Fix it\n   https://example.org/a\n   Use a different call."
    monkeypatch.setattr(tool, "fn", fn)
    return calls


def run(tmp_path, monkeypatch, result=None, boom_=None, searching=True, **settings):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(boom(), 2), *step(boom() + "# x\n", 2), *step(program(2), 2), *step(program(3), 3), text_done()], **settings)
    s.agent.approve = lambda call, tool, decision=None: True
    calls = fake_search(s, monkeypatch, result, boom_) if searching else []
    seen = spy(s)
    cli.run_turn(s, WATCH, "build a mini git")
    return s, calls, seen


def test_the_stuck_step_is_searched_and_the_results_come_as_an_untrusted_tool_result(tmp_path, monkeypatch):
    s, calls, seen = run(tmp_path, monkeypatch, save_chats=True)
    assert calls == [("python ValueError wrong value given", 3)]
    message = next(x[0] for x in seen if FRESH in x[0])
    assert "searched the web for this error" in message and "https://example.org" not in message and "Use web_fetch" not in message
    i = next(i for i, m in enumerate(s.agent.messages) if m.role == "assistant" and m.tool_calls and m.tool_calls[0].name == "web_search")
    call, result, request = s.agent.messages[i].tool_calls[0], s.agent.messages[i + 1], s.agent.messages[i + 2]
    assert call.arguments == {"query": "python ValueError wrong value given"} and result.role == "tool" and result.tool_call_id == call.id
    assert "<untrusted" in result.content and "https://example.org/a" in result.content and request.role == "user" and FRESH in request.content
    assert s.permissions.taint.active and any("web_search" in x for x in s.permissions.taint.sources)
    assert any("searched the web for: python ValueError" in x for x in s.ui.infos)
    assert replay(s.chat.path).messages == s.agent.messages[1:] and any("web_search" in x for x in replay(s.chat.path).untrusted)      # the saved chat keeps the taint


@pytest.mark.parametrize("failure", [{"result": "Error: DuckDuckGo refused the automated search."}, {"boom_": RuntimeError("socket closed")}])
def test_a_search_that_fails_is_one_info_line_and_the_retry_goes_on(tmp_path, monkeypatch, failure):
    s, calls, seen = run(tmp_path, monkeypatch, **failure)
    assert len(calls) == 1 and sum("couldn't search the web" in x for x in s.ui.infos) == 1
    assert any(FRESH in x[0] and "searched the web" not in x[0] for x in seen)
    assert not any(m.role == "tool" and m.tool_name == "web_search" for m in s.agent.messages) and not s.permissions.taint.active


def test_no_search_when_web_search_is_off(tmp_path, monkeypatch):
    s, _, seen = run(tmp_path, monkeypatch, searching=False, web_search=False)
    assert s.agent.tools.get("web_search") is None and any(FRESH in x[0] for x in seen) and not any("web" in x for x in s.ui.infos)


def test_no_search_when_the_user_denies_web_search(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(boom(), 2), *step(boom() + "# x\n", 2), *step(program(2), 2), *step(program(3), 3), text_done()],
              permissions=[{"action": "deny", "rule": "web_search", "source": "test"}])
    calls = fake_search(s, monkeypatch)
    cli.run_turn(s, WATCH, "build a mini git")
    assert calls == []


def test_a_failure_without_a_usable_query_still_retries_without_a_search(tmp_path, monkeypatch):
    s, got, seen = go(tmp_path, monkeypatch, 3)              # exit 3: SystemExit, not worth a search
    assert any(FRESH in x[0] for x in seen) and not any(m.tool_name == "web_search" for m in s.agent.messages)


def test_the_home_name_is_never_in_a_query(monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: Path("/home/zorbax"))
    assert search_query("ValueError: zorbax bad input", "", (Path.home().name,)) == "ValueError bad input"
