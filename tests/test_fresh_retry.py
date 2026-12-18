"""A step that fails the same way twice is retried in a fresh chat: its broken tries are cut out and its file is put back (C3), and a step gets two retries (C5)."""
import pytest

from harness import cli
from harness.chats import replay
from harness.plan import MAX_RETRIES
from harness.tools import base
from tests.test_proof_flow import WATCH, drive, program, requests, step
from tests.test_stuck import audited, bad


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test, or a later test file sees this one's."""
    monkeypatch.setattr(base, "SCALE", base.SCALE)

FRESH = "started this step again"


def spy(s):
    """At every request the agent runs: its text, the user requests still in the chat, and what the file holds then."""
    seen, real = [], s.agent.run

    def run_(message, *a, **k):
        f = s.ws.root / "minigit.py"
        seen.append((message, requests(s), f.read_text(encoding="utf-8") if f.exists() else None))
        return real(message, *a, **k)
    s.agent.run = run_
    return seen


def go(tmp_path, monkeypatch, second, **settings):
    """Step 2's first try fails with exit 3, its second with `second` (3 again, or 4), then a try that works."""
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(bad(3), 2), *step(bad(second) + "# x\n", 2), *step(program(2), 2), *step(program(3), 3), text_done()], **settings)
    got, seen = audited(s), spy(s)
    cli.run_turn(s, WATCH, "build a mini git")
    return s, got, seen


def text_done():
    from harness.providers.fake import text
    return text("Checked.")


def test_two_retries():
    assert MAX_RETRIES == 2


def test_the_same_failure_twice_starts_the_step_again_in_a_fresh_chat(tmp_path, monkeypatch):
    s, got, seen = go(tmp_path, monkeypatch, 3, save_chats=True)
    fresh = [x for x in seen if FRESH in x[0]]
    assert len(fresh) == 1 and [x[0][:11] for x in seen[1:5]] == ["Step 1 of 3", "Step 2 of 3", "Step 2 of 3", "Step 2 of 3"] and "broke step 1" in seen[3][0]      # the first retry is plain
    message, asked, content = fresh[0]
    assert message.startswith("Step 2 of 3 of the approved plan") and "Prove it with: python minigit.py hash-object" in message
    assert "write_file minigit.py" in message and "exit code 3" in message and "DIFFERENT approach" in message and "The files are back as they were before this step." in message
    assert len(asked) == 2 and asked[1].startswith("Step 1 of 3") and "Step 2 of 3" not in " ".join(asked)         # the plan and step 1 stay; the tries of step 2 are gone
    assert content == program(1)                                                                                    # the file is as it was before the step
    assert any("fresh context" in i for i in s.ui.infos) and any(k == "fresh_retry" for k, _ in s.ui.events)
    assert [(k, kw["step"], kw["cut"]) for k, kw in got if k == "fresh_retry"] == [("fresh_retry", 2, 12)]          # 3 requests, each with a write, a run, a result x2 and an answer
    assert replay(s.chat.path).messages == s.agent.messages[1:]                                                      # the saved chat dropped the same messages


def test_a_different_failure_is_a_plain_retry(tmp_path, monkeypatch):
    s, got, seen = go(tmp_path, monkeypatch, 4)
    assert not any(FRESH in x[0] for x in seen) and not any(k == "fresh_retry" for k, _ in got)
    assert seen[4][0].startswith("Step 2 of 3 broke step 1") and len(seen[4][1]) == 4                          # the chat keeps every try


def test_a_start_that_was_compacted_away_cuts_nothing(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(bad(3), 2), *step(bad(3) + "# x\n", 2), *step(program(2), 2), *step(program(3), 3), text_done()])
    got, real = audited(s), s.fresh_retry

    def lost(*a):
        s.proving.start = "gone"
        return real(*a)
    s.fresh_retry = lost
    cli.run_turn(s, WATCH, "build a mini git")
    assert [(k, kw["cut"]) for k, kw in got if k == "fresh_retry"] == [("fresh_retry", 0)]
    assert any(FRESH in r and "not in the chat any more" in r for r in requests(s))


def test_a_file_the_step_made_is_named_and_written_again_from_scratch(tmp_path, monkeypatch):
    """Step 1 makes minigit.py; put_back can't take a new file away, so the note says so instead of claiming it is back as it was."""
    s = drive(tmp_path, monkeypatch, [*step(bad(3), 1), *step(bad(3) + "# x\n", 1), *step(program(1), 1), *step(program(2), 2), *step(program(3), 3), text_done()])
    seen = spy(s)
    cli.run_turn(s, WATCH, "build a mini git")
    message = next(x[0] for x in seen if FRESH in x[0])
    assert "minigit.py didn't exist before this step" in message and "from scratch" in message and "back as they were" not in message
