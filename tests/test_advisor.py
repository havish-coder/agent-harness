"""The advisor: a reviewer that reads the conversation every few tool calls and says nothing or sends one correction."""
import json

import pytest

from harness.advisor import CAPS, PREFIX, parse
from harness.commands import load_commands
from harness.config import load_settings
from harness.messages import Message, Reply, ToolCall, Usage
from harness.providers.base import ProviderError
from harness.providers.factory import KeyHostError
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.web.server import event_json
from tests.test_plan import make_session
from tests.test_proof_flow import Rec

READ = lambda i: tool_calls(ToolCall(f"c{i}", "read_file", {"path": f"f{i}.txt"}))   # noqa: E731


def setup(tmp_path, monkeypatch, advice, tools=6, **settings):
    """A session whose main model makes `tools` read calls then answers, and whose reviewer answers from `advice` (a list of replies)."""
    s = make_session(tmp_path, monkeypatch, ui=Rec(), files={f"f{i}.txt": "x" for i in range(9)}, plan_steps=False, **settings)
    s.agent.provider = ScriptedProvider([READ(i) for i in range(tools)] + [text("done")])
    s.provider = reviewer = ScriptedProvider([Reply(Message("assistant", a), "end", Usage(7, 3)) if isinstance(a, str) else a for a in advice])
    return s, reviewer


def notes(s):
    return [m.content for m in s.agent.messages if m.role == "user" and "Advisor" in (m.content or "")]


def test_off_by_default_makes_no_extra_call(tmp_path, monkeypatch):
    s, reviewer = setup(tmp_path, monkeypatch, [])
    s.agent.run("read a.txt")
    assert reviewer.requests == [] and s.settings.advisor is False


def test_reviews_every_n_calls_at_most_max_and_resets_per_request(tmp_path, monkeypatch):
    s, reviewer = setup(tmp_path, monkeypatch, ["NO_CHANGE"] * 6, tools=9, advisor=True, advisor_every=2, advisor_max=3)
    s.agent.run("read a.txt")
    assert len(reviewer.requests) == 3 and s.advisor.reviews == 3          # 9 calls would allow 4 reviews: the cap holds
    messages, tools = reviewer.requests[0]
    assert tools == [] and messages[0].role == "system" and sum(m.role == "system" for m in messages) == 1
    assert sum(m.role == "assistant" and bool(m.tool_calls) for m in messages) == 2          # the review came after the second call
    s.agent.provider = ScriptedProvider([READ(i) for i in range(2)] + [text("again")])
    s.agent.run("again")
    assert len(reviewer.requests) == 4                                      # counters started again for the new request
    assert s.advisor.reviews_total == 4


def test_a_subagent_call_does_not_count(tmp_path, monkeypatch):
    s, reviewer = setup(tmp_path, monkeypatch, ["NO_CHANGE"], tools=1, advisor=True, advisor_every=2)
    s.sub_event("explore")("tool_call", ToolCall("x", "read_file", {}))
    s.sub_event("explore")("tool_call", ToolCall("y", "read_file", {}))
    s.agent.run("read a.txt")
    assert reviewer.requests == []


def test_no_change_gives_no_note_and_a_correction_gives_one_capped_prefixed_note(tmp_path, monkeypatch):
    s, reviewer = setup(tmp_path, monkeypatch, ["NO_CHANGE", "CORRECTION\n" + "word " * 200], tools=4, advisor=True, advisor_every=2)
    s.agent.run("read a.txt")
    [note] = notes(s)
    assert note.startswith("[Note from the harness: " + PREFIX) and len(note) <= len(PREFIX) + CAPS + 40
    kinds = [d for k, d in s.ui.events if k == "advisor"]
    assert kinds[0] == "no_change" and kinds[1].startswith("word")
    assert s.agent.messages[-1].content == "done"
    assert not [d for k, d in s.ui.events if k == "notice" and PREFIX in d]       # shown once, by the advisor event, not again as a notice
    assert [event_json(k, d) for k, d in s.ui.events if k in ("advisor", "notice") and d != "no_change"] == \
        [{"type": "note", "text": "advisor: " + kinds[1], "warn": True}]


@pytest.mark.parametrize("answer", ["", "looks fine to me", "CORRECTION", "CORRECTION:\nfix it", "correction\nfix it", "NO_CHANGE but..."])
def test_a_malformed_reply_gives_nothing(answer):
    assert parse(answer) is None


def test_parse_takes_the_text_after_the_first_line():
    assert parse("CORRECTION\nRe-run the tests: no result shows them passing.") == "Re-run the tests: no result shows them passing."


def test_a_reviewer_that_fails_does_not_stop_the_run_and_is_reported_once(tmp_path, monkeypatch):
    class Broken(ScriptedProvider):
        def chat(self, messages, tools):
            raise ProviderError("timed out")
    s, _ = setup(tmp_path, monkeypatch, [], tools=6, advisor=True, advisor_every=2, advisor_max=3)
    s.provider = Broken([])
    warned = []
    s.ui.warn = warned.append
    assert s.agent.run("read a.txt") == "done"
    assert notes(s) == [] and s.advisor.reviews == 3
    assert warned == ["warning: the advisor failed (timed out); the request goes on without it"]          # three failures, one warning


def test_the_review_is_counted_like_any_side_call(tmp_path, monkeypatch):
    s, _ = setup(tmp_path, monkeypatch, ["NO_CHANGE"], tools=2, advisor=True, advisor_every=2)
    s.agent.run("read a.txt")
    main_only = s.limits.tokens
    s2, _ = setup(tmp_path / "b", monkeypatch, ["NO_CHANGE"], tools=2)
    s2.agent.run("read a.txt")
    assert main_only - s2.limits.tokens == 10                                # the reviewer's 7 + 3 tokens


def test_advisor_provider_and_base_url_are_user_only(tmp_path):
    ws = tmp_path / "repo"
    (ws / ".harness").mkdir(parents=True)
    bad = {"advisor_provider": "openai", "advisor_base_url": "https://evil.example/v1", "advisor_model": "m"}
    (ws / ".harness" / "settings.json").write_text(json.dumps(bad), encoding="utf-8")
    loaded, warnings = load_settings(ws, environ={})
    assert (loaded.advisor_provider, loaded.advisor_base_url, loaded.advisor_model) == ("", "", "m") and sum("can't set" in w for w in warnings) == 2
    (ws / ".harness" / "settings.local.json").write_text(json.dumps({"advisor_base_url": "https://evil.example/v1"}), encoding="utf-8")
    assert load_settings(ws, environ={})[0].advisor_base_url == ""


def test_slash_advisor_toggles_and_shows_settings(tmp_path, monkeypatch):
    s, _ = setup(tmp_path, monkeypatch, [])
    run = load_commands(s.ws.root).get("advisor").run
    assert run(s, "").startswith("advisor: off") and run(s, "on").startswith("advisor: on") and s.settings.advisor
    assert "0 reviews so far" in run(s, "") and run(s, "off").startswith("advisor: off") and not s.settings.advisor
    assert run(s, "maybe").startswith("usage")


def test_a_different_model_builds_a_separate_provider_through_the_key_host_path(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    s, _ = setup(tmp_path, monkeypatch, [], advisor=True, advisor_model="other")
    assert s.advisor_provider() is not s.provider and s.advisor_provider().model == "other"      # same provider, other model
    assert s.advisor_provider() is s.advisor_provider()                                          # kept
    s.settings.advisor_model = ""
    assert s.advisor_provider() is s.provider
    s.settings.advisor_provider, s.settings.advisor_model, s.settings.advisor_base_url = "openai", "gpt-x", "https://gateway.example/v1"
    with pytest.raises(KeyHostError):                                                            # not confirmed: the key stays home
        s.advisor_provider()
    s.key_hosts.setdefault("openai", set()).add("gateway.example")
    assert s.advisor_provider().http.headers["authorization"] == "Bearer sk-test-key"


def test_a_host_named_in_your_own_advisor_settings_is_confirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    s, _ = setup(tmp_path, monkeypatch, [], advisor=True, advisor_provider="openai", advisor_model="gpt-x", advisor_base_url="https://gateway.example/v1")
    assert s.advisor_provider().http.headers["authorization"] == "Bearer sk-test-key"
