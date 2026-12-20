"""The prompt profile: small models get less optional material in the system prompt (setting `profile`)."""
import pytest

from harness.automemory import Note
from harness.commands import load_commands
from harness.config import ConfigError, check_layer
from harness.context import prompt
from harness.context.prompt import (
    PROMPT_SHARE,
    PROMPT_SHARE_SMALL,
    SMALL_JOURNAL_CHARS,
    SMALL_MODEL_BILLIONS,
    cap_chars,
)
from harness.journal import Journal
from harness.journal import section_text as journal_section
from harness.memory import section_text
from harness.session import LAST_WORD, ROLE, how_text
from harness.skills import Skill
from tests.test_prompt import make_session


def show(size):
    def answer(base_url, path, body=None):
        return {"details": {"parameter_size": size}} if size else {}
    return answer


def loaded(tmp_path, monkeypatch, **settings):
    settings.setdefault("context_window", 32_768)
    """A session with a long HARNESS.md, journal, notes and skills."""
    (tmp_path / "project").mkdir(parents=True, exist_ok=True)
    (tmp_path / "project" / "HARNESS.md").write_text("Use tabs in every file.\n" * 400, encoding="utf-8")
    s = make_session(tmp_path, monkeypatch, **settings)
    s.load_memory()
    s.journal_doc = Journal(body="# Done\n" + "step done. " * 600)
    s.notes = [Note(name=f"n{i}", title=f"note {i}", description="a fact about the project " * 3, kind="project") for i in range(80)]
    s.skills = {f"skill{i}": Skill(f"skill{i}", "does a job that is described at some length " * 2, "body", tmp_path) for i in range(40)}
    s.rebuild_prompt()
    return s


def sizes(s):
    return {p.name: p.tokens for p in s.prompt.parts}


def test_small_caps_the_optional_sections_and_lowers_the_share(tmp_path, monkeypatch):
    full = sizes(loaded(tmp_path / "a", monkeypatch, profile="full"))
    s = loaded(tmp_path / "b", monkeypatch, profile="small")
    small = sizes(s)
    for name in ("project memory", "progress journal", "saved notes", "skills"):
        assert small[name] < full[name] // 2, name
    assert s.prompt.budget == int(32_768 * PROMPT_SHARE_SMALL) and PROMPT_SHARE_SMALL < PROMPT_SHARE
    assert "(cut: " in s.prompt.text and "read the file for the rest" in s.prompt.text


def test_full_keeps_the_original_share_and_text(tmp_path, monkeypatch):
    s = loaded(tmp_path, monkeypatch, profile="full")
    assert s.prompt.budget == int(32_768 * PROMPT_SHARE) and "(cut: " not in s.prompt.text
    auto = loaded(tmp_path / "x", monkeypatch)                       # auto, size unknown: the same bytes
    assert auto.profile == "full" and auto.prompt.text == s.prompt.text


def test_the_role_the_rules_and_the_last_word_are_the_same_in_both(tmp_path, monkeypatch):
    for name in ("full", "small"):
        s = loaded(tmp_path / name, monkeypatch, profile=name)
        how = how_text(s.settings.todo, s.settings.graph, s.settings.subagents)
        assert s.prompt.text.startswith(ROLE + "\n\n" + how) and s.prompt.text.endswith(LAST_WORD)
        if name == "full":                                           # nothing is cut
            assert section_text(s.memory, True) in s.prompt.text and journal_section(s.journal_doc, s.journal_fenced()) in s.prompt.text


def test_small_offers_the_same_tools(tmp_path, monkeypatch):
    full, small = (loaded(tmp_path / n, monkeypatch, profile=n) for n in ("full", "small"))
    assert [t.name for t in full.agent.tools] == [t.name for t in small.agent.tools]


@pytest.mark.parametrize("size,expected", [("4.0B", "small"), ("500M", "small"), ("8B", "small"), ("14.8B", "full"), ("", "full"), ("many", "full")])
def test_auto_follows_the_size_of_a_local_model(tmp_path, monkeypatch, size, expected):
    monkeypatch.setattr(prompt, "ollama", show(size))
    s = make_session(tmp_path, monkeypatch, model="qwen3:4b-instruct")
    assert s.profile == expected
    assert s.prompt.budget == int(8_192 * (PROMPT_SHARE_SMALL if expected == "small" else PROMPT_SHARE))


def test_auto_is_full_for_a_cloud_provider_and_never_asks(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("asked Ollama about a cloud model")
    monkeypatch.setattr(prompt, "ollama", refuse)
    assert prompt.choose_profile("auto", "anthropic", "claude", None)[0] == "full"
    assert SMALL_MODEL_BILLIONS == 8


def test_the_size_is_asked_once_per_model(monkeypatch):
    calls = []
    monkeypatch.setattr(prompt, "ollama", lambda *a, **k: calls.append(a) or {"details": {"parameter_size": "4.0B"}})
    assert prompt.parameter_billions(None, "m") == prompt.parameter_billions(None, "m") == 4.0
    assert len(calls) == 1


def test_switching_the_model_rebuilds_the_prompt_with_its_profile(tmp_path, monkeypatch):
    sizes_by_model = {"tiny:4b": "4.0B", "big:32b": "32B"}
    monkeypatch.setattr(prompt, "ollama", lambda base_url, path, body=None: {"details": {"parameter_size": sizes_by_model[body["model"]]}})
    s = make_session(tmp_path, monkeypatch, model="big:32b")
    assert s.profile == "full"
    s.switch_model("tiny:4b")
    assert s.profile == "small" and s.agent.messages[0].content == s.prompt.text
    assert s.prompt.budget == int(8_192 * PROMPT_SHARE_SMALL)
    assert s.use_model("big:32b") and s.profile == "full" and s.prompt.budget == int(8_192 * PROMPT_SHARE)


def test_the_commands_name_the_profile_and_why(tmp_path, monkeypatch):
    monkeypatch.setattr(prompt, "ollama", show("4.0B"))
    s = make_session(tmp_path, monkeypatch, model="qwen3:4b-instruct")
    def run(text):
        return load_commands(s.ws.root).parse(text)[0].run(s, text.partition(" ")[2])
    assert "profile: small (qwen3:4b-instruct is 4.0B)" in run("/prompt") and "15% allowed" in run("/prompt")
    assert "prompt profile: small (qwen3:4b-instruct is 4.0B)" in run("/context")


def test_the_setting_must_be_auto_small_or_full():
    check_layer({"profile": "small"}, "x")
    with pytest.raises(ConfigError):
        check_layer({"profile": "tiny"}, "x")
    with pytest.raises(ConfigError):
        check_layer({"profile": 4}, "x")


def test_cap_chars_says_how_much_was_cut():
    assert cap_chars("abc", 10) == "abc"
    out = cap_chars("x" * 2_000, SMALL_JOURNAL_CHARS)
    assert out.startswith("x" * SMALL_JOURNAL_CHARS) and "(cut: 500 characters; read the file for the rest)" in out
