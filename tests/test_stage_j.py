"""Stage J: a file that can't be read or parsed is an error, never "empty". Only a missing file is empty; nothing is written over a damaged one."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import config, plugins
from harness.automemory import AutoMemory
from harness.config import Busy, ConfigError, DamagedFile, atomic_write, read_json, write_setting
from harness.journal import Journal, JournalFile, make_journal_tools
from harness.journal import update as update_journal
from harness.providers.engine import Engine, EngineError, Running
from harness.security import trust
from tests.test_journal import VALID, Quiet, change, make_session

GARBAGE = b"{ this is not json \xff\xfe"


def damaged(path: Path, data: bytes = GARBAGE) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


# --- read_json, atomic_write, write_setting --------------------------------------------------------

def test_a_missing_file_is_empty_and_anything_else_wrong_is_an_error(tmp_path):
    assert read_json(tmp_path / "none.json") is None
    for name, data in (("garbage", GARBAGE), ("empty", b""), ("list", b"[1]"), ("text", b"3")):
        damaged(tmp_path / name, data)
        with pytest.raises(DamagedFile, match="is damaged .*nothing was written to it"):
            read_json(tmp_path / name)
    (tmp_path / "ok").write_text('{"a": 1}')
    assert read_json(tmp_path / "ok") == {"a": 1}
    assert read_json(tmp_path / "ok", dict) == {"a": 1}
    damaged(tmp_path / "obj", b"{}")
    with pytest.raises(DamagedFile):
        read_json(tmp_path / "obj", list)


def test_a_locked_file_is_busy_not_empty(tmp_path, monkeypatch):
    (tmp_path / "f.json").write_text("{}")
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError("in use")))
    with pytest.raises(Busy, match="locked by another program"):
        read_json(tmp_path / "f.json")
    assert issubclass(Busy, ConfigError) and issubclass(DamagedFile, ConfigError)


def test_write_setting_never_overwrites_a_damaged_file(tmp_path):
    path = tmp_path / "settings.json"
    before = damaged(path)
    with pytest.raises(DamagedFile):
        write_setting(path, "theme", "hud")
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
    new = tmp_path / "sub" / "new.json"                      # a missing file is made
    write_setting(new, "a", 1)
    write_setting(new, "b", 2)
    assert json.loads(new.read_text()) == {"a": 1, "b": 2}


def test_atomic_write_leaves_the_old_file_when_it_fails_and_retries_a_busy_replace(tmp_path, monkeypatch):
    path = tmp_path / "f.txt"
    path.write_text("old")
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("busy")))
    with pytest.raises(PermissionError):
        atomic_write(path, "new")
    assert path.read_text() == "old" and not list(tmp_path.glob("*.tmp"))
    calls = []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("busy")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    atomic_write(path, "new")
    assert path.read_text() == "new" and len(calls) == 3


def test_a_write_that_fails_part_way_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "f.txt"
    path.write_text("old")
    real = os.fdopen

    class Full:
        def __init__(self, fd, *a, **k):
            self.f = real(fd, *a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def write(self, text):
            raise OSError("disk full")

    monkeypatch.setattr(os, "fdopen", Full)
    with pytest.raises(OSError):
        atomic_write(path, "new")
    assert path.read_text() == "old" and not list(tmp_path.glob("*.tmp"))


# --- trust, plugins ----------------------------------------------------------------------------------

def test_trust_fails_closed_says_why_and_never_rewrites(tmp_path):
    folder, home = tmp_path / "proj", tmp_path / "home"
    folder.mkdir()
    assert trust.status(home) == "" and not trust.is_trusted(folder, home)      # missing: empty, no complaint
    trust.set_trusted(folder, home, True)
    assert trust.is_trusted(folder, home)
    before = damaged(home / trust.FILE)
    assert not trust.is_trusted(folder, home) and not trust.is_answered(folder, home)
    assert "is damaged" in trust.status(home) and "no folder counts as trusted" in trust.status(home)
    with pytest.raises(DamagedFile):
        trust.set_trusted(folder, home, True)
    assert (home / trust.FILE).read_bytes() == before


def test_plugin_state_is_an_error_and_loads_nothing(tmp_path):
    assert plugins.read_state(tmp_path) == {}
    before = damaged(tmp_path / "plugins.json")
    with pytest.raises(DamagedFile):
        plugins.read_state(tmp_path)
    with pytest.raises(DamagedFile):
        plugins.set_enabled("x", tmp_path, False)
    found, warnings = plugins.installed(tmp_path)
    assert found == [] and "is damaged" in warnings[0]
    assert (tmp_path / "plugins.json").read_bytes() == before


# --- notes -------------------------------------------------------------------------------------------

def test_a_note_that_doesnt_parse_is_listed_and_never_replaced(tmp_path):
    memory = AutoMemory(tmp_path / "notes")
    memory.save("Use tabs", "user", "wants tabs")
    before = damaged(tmp_path / "notes" / "use-spaces.md", b"no front matter at all\n")
    assert [p.name for p in memory.damaged()] == ["use-spaces.md"]
    assert [n.title for n in memory.notes()] == ["Use tabs"]
    with pytest.raises(DamagedFile, match="use-spaces.md is damaged"):
        memory.save("Use spaces", "user", "wants spaces")
    with pytest.raises(DamagedFile):
        memory.vouch("use-spaces")
    assert (tmp_path / "notes" / "use-spaces.md").read_bytes() == before
    assert memory.save("Use tabs", "user", "still tabs").title == "Use tabs"     # a good note is still replaced


# --- journal -----------------------------------------------------------------------------------------

def test_a_journal_that_cant_be_read_is_damaged_and_never_replaced(tmp_path):
    jf = JournalFile(tmp_path)
    assert jf.read() is None
    before = damaged(jf.path, b"# Goal\n\xff\xfe not utf-8")
    with pytest.raises(DamagedFile):
        jf.read()
    with pytest.raises(DamagedFile):
        jf.write(Journal(VALID))
    with pytest.raises(DamagedFile):
        update_journal(None, jf, [], None, "me")
    tools = {t.name: t for t in make_journal_tools(jf, SimpleNamespace(active=False, sources=[]), lambda: "me")}
    assert tools["update_progress"].fn("Goal", "x").startswith("Error: ") and "is damaged" in tools["update_progress"].fn("Goal", "x")
    assert jf.path.read_bytes() == before


def test_a_journal_without_our_headings_is_copied_to_bak_once(tmp_path):
    jf = JournalFile(tmp_path)
    jf.path.parent.mkdir(parents=True)
    jf.path.write_text("my own notes\n", encoding="utf-8")
    jf.write(Journal(VALID))
    bak = jf.path.with_name("progress.md.bak")
    assert bak.read_text() == "my own notes\n" and "progress.md.bak" in jf.notice
    jf.write(Journal(VALID))
    assert bak.read_text() == "my own notes\n" and jf.notice == ""             # once; the .bak is never overwritten
    assert jf.read().body == VALID.strip()


def test_session_says_once_and_turns_a_damaged_journal_off(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, journal_text=VALID, journal="on")
    path = s.journal.path
    before = damaged(path, b"\xff\xfe\xfd")
    s.reload_memory()                                                         # the start of a chat reads it
    assert s.settings.journal == "off" and any("is damaged" in w for w in s.ui.warnings)
    s.settings.journal = "on"
    change(s)
    s.ui.warnings.clear()
    s.after_turn()                                                            # the after-turn hook: warns, then off for this run
    assert [w for w in s.ui.warnings if "is damaged" in w] and s.settings.journal == "off"
    s.after_turn()
    assert len([w for w in s.ui.warnings if "is damaged" in w]) == 1
    assert path.read_bytes() == before


# --- caches: quarantined and rebuilt ---------------------------------------------------------------

def test_a_damaged_environment_cache_is_moved_aside_and_rebuilt(tmp_path, monkeypatch, capsys):
    from harness import environment
    cache = tmp_path / "environment.json"
    before = damaged(cache)
    facts = {"tools": {"git": "2"}, "models": []}
    monkeypatch.setattr(environment, "gather", lambda *a: facts)
    assert "git 2" in environment.probe("http://x", "m", cache=cache)
    assert (tmp_path / "environment.json.damaged").read_bytes() == before
    assert json.loads(cache.read_text())["facts"] == facts
    assert "was damaged" in capsys.readouterr().err
    environment.probe("http://x", "m", cache=cache)                           # fine now: silent
    assert capsys.readouterr().err == ""


def test_a_damaged_mcp_cache_is_moved_aside(tmp_path, capsys):
    from harness.mcp import load_cache
    path = tmp_path / "s-1.json"
    assert load_cache(path) is None and capsys.readouterr().err == ""         # missing: silent
    damaged(path)
    assert load_cache(path) is None
    assert (tmp_path / "s-1.json.damaged").exists() and not path.exists() and "was damaged" in capsys.readouterr().err


def test_engine_join_has_three_different_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    engine = Engine()
    state = tmp_path / "cache" / "engine.json"
    with pytest.raises(EngineError, match="is missing"):
        engine.join("m", 1000)
    damaged(state)
    with pytest.raises(EngineError, match="was damaged"):
        engine.join("m", 1000)
    assert state.with_name("engine.json.damaged").exists()
    state.write_text(json.dumps(Running("other", 1000, 1, "k").__dict__))
    with pytest.raises(EngineError, match="different model or size"):
        engine.join("m", 1000)


def test_a_damaged_benchmark_cache_is_kept_and_the_run_goes_on(tmp_path, monkeypatch, capsys):
    from harness.context import bench, hardware
    path = tmp_path / "hardware.json"
    before = damaged(path)
    monkeypatch.setattr(bench, "cache_path", lambda: path)
    monkeypatch.setattr(hardware, "usable_memory", lambda base: (1, 2))
    monkeypatch.setattr(bench, "cache_key", lambda *a: "k")
    bench.remember("m", None, 5.0, "q8_0", 4096, [(4096, SimpleNamespace(ok=True, tok_s=9.0))])
    assert path.read_bytes() == before and "wasn't saved" in capsys.readouterr().err


# --- catch sites: one line, no traceback -------------------------------------------------------------

def test_a_command_that_meets_a_damaged_file_prints_one_error_line(tmp_path, monkeypatch):
    from harness.cli import run_line

    class UI(Quiet):
        errors: list = []

        def error(self, text_):
            self.errors.append(text_)

    def run(session, rest):
        raise DamagedFile("x.json is damaged (bad): fix it or move it away; nothing was written to it")

    session = SimpleNamespace(ui=UI())
    session.exclusive = None
    command = SimpleNamespace(name="window", kind="local", run=run)
    commands = SimpleNamespace(parse=lambda line: (command, ""))
    assert run_line(session, None, commands, "/window 5000") is True
    assert session.ui.errors == ["x.json is damaged (bad): fix it or move it away; nothing was written to it"]


def test_setup_stops_with_the_message_when_settings_are_damaged(tmp_path, monkeypatch):
    from harness import setup
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    monkeypatch.setattr(setup, "pick", lambda *a: "ollama")
    monkeypatch.setattr(setup, "ollama_settings", lambda *a: {"model": "m"})
    before = damaged(tmp_path / "settings.json")
    said = []
    assert setup.main(ask=lambda *_: "", say=said.append) == 1
    assert "is damaged" in said[-1] and (tmp_path / "settings.json").read_bytes() == before


def test_start_up_warns_about_damaged_user_files(tmp_path, monkeypatch):
    from harness import cli
    monkeypatch.setattr(cli, "USER_DIR", tmp_path)
    assert cli.damaged_files() == []
    damaged(tmp_path / trust.FILE)
    damaged(tmp_path / "plugins.json")
    assert len(cli.damaged_files()) == 2


def test_the_start_up_trust_question_survives_a_damaged_trust_file(tmp_path, monkeypatch):
    from harness import cli
    s = make_session(tmp_path, monkeypatch, trusted=False)
    before = damaged(config.USER_DIR / trust.FILE)
    errors = []
    s.ui.error = errors.append
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(s, "ask_user", lambda *a: "y")
    cli.ask_trust(s)                                                          # no exception, no write
    assert len(errors) == 1 and "is damaged" in errors[0]
    assert (config.USER_DIR / trust.FILE).read_bytes() == before


def test_a_settings_file_that_isnt_text_is_a_config_error_at_start_up(tmp_path):
    damaged(tmp_path / "settings.json", b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError, match="is damaged"):
        config.read_layer(tmp_path / "settings.json")
