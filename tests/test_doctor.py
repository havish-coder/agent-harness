"""M11: `harness doctor` and `/doctor`: every check's ok and problem path, no key printed, --fix only removes what is safe."""
import pytest

from harness import doctor
from harness.cli import main

FAKE_KEY = "sk-test-0123456789abcdef"


def ollama_says(monkeypatch, tags, caps=None):
    def fake(url, path, body=None):
        return tags if path == "/api/tags" else {"capabilities": caps} if caps is not None else {}
    monkeypatch.setattr(doctor, "ollama", fake)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A user folder and a plain workspace, with no Ollama answering and no key in the environment."""
    user, ws = tmp_path / "user", tmp_path / "ws"
    user.mkdir()
    ws.mkdir()
    monkeypatch.setattr("harness.config.USER_DIR", user)                    # load_settings reads this one
    ollama_says(monkeypatch, {"models": [{"name": "qwen3:4b-instruct"}]})        # a healthy Ollama; a test that wants it down says so
    return user, ws


def report(home, fix=False, env=None):
    return doctor.run(home[1], fix=fix, user_dir=home[0], environ={} if env is None else env)


def line(text, check_id):
    return [ln for ln in text.splitlines() if f"  {check_id}  " in ln]


def test_settings_ok_and_damaged(home):
    text, _ = report(home)
    assert line(text, "settings")[0].startswith("ok")
    (home[1] / ".harness").mkdir()
    bad = home[1] / ".harness" / "settings.json"
    bad.write_text("{nope", encoding="utf-8")
    text, code = report(home)
    assert line(text, "settings")[0].startswith("error") and str(bad) in text and code == 1
    assert bad.read_text(encoding="utf-8") == "{nope"              # never touched, even with --fix
    report(home, fix=True)
    assert bad.read_text(encoding="utf-8") == "{nope"


def test_settings_warnings_are_reported(home):
    (home[1] / ".harness").mkdir()
    (home[1] / ".harness" / "settings.json").write_text('{"no_such_setting": 1}', encoding="utf-8")
    text, code = report(home)
    assert line(text, "settings")[0].startswith("warn") and code == 0


def test_damaged_trust_and_plugins_files(home):
    assert line(report(home)[0], "files")[0].startswith("ok")
    (home[0] / "plugins.json").write_text("[", encoding="utf-8")
    text, code = report(home)
    assert line(text, "files")[0].startswith("error") and "plugins.json" in text and code == 1


def test_damaged_cache_is_moved_aside_only_by_fix(home):
    cache = home[0] / "cache"
    cache.mkdir()
    (cache / "environment.json").write_text("{bad", encoding="utf-8")
    text, code = report(home)
    assert line(text, "caches")[0].startswith("warn") and code == 0 and (cache / "environment.json").exists()
    text, _ = report(home, fix=True)
    assert "fixed" in text and not (cache / "environment.json").exists() and (cache / "environment.json.damaged").exists()
    assert line(report(home)[0], "caches")[0].startswith("ok")


def test_cloud_provider_key_never_printed(home):
    (home[0] / "settings.json").write_text('{"provider": "openai"}', encoding="utf-8")        # a project can't set the provider
    text, code = report(home)
    assert line(text, "provider")[0].startswith("error") and "OPENAI_API_KEY" in text and code == 1
    text, code = report(home, env={"OPENAI_API_KEY": FAKE_KEY})
    assert line(text, "provider")[0].startswith("ok") and FAKE_KEY not in text and FAKE_KEY[:8] not in text
    (home[0] / ".env").write_text(f"OPENAI_API_KEY={FAKE_KEY}\n", encoding="utf-8")        # from ~/.harness/.env
    text, _ = report(home)
    assert line(text, "provider")[0].startswith("ok") and FAKE_KEY not in text


def test_ollama_paths(home, monkeypatch):
    ollama_says(monkeypatch, {})
    assert line(report(home)[0], "ollama")[0].startswith("error")                      # nothing answers
    ollama_says(monkeypatch, {"models": [{"name": "other:1b"}]})
    text, _ = report(home)
    assert "ollama pull qwen3:4b-instruct" in text and "--check-model" in text
    ollama_says(monkeypatch, {"models": [{"name": "qwen3:4b-instruct"}]}, caps=["completion"])
    assert line(report(home)[0], "ollama")[0].startswith("warn")                       # no tools capability
    ollama_says(monkeypatch, {"models": [{"name": "qwen3:4b-instruct"}]}, caps=["completion", "tools"])
    assert line(report(home)[0], "ollama")[0].startswith("ok")
    ollama_says(monkeypatch, {"models": [{"name": "qwen3:4b-instruct"}]})              # Ollama reports no capabilities: fine
    assert line(report(home)[0], "ollama")[0].startswith("ok")


def test_ollama_skipped_for_a_cloud_provider(home):
    (home[0] / "settings.json").write_text('{"provider": "openai"}', encoding="utf-8")        # a project can't set the provider
    assert not line(report(home, env={"OPENAI_API_KEY": FAKE_KEY})[0], "ollama")


def test_git(home, monkeypatch):
    assert line(report(home)[0], "git")[0].startswith(("ok", "warn"))
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert line(report(home)[0], "git")[0].startswith("warn")
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/git")
    assert line(report(home)[0], "git")[0].startswith("ok")


def test_harness_repo_workspace_warns(home):
    assert line(report(home)[0], "workspace")[0].startswith("ok")
    (home[1] / "harness").mkdir()
    (home[1] / "harness" / "agent.py").write_text("", encoding="utf-8")
    (home[1] / "pyproject.toml").write_text('[project]\nname = "agent-harness"\n', encoding="utf-8")
    text, code = report(home)
    assert line(text, "workspace")[0].startswith("warn") and code == 0


def test_stale_lock_is_removed_by_fix_and_user_data_is_not(home):
    chats = home[0] / "projects" / "p" / "chats"
    chats.mkdir(parents=True)
    lock = chats / "abc.lock"
    lock.write_bytes(b"")
    notes = home[0] / "projects" / "p" / "memory" / "notes.md"
    notes.parent.mkdir()
    notes.write_text("my notes", encoding="utf-8")
    (home[1] / ".harness").mkdir()
    settings = home[1] / ".harness" / "settings.json"
    settings.write_text('{"max_steps": 7}', encoding="utf-8")
    text, _ = report(home)
    assert line(text, "locks")[0].startswith("warn") and lock.exists()
    text, _ = report(home, fix=True)
    assert "removed stale lock" in text and not lock.exists()
    assert notes.read_text(encoding="utf-8") == "my notes" and settings.read_text(encoding="utf-8") == '{"max_steps": 7}'
    assert line(report(home)[0], "locks")[0].startswith("ok")


def test_a_lock_this_process_holds_is_not_stale(home):
    from harness import lockfile
    lock = home[0] / "projects" / "chats.lock"
    assert lockfile.acquire(lock)
    try:
        assert line(report(home, fix=True)[0], "locks")[0].startswith("ok") and lock.exists()
    finally:
        lockfile.release(lock)


def test_cli_exit_codes_and_summary(home, monkeypatch, capsys):
    monkeypatch.setattr("harness.config.USER_DIR", home[0])
    monkeypatch.chdir(home[1])
    ollama_says(monkeypatch, {})
    with pytest.raises(SystemExit) as e:
        main(["doctor"])
    out = capsys.readouterr().out
    assert e.value.code == 1 and "error  ollama" in out and "1 error(s)" in out.splitlines()[-1]   # Ollama is down: an error
    ollama_says(monkeypatch, {"models": [{"name": "qwen3:4b-instruct"}]})
    with pytest.raises(SystemExit) as e:
        main(["doctor", "--fix"])
    assert e.value.code == 0 and "0 error(s)" in capsys.readouterr().out


def test_slash_doctor(home, monkeypatch):
    from types import SimpleNamespace

    from harness import commands
    monkeypatch.setattr("harness.config.USER_DIR", home[0])
    cmd = next(c for c in commands.builtin_commands() if c.name == "doctor")
    assert "error(s)" in cmd.run(SimpleNamespace(ws=SimpleNamespace(root=home[1])), "")
