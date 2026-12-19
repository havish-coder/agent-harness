"""Stage E1: the Builder and the Fixer. A scripted model plays them; nothing real runs."""
import shutil
from types import SimpleNamespace

import pytest

from harness import cli
from harness.limits import Limits
from harness.messages import Message, Reply, Usage
from harness.providers.base import ProviderError, TextDelta
from harness.providers.fake import ScriptedProvider, text
from harness.workspace import FileStamp
from tests.test_proof_flow import (  # noqa: F401 (keep_scale is an autouse fixture there: it puts the tools' global scale back for these tests too)
    ANSWER2,
    TWO,
    WATCH,
    drive,
    keep_scale,
    load_eval,
    program,
    requests,
    step,
)

SPLIT2 = "minigit.py | add init | python minigit.py init | creates .minigit/HEAD\nminigit.py | add hello | python minigit.py hello | prints hello world"
V1 = '''import sys
from pathlib import Path


def init():
    Path(".minigit").mkdir(exist_ok=True)
    Path(".minigit/HEAD").write_text("ref: refs/heads/main\\n")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init":
        init()


if __name__ == "__main__":
    main()
'''
V2 = V1.replace("def main", 'def hello():\n    print("hello world")\n\n\ndef main').replace('        init()\n', '        init()\n    elif cmd == "hello":\n        hello()\n')
HELLO = '''def hello():
    print("hello world")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init":
        init()
    elif cmd == "hello":
        hello()
'''
BAD_HELLO = HELLO.replace("hello world", "helo world")
DROPS_INIT = HELLO.replace('    if cmd == "init":\n        init()\n    elif', "    if")


def block(code, prose="Here it is.", tag="python"):
    return text(f"{prose}\n```{tag}\n{code}```\n")


def specialists(tmp_path, monkeypatch, replies, split=SPLIT2, answer=ANSWER2, files=None, answers=("a",), **settings):
    """A session with specialists on: the model answers the plan, the split, then `replies` (builder and fixer replies, then the last check)."""
    s = drive(tmp_path, monkeypatch, replies, split=split, answer=answer, specialists=True, **settings)
    s.ui.answers = list(answers)
    for name, body in (files or {}).items():
        (s.ws.root / name).write_text(body, encoding="utf-8")
    return s


def run(s):
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.agent.provider.replies == []                       # every scripted reply was used: nothing was swallowed as a "failed call"


def code(s):
    return (s.ws.root / "minigit.py").read_text(encoding="utf-8")


def calls(s):
    """What each specialist call was sent: (the messages) for every call that wasn't a main-agent request."""
    return [m for m, _ in s.agent.provider.requests if m[0].content.startswith(("You write", "You repair"))]


def test_the_flag_is_off_by_default_and_a_setting():
    from harness.config import Settings
    assert Settings().specialists is False


def test_a_new_file_is_written_whole_then_a_function_is_merged_and_both_proofs_pass(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1), block(HELLO)])
    run(s)
    assert [v for _, v in s.ui.proofs()] == ["proved"] * 5                                  # init; init and hello; and the two again after the last check
    assert "def hello" in code(s) and "def init" in code(s) and code(s).count("def main") == 1 and s.plan_size == 0
    assert len(calls(s)) == 2 and len(requests(s)) == 1                                     # the main agent only saw the plan (all proved: no last check)
    table = next(i for i in s.ui.infos if "last check" in i)
    assert table.count(": proved") == 2
    assert [e for e in s.ui.events if e[0] == "specialist"][0][1][:2] == ("builder", 1)


def test_the_builder_sees_only_the_step_and_the_file_and_nothing_enters_the_main_chat(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1, prose="SPECIALIST-MARK"), block(HELLO)])
    run(s)
    first, second = calls(s)
    assert [m.role for m in first] == ["system", "user"] and "The file doesn't exist yet" in first[1].content and "python minigit.py init" in first[1].content
    assert "build a mini git" not in first[1].content                                       # D4: not the request
    assert "def init" in second[1].content and "Prove it with: python minigit.py hello" in second[1].content
    assert all("SPECIALIST-MARK" not in (m.content or "") for m in s.agent.messages)
    assert s.reported_tokens == 0                                                           # /context keeps the main chat's number


def test_a_reply_with_prose_and_two_blocks_takes_the_last_one_that_parses(tmp_path, monkeypatch):
    two = f"First try:\n```python\n{V1}```\nBetter:\n```python\ndef oops(:\n```\nand this:\n```python\n{V1}```\n```python\ndef broken(\n```"
    s = specialists(tmp_path, monkeypatch, [text(two), block(HELLO)])
    run(s)
    assert code(s).count("def init") == 1 and "hello" in code(s)


def test_a_reply_without_a_block_goes_back_with_the_format_and_after_four_calls_the_step_fails_and_the_plan_goes_on(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [text("I would add init."), text("No code."), text("Sure."), text("Hm."), block(V2), text("ok")])
    run(s)
    sent = calls(s)
    assert len(sent) == 5 and "send one ```python block with the whole functions" in sent[1][-1].content
    assert [m.role for m in sent[1]] == ["system", "user", "assistant", "user"] and sent[1][2].content == "I would add init."
    assert [m.role for m in sent[4]] == ["system", "user"]                                  # the next step starts a clean chat
    table = next(i for i in s.ui.infos if "last check" in i)
    assert "1. minigit.py: add init: failed" in table or "init: failed" in table
    assert "hello: proved" in table


@pytest.mark.parametrize("stop", ["loop", "max_tokens"])
def test_a_reply_that_looped_or_was_cut_off_is_one_failed_call(tmp_path, monkeypatch, stop):
    bad = Reply(Message("assistant", "x" * 50), stop, Usage())
    s = specialists(tmp_path, monkeypatch, [bad, block(V1), block(HELLO)])
    run(s)
    assert "def init" in code(s) and len(calls(s)) == 3
    assert [e[1][3].split(":")[0] for e in s.ui.events if e[0] == "specialist"][:2] == ["again", "ok"]


def test_a_provider_error_is_one_failed_call(tmp_path, monkeypatch):
    class Flaky(ScriptedProvider):
        def chat(self, messages, tools):
            if messages[0].content.startswith("You write") and not getattr(self, "failed", False):
                self.failed = True
                raise ProviderError("the model is gone")
            return super().chat(messages, tools)
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Flaky([text("Goal: a mini git.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2), block(V1), block(HELLO)])
    run(s)
    assert "def hello" in code(s) and len(calls(s)) == 2                                    # (the failed call never reached the scripted model)
    assert [e[1][3].split(":")[0] for e in s.ui.events if e[0] == "specialist"][:2] == ["again", "ok"]


def test_a_merge_that_drops_what_the_old_function_did_is_sent_back(tmp_path, monkeypatch):
    """The merger's "also handled ..." warning is a refusal for a specialist, and the reason never tells it to call a tool."""
    s = specialists(tmp_path, monkeypatch, [block(V1), block(DROPS_INIT), block(HELLO)])
    run(s)
    sent = calls(s)
    reason = sent[2][-1].content
    assert "also handled" in reason and "init" in reason and not any(w in reason for w in ("edit_file", "write_file", "write_function", "read_file"))
    assert 'cmd == "init"' in code(s)


def test_a_merge_that_changes_nothing_is_not_a_failure(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1), block(V1), block(HELLO)], files={})
    run(s)
    assert len(calls(s)) == 3 and "def hello" in code(s) and s.plan_size == 0                # the no-op was an answer; the proof still failed, so the Fixer was asked


def test_the_fixer_sees_the_report_and_the_code_and_fixes_a_failing_proof(tmp_path, monkeypatch):
    fixed = HELLO
    s = specialists(tmp_path, monkeypatch, [block(V1), block(BAD_HELLO), block(fixed)])
    run(s)
    assert "helo world" not in code(s) and "failed" in [v for _, v in s.ui.proofs()]
    third = calls(s)[2]
    assert third[0].content.startswith("You repair") and len(third) == 2                    # a clean chat
    body = third[1].content
    assert "Command: python minigit.py hello" in body and "it didn't print 'hello world'" in body and "Expected: prints hello world" in body
    assert "helo world" in body and "def main" in body and "def hello" in body             # the functions as they are now
    table = next(i for i in s.ui.infos if "last check" in i)
    assert table.count(": proved") == 2


def test_the_fixer_has_two_tries_and_a_step_that_broke_a_proved_one_is_then_undone(tmp_path, monkeypatch):
    breaks = HELLO + '\n\ndef init():\n    Path(".minigitx").mkdir(exist_ok=True)\n'
    s = specialists(tmp_path, monkeypatch, [block(V1), block(breaks), block(breaks + "# 1\n"), block(breaks + "# 2\n"), text("All checked.")], file_history=True)
    run(s)
    assert code(s) == V1                                                                    # put back
    assert len(calls(s)) == 4                                                               # builder, builder, 2 fixers: and no more
    assert "undone" in next(i for i in s.ui.infos if "last check" in i)
    assert any("proof-undo" in e.tools for t in s.history.all for e in t.edits.values())
    assert "put minigit.py back" in requests(s)[-1] and "step 2" in requests(s)[-1]
    assert len(s.history.all) >= 3                                                          # one history entry for each step


def test_a_no_to_the_write_ends_the_plan_and_accept_edits_and_after_plan_gives_no_implement(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [], answers=("y",))
    s.permissions.mode = "plan"
    s.agent.provider = ScriptedProvider([text(SPLIT2), block(V1)])
    s.agent.approve = lambda call, tool, decision=None: False
    s.agent.stop_reason = "completed"
    assert s.after_plan(ANSWER2) is None
    assert s.plan_size == 0 and s.permissions.mode == "default" and s.agent.provider.replies == []
    assert not (s.ws.root / "minigit.py").exists()
    assert len(calls(s)) == 1                                                               # a declined write is not retried


def test_a_yes_to_the_write_asks_for_it_and_nobody_to_ask_ends_the_plan(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1), block(HELLO)], answers=("y",))
    asked = []
    s.agent.approve = lambda call, tool, decision=None: asked.append(call.name) or True
    run(s)
    assert asked == ["write_file", "write_function"]
    s = specialists(tmp_path / "other", monkeypatch, [block(V1)], answers=("y",))
    s.agent.approve = None
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.plan_size == 0 and not (s.ws.root / "minigit.py").exists()


def test_a_rule_or_protected_path_that_denies_stops_the_plan(tmp_path, monkeypatch):
    from harness.security.permissions import Rule
    s = specialists(tmp_path, monkeypatch, [block(V1)])
    s.permissions.rules.append(Rule.parse("write_file(minigit.py)", "deny", "user"))
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.plan_size == 0 and not (s.ws.root / "minigit.py").exists() and any("not allowed" in w or "denied" in w for w in s.ui.warnings)


def test_esc_during_the_builder_ends_the_plan_and_the_note_is_still_left(tmp_path, monkeypatch):
    class Esc(ScriptedProvider):
        def chat(self, messages, tools):
            if messages[0].content.startswith("You write"):
                raise KeyboardInterrupt
            return super().chat(messages, tools)
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Esc([text("Goal: x.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2)])
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.ui.errors == ["cancelled"] and s.plan_size == 0 and s.permissions.mode == "default"
    assert any("Step 1" in n and "minigit.py" in n for n in s.agent.pending_notes)


def test_esc_after_the_merge_keeps_a_file_that_parses_and_leaves_the_note(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1)])

    def esc(self):
        raise KeyboardInterrupt
    monkeypatch.setattr(type(s), "check_step", esc)
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.ui.errors == ["cancelled"] and s.plan_size == 0 and s.permissions.mode == "default"
    assert "def init" in code(s) and any("Step 1" in n for n in s.agent.pending_notes)


def test_esc_in_the_fixer_after_a_step_that_broke_a_proved_one_puts_the_file_back(tmp_path, monkeypatch):
    class Esc(ScriptedProvider):
        def chat(self, messages, tools):
            if messages[0].content.startswith("You repair"):
                raise KeyboardInterrupt
            return super().chat(messages, tools)
    breaks = HELLO + '\n\ndef init():\n    Path(".minigitx").mkdir(exist_ok=True)\n'
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Esc([text("Goal: x.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2), block(V1), block(breaks)])
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.ui.errors == ["cancelled"] and s.plan_size == 0 and code(s) == V1
    assert any("Step 2" in n and "undone" in n for n in s.agent.pending_notes)


def test_a_stop_on_the_page_lands_during_a_streamed_specialist_call(tmp_path, monkeypatch):
    """The web page's Stop is a KeyboardInterrupt raised by the next event of the turn's thread: the runner must send events while a call streams."""
    class Streams(ScriptedProvider):
        def stream(self, messages, tools):
            for _ in range(60):
                yield TextDelta("x")
            yield self.chat(messages, tools)
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Streams([text("Goal: x.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2), block(V1)])
    s.agent.stream = True
    seen = []

    def ui(kind, data):
        seen.append(kind)
        if kind == "specialist_tick":
            raise KeyboardInterrupt
    monkeypatch.setattr(type(s.ui), "__call__", lambda self, kind, data: ui(kind, data))
    cli.run_turn(s, WATCH, "build a mini git")
    assert "specialist_tick" in seen and s.plan_size == 0 and not (s.ws.root / "minigit.py").exists()
    assert "text_delta" not in seen[seen.index("specialist_tick"):]                         # the specialists' text stays out of the answer


def test_a_streamed_reply_that_loops_is_a_failed_call(tmp_path, monkeypatch):
    class Streams(ScriptedProvider):
        def stream(self, messages, tools):
            yield TextDelta("x")
            yield self.chat(messages, tools)
    bad = Reply(Message("assistant", "x" * 50), "loop", Usage())
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Streams([text("Goal: x.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2), bad, block(V1), block(HELLO)])
    s.agent.stream = True
    run(s)
    assert "def init" in code(s) and len(calls(s)) == 3


def test_the_main_agents_read_of_the_file_is_forgotten_after_a_specialist_wrote_it(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(HELLO), block(HELLO)], files={"minigit.py": V1})
    p = s.ws.path("minigit.py")
    st = p.stat()
    s.ws.reads[p] = FileStamp(st.st_mtime_ns, st.st_size, digest="x")
    run(s)
    assert p not in s.ws.reads
    last = s.agent.pending_notes[-1]                           # all proved: no last check, so the note is still waiting for the next request
    assert "built by the specialists" in last and "minigit.py" in last and "again" in last


def test_a_limit_stops_the_runner_and_the_plan(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [], answers=("a",))
    s.permissions.mode = "plan"
    s.agent.provider = ScriptedProvider([text(SPLIT2), block(V1)])
    s.agent.stop_reason = "completed"
    s.limits = Limits(0, None, None, None)                                                  # (the split doesn't check limits: the plan is approved, then the Builder may not start)
    assert s.after_plan(ANSWER2) is None
    assert s.plan_size == 0 and s.permissions.mode == "default" and len(s.agent.provider.replies) == 1 and not (s.ws.root / "minigit.py").exists()
    assert any(e[0] == "limit" for e in s.ui.events)


def test_a_model_that_never_answers_ends_the_plan_instead_of_failing_every_step(tmp_path, monkeypatch):
    class Down(ScriptedProvider):
        def chat(self, messages, tools):
            if messages[0].content.startswith("You write"):
                raise ProviderError("down")
            return super().chat(messages, tools)
    s = specialists(tmp_path, monkeypatch, [])
    s.agent.provider = Down([text("Goal: x.\n\n1. minigit.py: init\n2. minigit.py: hello"), text(SPLIT2)])
    cli.run_turn(s, WATCH, "build a mini git")
    assert s.plan_size == 0 and s.permissions.mode == "default" and s.ui.errors == []


def test_the_cost_of_a_specialist_call_is_counted(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1), block(HELLO)])
    before = s.costs.total_usage().output_tokens
    s.agent.provider.replies[2] = Reply(Message("assistant", f"```python\n{V1}```"), "end", Usage(input_tokens=50, output_tokens=7))
    run(s)
    assert s.costs.total_usage().output_tokens - before >= 7 and s.reported_tokens == 0 and s.limits.tokens >= 57


def test_with_the_flag_off_the_main_agent_does_the_steps_as_before(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(program(2), 2)], split="\n".join(TWO), answer=ANSWER2)
    run(s)
    assert len(requests(s)) == 3 and calls(s) == [] and [v for _, v in s.ui.proofs()] == ["proved"] * 5


def test_a_plan_with_a_step_that_is_not_python_gives_that_step_to_the_main_agent(tmp_path, monkeypatch):
    from harness.messages import ToolCall
    from harness.providers.fake import tool_calls
    split = ("minigit.py | add init | python minigit.py init | creates .minigit/HEAD\nminigit.py | write the notes | python minigit.py init | creates .minigit/HEAD\n"
             "minigit.py | add hello | python minigit.py hello | prints hello world")
    split = split.replace("minigit.py | write the notes", "notes.txt | write the notes")
    main_agent = [tool_calls(ToolCall("n1", "write_file", {"path": "notes.txt", "content": "notes"})), tool_calls(ToolCall("n2", "run_shell", {"command": "true"})), text("Done.")]
    s = specialists(tmp_path, monkeypatch, [block(V1), *main_agent, block(V2)], split=split,
                    answer="Goal: x.\n\n1. minigit.py: a\n2. notes.txt: b\n3. minigit.py: c")
    run(s)
    assert len(calls(s)) == 2 and len(requests(s)) == 2 and (s.ws.root / "notes.txt").read_text() == "notes"          # the plan, the notes step (with step 1's note)
    assert "def hello" in code(s) and s.plan_size == 0


# --- taint (T31) -----------------------------------------------------------------------------------------------------------------------------

def test_a_file_shown_to_a_specialist_counts_as_read_only_if_it_was_there_when_the_plan_was_approved(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [block(V1), block(HELLO)])
    s.permissions.taint.trusted = False
    run(s)
    assert s.permissions.taint.reads == 0 and s.permissions.taint.sources == []             # minigit.py was made by the plan: not a read of someone else's file

    s = specialists(tmp_path / "again", monkeypatch, [block(HELLO), block(HELLO)], files={"minigit.py": V1})
    s.permissions.taint.trusted = False
    run(s)
    assert s.permissions.taint.reads >= 1 and any("minigit.py" in x for x in s.permissions.taint.sources)

    s = specialists(tmp_path / "trusted", monkeypatch, [block(HELLO), block(HELLO)], files={"minigit.py": V1})
    run(s)
    assert s.permissions.taint.reads == 0                                                   # a trusted folder: files don't count


# --- the eval, end to end ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(not shutil.which("git"), reason="the judge needs git")
def test_the_eval_flow_goes_through_with_a_scripted_model_and_specialists_on(tmp_path, monkeypatch, capsys):
    from harness.session import Session
    ev = load_eval()
    monkeypatch.setattr("harness.config.Settings", __import__("functools").partial(__import__("harness.config", fromlist=["Settings"]).Settings, plan_steps=True))      # the script builds its own Settings: the split build is what this test is about
    nine = "\n".join([
        "minigit.py | add init | python minigit.py init | creates .minigit/HEAD",
        "minigit.py | add hash-object | python minigit.py hash-object -w file.txt | prints an id",
        "minigit.py | add add | python minigit.py add a.txt b.txt | creates .minigit/index",
        "minigit.py | add commit | python minigit.py commit -m first | prints an id",
        "minigit.py | add log | python minigit.py log | prints first",
        "minigit.py | add branch | python minigit.py branch dev | creates .minigit/refs/heads/dev",
        "minigit.py | add checkout | python minigit.py checkout dev | nothing to check",
        "minigit.py | add push | python minigit.py push remote | creates remote/.minigit/refs/heads/main",
        "minigit.py | add serve | python minigit.py serve {port} | page shows first"])
    replies = [text("Goal: mini git.\n\n" + "\n".join(f"{i}. minigit.py: step {i}" for i in range(1, 10))), text(nine), text(nine), *[text("I cannot say.")] * 4]         # the re-split (the formats are in no step; the first is kept), then the Tester for step 7, which has no proof: 4 calls, no accepted line
    replies.append(block(program(0)))                                                       # step 1: the whole new file
    grown = [block(program(0).replace("# step 0", f"# step {k}") + f"\ndef extra{k}():\n    return {k}\n") for k in range(2, 10)]
    from harness.messages import ToolCall
    from harness.providers.fake import tool_calls
    main_step = [tool_calls(ToolCall("c1", "run_shell", {"command": "true"})), text("Done.")]              # step 7 has no harness proof: the main agent's
    replies += [*grown[:5], *main_step, *grown[6:], text("All nine work.")]
    scripted = ScriptedProvider(replies)
    monkeypatch.setattr("harness.context.rolling.Rolling.start", lambda self: None)
    monkeypatch.setattr(Session, "make_provider", lambda self, model, main=False: scripted)
    found, facts = ev.build(SimpleNamespace(model="scripted", engine="ollama", window=32768, specialists=True, out=tmp_path / "results.json"))
    shown = capsys.readouterr().out
    assert scripted.replies == [] and facts["stop"] == "completed" and facts["specialist_calls"] == 12
    assert "specialist builder" in shown and "proof proved" in shown and "the proofs, run again" in shown and "9. minigit.py: add serve: proved" in shown
    before = tmp_path / "minigit.before_last_check.py"
    assert before.is_file() and before.read_text(encoding="utf-8") == found.read_text(encoding="utf-8")
    assert [n for n, why in ev.judge(found) if why] == [] and [n for n, why in ev.judge(before) if why] == []


def test_a_key_in_the_file_is_hidden_from_the_builder_and_a_post_tool_hook_sees_the_write(tmp_path, monkeypatch):
    """What the specialists read is redacted as the main agent's reads are, and after-write hooks (a formatter, a linter) run on their writes too."""
    key = "sk-ant-" + "a1B2c3D4" * 4
    s = specialists(tmp_path, monkeypatch, [block(HELLO), block(HELLO)], files={"minigit.py": V1 + f"\nKEY = '{key}'\n"})
    seen = []
    s.agent.hooks = SimpleNamespace(user_prompt=lambda text_: SimpleNamespace(decision=None, failed=False, context=""), post_tool=lambda call, tool, result: seen.append(call.name) or SimpleNamespace(context="", failed=False))
    s.agent.apply_hooks = lambda call, tool, decision: decision
    run(s)
    assert all(key not in m[1].content for m in calls(s)) and "def init" in calls(s)[0][1].content
    assert key in code(s) and seen and set(seen) <= {"write_function", "write_file"}
