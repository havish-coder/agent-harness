"""A model name the service doesn't know: completed when only one name can be meant, else said plainly (instead of "404 page not found")."""
import httpx
import pytest

from opengo import commands, config, setup
from opengo.context import windows
from opengo.context.windows import cloud_window, full_name, name_note
from opengo.providers.base import ProviderError
from opengo.providers.factory import PROVIDERS
from opengo.providers.openai_compat import OpenAICompatProvider
from tests.test_setup import saved, scripted
from tests.test_stage_i import make_session

FULL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
SHORT = "nemotron-3.5-super-vl-120b-a12b"
MODELS = [{"id": FULL}, {"id": "nvidia/nemotron-3-nano"}, {"id": "a/twin"}, {"id": "b/twin"}, {"id": "Acme/Big", "context_window": 64_000}]      # most have no size, as at NVIDIA


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(windows, "LISTS", {"nvidia": ("https://list.example/models", "context_window")})
    monkeypatch.setattr(windows.httpx, "get", lambda url, timeout: httpx.Response(200, request=httpx.Request("GET", url), json={"data": MODELS}))
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-not-real")


def session(tmp_path, **settings):
    return make_session(tmp_path, **({"provider": "nvidia"} | settings))


def test_a_name_without_its_maker_is_completed_when_one_model_fits(listed):
    assert full_name("nvidia", SHORT) == full_name("nvidia", SHORT.upper()) == FULL
    assert full_name("nvidia", "big") == "Acme/Big" and cloud_window("nvidia", "acme/big") == 64_000      # the service's own spelling


@pytest.mark.parametrize("name", ["twin", "unheard-of", "private/nvidia/secret", FULL, "", None])
def test_any_other_name_stays_as_typed(listed, name):
    assert full_name("nvidia", name) == name


def test_another_server_or_a_provider_without_a_list_is_left_alone(listed):
    assert full_name("nvidia", SHORT, "https://mine.example/v1") == full_name("ollama", SHORT) == SHORT
    assert name_note("nvidia", "x", "https://mine.example/v1") == name_note("ollama", "x") == ""


def test_an_unknown_name_gets_the_nearest_ones(listed):
    assert name_note("nvidia", FULL) == name_note("nvidia", FULL + ":nitro") == ""
    assert f"Did you mean {FULL}" in name_note("nvidia", "nvidia/nemotron-3.5-super-120b-a12b")
    assert name_note("nvidia", "qqq").endswith("/models nvidia shows the names.")


def test_without_the_list_nothing_changes(monkeypatch):
    def down(url, timeout):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(windows, "LISTS", {"nvidia": ("https://list.example/models", "context_window")})
    monkeypatch.setattr(windows.httpx, "get", down)
    assert full_name("nvidia", SHORT) == SHORT and name_note("nvidia", SHORT) == ""


@pytest.mark.parametrize("stream", [False, True])
def test_a_404_says_what_is_wrong_with_the_name(listed, stream):
    def ask(model, service="nvidia"):
        p = OpenAICompatProvider(model, service=service, transport=httpx.MockTransport(lambda r: httpx.Response(404, text="404 page not found")))
        with pytest.raises(ProviderError) as e:
            list(p.stream([], [])) if stream else p.chat([], [])
        assert e.value.status == 404 and not e.value.retryable
        return str(e.value)
    said = ask("qwen3:4b-thinking")
    assert "404 page not found" in said and "'qwen3:4b-thinking' isn't on nvidia's public list" in said
    assert "public list" not in ask(FULL) + ask("x", service="")      # the name is right, or nobody knows


def test_a_short_name_in_the_settings_works_from_the_start(listed, tmp_path):
    s = session(tmp_path, model=SHORT, plan_model="nemotron-3-nano")
    assert s.provider.model == s.settings.model == FULL
    s.set_mode("plan")
    assert s.provider.model == "nvidia/nemotron-3-nano"
    s.set_mode("default")
    assert s.provider.model == FULL


def test_model_and_provider_complete_the_name_and_warn_about_an_unknown_one(listed, tmp_path):
    s = session(tmp_path, model=FULL)
    assert "switched to nvidia/nemotron-3-nano;" in commands._model(s, "nemotron-3-nano") and s.settings.model == "nvidia/nemotron-3-nano"
    assert "'nemotron-3-nan' isn't on nvidia's public list" in commands._model(s, "nemotron-3-nan") and s.provider.model == "nemotron-3-nan"      # said, not refused
    s = session(tmp_path, provider="ollama", model="m")
    assert FULL in commands._provider(s, f"nvidia {SHORT}") and s.settings.model == s.provider.model == FULL


def test_setup_saves_the_full_name_and_clears_what_was_for_the_old_provider(listed, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path)
    for k, v in (("provider", "ollama"), ("model", "qwen3:4b"), ("plan_model", "qwen3:4b-thinking"), ("fallback_model", "m"), ("summary_model", "m"),
                 ("utility_model", "m"), ("context_window", 8192), ("min_speed", 20.0)):
        config.write_setting(tmp_path / "settings.json", k, v)
    said, nvidia = [], str(PROVIDERS.index("nvidia") + 1)
    assert setup.main(scripted(nvidia, SHORT), said.append) == 0      # no question about its window: the table knows this model
    assert saved(tmp_path) == {"provider": "nvidia", "model": FULL, "plan_model": None, "fallback_model": None, "summary_model": "", "utility_model": "",
                               "context_window": "auto", "min_speed": 20.0}
    assert config.check_layer(saved(tmp_path), "user") == []             # what it cleared with is allowed there
    assert "plan_model (qwen3:4b-thinking)" in said[-1]
    config.write_setting(tmp_path / "settings.json", "plan_model", "nvidia/nemotron-3-nano")
    assert setup.main(scripted(nvidia, "nemotron-3.5-supper-vl", "n", "nemotron-3-nano"), said.append) == 0      # a typo: asked again
    assert saved(tmp_path)["model"] == saved(tmp_path)["plan_model"] == "nvidia/nemotron-3-nano"                 # same provider: nothing cleared
