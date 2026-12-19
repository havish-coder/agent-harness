"""/why: what blocked the last calls that did not run."""
from harness.commands import load_commands
from harness.messages import ToolCall
from tests.test_proof_flow import Rec, make_session


def why(s):
    command, args = load_commands(s.ws.root).parse("/why")
    return command.run(s, args)


def test_a_rule_a_user_no_and_plan_mode_each_show_their_reason(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec())
    assert "no call has been refused" in why(s)
    s.on_event("tool_refused", (ToolCall("1", "run_shell", {"command": "rm -rf x"}), "denied by the rule run_shell(rm *) (project)"))
    s.on_event("tool_denied", ToolCall("2", "write_file", {"path": "a.py", "content": "x"}))
    s.on_event("tool_refused", (ToolCall("3", "edit_file", {"path": "b.py"}), "plan mode is on: only what reads is allowed"))
    s.on_event("tool_refused", (ToolCall("4", "read_file", {"path": "../x"}), "'../x' is outside the workspace. Tools can only use files inside it"))
    lines = why(s).splitlines()
    assert lines[1].startswith("read_file(../x): ") and f"inside {s.ws.root}" in lines[2]       # newest first
    assert lines[3].startswith("edit_file(b.py): plan mode is on") and "/mode default" in lines[4]
    assert lines[5] == "write_file(a.py): you said no"                                           # the user's own no has no hint
    assert "run_shell(rm -rf x): denied by the rule run_shell(rm *) (project)" in lines[6] and "/permissions" in lines[7]


def test_only_the_last_ten_are_kept_and_events_still_reach_the_screen(tmp_path, monkeypatch):
    ui = Rec()
    s = make_session(tmp_path, monkeypatch, ui=ui)
    seen = []
    s.ui = lambda kind, data: seen.append(kind)
    for n in range(12):
        s.on_event("tool_denied", ToolCall(str(n), "write_file", {"path": f"f{n}"}))
    assert len(s.refusals) == 10 and s.refusals[0][1] == "f11" and s.refusals[-1][1] == "f2"
    assert seen == ["tool_denied"] * 12
