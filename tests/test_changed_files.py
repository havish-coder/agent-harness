"""Upgrade U4: the model is told when a file it read was changed by someone else."""
import os

import pytest

from harness import config
from harness.config import Settings
from harness.security.trust import set_trusted
from harness.session import Session
from harness.tui.plain import PlainUI
from harness.workspace import SEEN_MAX, Workspace


class Quiet(PlainUI):
    def __call__(self, kind, data):
        pass

    def warn(self, text_):
        pass


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir()
    set_trusted(root, config.USER_DIR, True)
    return Session(Settings(save_chats=False, auto_memory="off", journal="off", file_history=False, todo=False,
                            tool_search="off", permission_mode="bypass"), Workspace(root), Quiet(), None)


def tool(s, name, **args):
    return s.agent.tools.get(name).fn(**args)


def outside_edit(path, text):
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))      # a clearly new mtime


def test_a_change_is_said_once_with_a_diff(s):
    f = s.ws.root / "a.txt"
    f.write_text("one\ntwo\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    assert s.file_notes() == []                                             # nothing changed yet
    outside_edit(f, "one\nTWO\n")
    notes = s.file_notes()
    assert len(notes) == 1 and "a.txt was changed since you last read it" in notes[0]
    assert "-two" in notes[0] and "+TWO" in notes[0]
    assert s.file_notes() == []                                             # said once


def test_a_touch_with_the_same_content_is_not_a_change(s):
    f = s.ws.root / "a.txt"
    f.write_text("same\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    outside_edit(f, "same\n")
    assert s.file_notes() == []


def test_the_agents_own_writes_are_not_reported(s):
    f = s.ws.root / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    tool(s, "edit_file", path="a.txt", old_string="one", new_string="two")
    tool(s, "write_file", path="b.txt", content="new\n")
    assert s.file_notes() == [] and s.ws.changed_since_read() == []


def test_a_change_after_the_agents_own_edit_is_diffed_against_the_edit(s):
    f = s.ws.root / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    tool(s, "edit_file", path="a.txt", old_string="one", new_string="two")
    outside_edit(f, "three\n")
    [note] = s.file_notes()
    assert "-two" in note and "+three" in note


def test_a_big_file_is_only_said_to_have_changed(s):
    f = s.ws.root / "big.txt"
    f.write_text("x\n" * (SEEN_MAX // 2 + 10), encoding="utf-8")
    tool(s, "read_file", path="big.txt")
    outside_edit(f, "y\n" * (SEEN_MAX // 2 + 10))
    [note] = s.file_notes()
    assert "big.txt was changed" in note and "Read it again" in note and "+y" not in note


def test_the_diff_is_fenced_as_untrusted(s):
    f = s.ws.root / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    outside_edit(f, "two\n")
    assert '<untrusted source="changed file a.txt">' in s.file_notes()[0]


def test_a_deleted_file_is_skipped(s):
    f = s.ws.root / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    f.unlink()
    assert s.file_notes() == []


def test_the_agent_gets_the_note_between_steps(s):
    from harness.providers.fake import ScriptedProvider, text
    f = s.ws.root / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    tool(s, "read_file", path="a.txt")
    outside_edit(f, "two\n")
    s.agent.provider = p = ScriptedProvider([text("ok")])
    s.agent.stream = False
    s.agent.run("go")
    assert any("changed since you last read it" in str(m.content) for m in p.requests[0][0])


def make_session(tmp_path, monkeypatch, files=None, **settings):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir()
    for name, content in (files or {}).items():
        (root / name).write_text(content, encoding="utf-8")
    set_trusted(root, config.USER_DIR, True)
    base = dict(save_chats=False, auto_memory="off", journal="off", todo=False, tool_search="off", permission_mode="bypass")
    session = Session(Settings(**(base | settings)), Workspace(root), Quiet(), None)
    session.agent.stream = False
    return session


def test_a_rewind_that_restores_a_file_leaves_no_changed_since_you_read_it_note(tmp_path, monkeypatch):
    from harness.commands import load_commands
    from harness.messages import ToolCall
    from harness.providers.fake import ScriptedProvider, text, tool_calls
    s = make_session(tmp_path, monkeypatch, files={"a.txt": "one\n"}, file_history=True)
    s.agent.provider = ScriptedProvider([tool_calls(ToolCall("r", "read_file", {"path": "a.txt"})),
                                         tool_calls(ToolCall("e", "edit_file", {"path": "a.txt", "old_string": "one", "new_string": "two"})),
                                         text("done")])
    s.agent.run("change it")
    assert s.file_notes() == [] and s.ws.reads                                  # the model has read the file
    command, args = load_commands(s.ws.root).parse("/rewind 1 code")
    assert "a.txt" in command.run(s, args) and (s.ws.root / "a.txt").read_text(encoding="utf-8") == "one\n"
    assert s.ws.changed_since_read() == [] and s.file_notes() == []


def test_a_sub_agents_reads_do_not_make_notes_for_the_parent(tmp_path, monkeypatch):
    from harness.messages import ToolCall
    from harness.providers.fake import ScriptedProvider, text, tool_calls
    s = make_session(tmp_path, monkeypatch, files={"secret.txt": "one\n"})
    s.provider.inner = ScriptedProvider([tool_calls(ToolCall("d", "delegate", {"agent": "explore", "task": "look"})),
                                         tool_calls(ToolCall("r", "read_file", {"path": "secret.txt"})),
                                         text("it says one"), text("ok")])
    s.agent.run("ask the explorer")
    outside_edit(s.ws.root / "secret.txt", "two\n")
    assert s.file_notes() == []                    # the parent never read secret.txt: a diff of it would be a note about nothing it knows
