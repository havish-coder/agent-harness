"""Stage G-f: sampling options per model (setting model_options), and the focus line in a plan step's request."""
import json

import pytest

from harness import config
from harness.config import ConfigError, check_layer, load_settings
from harness.plan import STEP_REQUEST
from harness.providers import engine
from harness.providers.engine import EngineProvider
from harness.providers.factory import make_provider
from harness.providers.ollama import OllamaProvider
from harness.tools import base
from tests.test_proof_flow import Rec, make_session


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test, or a later test file sees this one's."""
    monkeypatch.setattr(base, "SCALE", base.SCALE)


def test_sampling_parses_presence_penalty():
    assert engine.sampling("presence_penalty 1.5\ntop_k 20")["presence_penalty"] == 1.5
    assert engine.sampling("")["presence_penalty"] == 0.0


def layer(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_layers_merge_per_model_and_env_json(tmp_path, monkeypatch):
    user = tmp_path / "user"
    monkeypatch.setattr(config, "USER_DIR", user)
    layer(user / "settings.json", {"model_options": {"a": {"top_k": 20, "top_p": 0.9}, "b": {"top_k": 1}}})
    layer(tmp_path / ".harness" / "settings.json", {"model_options": {"a": {"top_p": 0.95}, "c": {"min_p": 0.1}}})
    s, _ = load_settings(tmp_path, environ={})
    assert s.model_options == {"a": {"top_k": 20, "top_p": 0.95}, "b": {"top_k": 1}, "c": {"min_p": 0.1}}
    s, _ = load_settings(tmp_path, environ={"HARNESS_MODEL_OPTIONS": '{"a": {"top_k": 5}}'})
    assert s.model_options["a"] == {"top_k": 5, "top_p": 0.95} and s.model_options["b"] == {"top_k": 1}


def test_validator():
    data = {"model_options": {"m": {"top_k": 20, "bogus": 1}}}
    warnings = check_layer(data, "user")
    assert data["model_options"] == {"m": {"top_k": 20}} and sum("bogus" in w for w in warnings) == 1
    for bad in ({"m": {"top_p": True}}, {"m": {"top_p": "x"}}, {"m": 1}):
        with pytest.raises(ConfigError):
            check_layer({"model_options": bad}, "user")
    assert any("Qwen" in w for w in check_layer({"model_options": {"m": {"temperature": 0}}}, "user"))


def test_ollama_request_options_win_over_temperature():
    p = make_provider("ollama", "m", temperature=0.7, options={"temperature": 0.6, "presence_penalty": 1.2})
    assert isinstance(p, OllamaProvider) and p.options["temperature"] == 0.6 and p.options["presence_penalty"] == 1.2
    assert make_provider("ollama", "m", temperature=0.7).options["temperature"] == 0.7


def test_engine_provider_extra_and_backup(monkeypatch):
    class Eng:
        users = set()

        def ensure(self, *a):
            return type("R", (), {"port": 1, "key": "k"})()
    monkeypatch.setattr(engine, "read_model", lambda *a: type("M", (), {"options": {"temperature": 0.6, "top_k": 20, "presence_penalty": 0.0}})())
    ep = EngineProvider("m", 8192, None, cache="f16", temperature=0.9, options={"presence_penalty": 1.2}, engine=Eng())
    extra = ep.provider().extra
    assert extra["presence_penalty"] == 1.2 and extra["top_k"] == 20 and extra["temperature"] == 0.9 and extra["parallel_tool_calls"]


def sess(tmp_path, monkeypatch, **kw):
    return make_session(tmp_path, monkeypatch, ui=Rec(), **({"model": "think", "model_options": {"think": {"presence_penalty": 1.2}}} | kw))


def test_session_gives_options_only_to_the_named_model(tmp_path, monkeypatch):
    s = sess(tmp_path, monkeypatch, temperature=0.9)
    assert s.make_provider("think").options["presence_penalty"] == 1.2 and s.make_provider("think").options["temperature"] == 0.9
    assert "presence_penalty" not in s.make_provider("other").options


def test_direct_engine_and_its_backup_get_them(tmp_path, monkeypatch):
    s = sess(tmp_path, monkeypatch)
    monkeypatch.setattr(type(s), "direct", lambda self: True)
    ep = s.make_provider("think", main=True)
    assert isinstance(ep, EngineProvider) and ep.options == {"presence_penalty": 1.2} and ep.backup.options["presence_penalty"] == 1.2
    assert s.make_provider("other", main=True).options == {}


def test_precedence_temperature_then_model_options(tmp_path, monkeypatch):
    s = sess(tmp_path, monkeypatch, temperature=0.9, model_options={"think": {"temperature": 0.6}})
    assert s.make_provider("think").options["temperature"] == 0.6


def test_summary_and_plan_model_providers_get_them(tmp_path, monkeypatch):
    s = sess(tmp_path, monkeypatch, model="instruct", plan_model="think", summary_model="think")
    assert s.make_provider(s.settings.plan_model).options["presence_penalty"] == 1.2
    assert s.make_provider(s.settings.summary_model, main=True).options["presence_penalty"] == 1.2
    assert "presence_penalty" not in s.provider.inner.options


def test_step_request_has_the_focus_line():
    text = STEP_REQUEST.format(k=1, n=2, step="s", how="h")
    assert "Think only about this step: its file, its function, its command. Keep your reasoning short." in text
    assert text.index("Think only") < text.index("Do this step only")
