"""A numeric context_window counts only with the provider it was written for."""
import json
from dataclasses import replace

import pytest

from harness import config
from harness.config import describe, load_settings
from harness.providers.base import ProviderError
from harness.session import Session
from harness.workspace import Workspace
from tests.test_stage_i import UI

QUIET = {"save_chats": False, "auto_memory": "off", "journal": "off", "file_history": False, "todo": False}


def start(tmp_path, monkeypatch, user, flags=None):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-for-tests-123456")
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text(json.dumps(user), encoding="utf-8")
    (tmp_path / "proj").mkdir(exist_ok=True)
    settings, _ = load_settings(tmp_path / "proj", flags)
    return Session(replace(settings, **QUIET), Workspace(tmp_path / "proj"), UI(), None)


GEMINI = {"provider": "gemini", "model": "gemini-2.5-flash"}


def test_a_cloud_flag_ignores_the_number_written_for_the_local_model(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768}, GEMINI)
    assert s.window == 1_000_000 and "your 32,768 is for ollama" in s.window_reason
    assert s.settings.context_window == "auto"


def test_a_number_with_no_provider_beside_it_is_for_the_default_provider(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"context_window": 32768}, GEMINI)
    assert s.window == 1_000_000


def test_a_number_from_the_same_file_as_its_provider_is_kept(tmp_path, monkeypatch):
    assert start(tmp_path, monkeypatch, {"provider": "gemini", "model": "gemini-2.5-flash", "context_window": 200000}).window == 200000
    assert start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768}).window == 32768


def test_a_number_from_the_command_line_is_kept(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768}, GEMINI | {"context_window": 50000})
    assert s.window == 50000


def test_the_switch_says_it_changed_the_window_in_config(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768})
    s.switch_provider("gemini", "gemini-2.5-flash")
    assert "context_window" in describe(s.settings) and s.settings.sources["context_window"] == "command"
    row = next(r for r in describe(s.settings).splitlines() if r.startswith("context_window"))
    assert "'auto'" in row and row.endswith("(command)")


def test_a_failed_switch_restores_the_source(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768})
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError):
        s.switch_provider("gemini", "gemini-2.5-flash")
    assert s.settings.context_window == 32768 and s.settings.sources["context_window"] == "user"


def test_the_same_provider_named_by_a_flag_keeps_its_number(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768}, {"provider": "ollama", "model": "qwen3:4b-instruct"})
    assert s.window == 32768 and s.settings.context_window == 32768


def test_the_reason_names_the_provider_the_number_was_for(tmp_path, monkeypatch):
    s = start(tmp_path, monkeypatch, {"provider": "ollama", "context_window": 32768}, GEMINI)
    assert "your 32,768 is for ollama" in s.window_reason
