"""Upgrade U14: `!command` runs a shell command for the user, with no model turn."""
import sys

import pytest

from harness import config
from harness.cli import handle_line
from harness.commands import load_commands
from harness.config import Settings
from harness.providers.fake import ScriptedProvider, text
from harness.security.trust import set_trusted
from harness.session import Session
from harness.tools.shell import detect_shell
from harness.tui.plain import PlainUI
from harness.workspace import Workspace

PY = f'"{sys.executable}"' if " " in sys.executable else sys.executable
if detect_shell().name.startswith(("PowerShell", "Windows PowerShell")):
    PY = "& " + PY


class Quiet(PlainUI):
    def __init__(self):
        super().__init__()
        self.events, self.infos = [], []

    def __call__(self, kind, data):
        self.events.append((kind, data))

    def warn(self, text_):
        pass

    def info(self, text_):
        self.infos.append(text_)


def make(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir()
    set_trusted(root, config.USER_DIR, True)
    s = Session(Settings(save_chats=False, auto_memory="off", journal="off", file_history=False, todo=False,
                         tool_search="off"), Workspace(root), Quiet(), None)
    s.agent.stream = False
    return s, load_commands(root)


def test_bang_runs_without_a_model_call_and_the_next_request_carries_it(tmp_path, monkeypatch):
    s, commands = make(tmp_path, monkeypatch)
    s.agent.provider = provider = ScriptedProvider([text("ok")])
    assert handle_line(s, None, commands, f"!{PY} -c \"print('hi from bang')\"") is True
    assert provider.requests == []                                   # no model turn
    assert "hi from bang" in s.ui.infos[-1] and "exit code 0" in s.ui.infos[-1]
    assert len(s.agent.pending_notes) == 1 and "The user ran a command themselves" in s.agent.pending_notes[0]
    s.agent.run("what happened?")
    sent = provider.requests[0][0][-1].content
    assert "hi from bang" in sent and "what happened?" in sent
    assert s.agent.pending_notes == []                               # said once


def test_bang_alone_shows_usage_and_runs_nothing(tmp_path, monkeypatch):
    s, commands = make(tmp_path, monkeypatch)
    assert handle_line(s, None, commands, "  !  ") is True
    assert "!command" in s.ui.infos[-1] and s.agent.pending_notes == []


def test_bang_runs_in_the_workspace_and_reports_failure(tmp_path, monkeypatch):
    s, commands = make(tmp_path, monkeypatch)
    handle_line(s, None, commands, f"!{PY} -c \"import os, sys; print(os.getcwd()); sys.exit(3)\"")
    assert "exit code 3" in s.ui.infos[-1] and (tmp_path / "proj").name in s.ui.infos[-1]


# --- what the model is told gets the same treatment as a run_shell result (upgrade U14) ----------------
SECRET_CMD = f"{PY} -c \"print('KEY=sk-' + 'a' * 24)\""
SECRET = "sk-" + "a" * 24


def make_with(tmp_path, monkeypatch, **settings):
    s, commands = make(tmp_path, monkeypatch)
    s.settings = Settings(save_chats=False, auto_memory="off", journal="off", file_history=False, todo=False,
                          tool_search="off", **settings)
    s.agent.redact_results = s.settings.redact_secrets
    s.agent.fence_untrusted = s.settings.fence_untrusted
    return s, commands


def test_bang_secret_is_hidden_from_the_model_but_not_the_user(tmp_path, monkeypatch):
    s, commands = make_with(tmp_path, monkeypatch, redact_secrets=True)
    handle_line(s, None, commands, f"!{SECRET_CMD}")
    assert SECRET not in s.agent.pending_notes[0] and "REDACTED" in s.agent.pending_notes[0]
    assert SECRET in s.ui.infos[-1]                                  # the user typed it: their screen is unchanged


def test_bang_secret_is_kept_when_redaction_is_off(tmp_path, monkeypatch):
    s, commands = make_with(tmp_path, monkeypatch, redact_secrets=False)
    handle_line(s, None, commands, f"!{SECRET_CMD}")
    assert SECRET in s.agent.pending_notes[0]


def test_bang_output_is_fenced_and_recorded_as_a_taint_source(tmp_path, monkeypatch):
    s, commands = make_with(tmp_path, monkeypatch, fence_untrusted=True, redact_secrets=True)
    s.permissions.taint.trusted = False                              # a folder you have not trusted
    handle_line(s, None, commands, f"!{PY} -c \"print('hello')\"")
    note = s.agent.pending_notes[0]
    assert '<untrusted source="! ' in note and "hello" in note and note.rstrip().endswith("</untrusted>")
    assert any(src.startswith("! ") for src in s.permissions.taint.sources)
    handle_line(s, None, commands, f"!{SECRET_CMD}")
    assert SECRET not in s.agent.pending_notes[1] and "<untrusted" in s.agent.pending_notes[1]   # redacted, then fenced


def test_bang_without_fencing_leaves_the_note_plain(tmp_path, monkeypatch):
    s, commands = make_with(tmp_path, monkeypatch, fence_untrusted=False)
    handle_line(s, None, commands, f"!{PY} -c \"print('hello')\"")
    assert "<untrusted" not in s.agent.pending_notes[0]


# --- edges ---------------------------------------------------------------------------------------------
def test_bang_that_outlives_its_timeout_is_stopped_and_reported(tmp_path, monkeypatch):
    from harness import session as session_mod
    s, commands = make(tmp_path, monkeypatch)
    monkeypatch.setattr(session_mod, "DEFAULT_TIMEOUT", 1)
    handle_line(s, None, commands, f"!{PY} -c \"import time; time.sleep(30)\"")
    assert "TIMED OUT after 1 s" in s.ui.infos[-1] and "TIMED OUT" in s.agent.pending_notes[0]


def test_bang_interrupt_propagates_and_kills_the_child(tmp_path, monkeypatch):
    import subprocess
    import time

    from harness.tools import shell as shell_mod
    made = []

    class Interrupting(subprocess.Popen):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

        def wait(self, timeout=None):
            if timeout is not None and timeout > 5:
                try:
                    super().wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                raise KeyboardInterrupt
            return super().wait(timeout=timeout)

        def communicate(self, *a, **k):
            return self.wait(timeout=k.get("timeout") or 60)

    s, commands = make(tmp_path, monkeypatch)
    monkeypatch.setattr(shell_mod.subprocess, "Popen", Interrupting)
    with pytest.raises(KeyboardInterrupt):
        handle_line(s, None, commands, f"!{PY} -c \"import time; time.sleep(30)\"")
    deadline = time.monotonic() + 5
    while made[0].poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    assert made[0].poll() is not None and s.agent.pending_notes == []


def test_bang_is_refused_when_a_sandbox_is_required_and_missing(tmp_path, monkeypatch):
    s, commands = make_with(tmp_path, monkeypatch, sandbox="on")
    s.sandbox = None
    marker = tmp_path / "proj" / "ran.txt"
    handle_line(s, None, commands, f"!{PY} -c \"open('ran.txt', 'w').write('x')\"")
    assert not marker.exists() and s.agent.pending_notes == []


def test_bang_note_stays_inside_the_clip_budget(tmp_path, monkeypatch):
    from harness.tools.shell import OUTPUT_BUDGET
    s, commands = make(tmp_path, monkeypatch)
    handle_line(s, None, commands, f"!{PY} -c \"print('x' * 500000); import sys; print('y' * 500000, file=sys.stderr)\"")
    assert len(s.agent.pending_notes[0]) < 2 * OUTPUT_BUDGET + 1_000
