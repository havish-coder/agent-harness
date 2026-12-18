"""Stage G-a: a plan model for plan mode, no last check when every proof still holds, and progress while the model works."""
import pytest

from harness import cli
from harness.config import TYPES, Settings
from harness.providers.fake import ScriptedProvider, text
from harness.tools import base
from harness.web.server import event_json
from tests.test_plan import make_session
from tests.test_proof_flow import ANSWER, SPLIT, WATCH, Rec, drive, program, requests, step


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    monkeypatch.setattr(base, "SCALE", base.SCALE)


# --- plan_model ---------------------------------------------------------------------------------------------------------------

def planning(tmp_path, monkeypatch, **settings):
    return make_session(tmp_path, monkeypatch, ui=Rec(), model="build:1", plan_model="think:1", **settings)


def test_plan_model_defaults_to_none_and_is_a_known_setting():
    assert Settings().plan_model is None and "plan_model" in TYPES


def test_plan_mode_uses_the_plan_model_and_leaving_it_goes_back_without_touching_the_settings(tmp_path, monkeypatch):
    s = planning(tmp_path, monkeypatch)
    s.set_mode("plan")
    assert s.provider.model == "think:1" and s.settings.model == "build:1" and "model" not in s.settings.sources
    s.set_mode("accept-edits")
    assert s.provider.model == "build:1" and s.settings.model == "build:1"
    assert s.ui.infos == ["planning with think:1", "building with build:1"]


def test_a_session_that_starts_in_plan_mode_plans_with_the_plan_model_and_builds_with_its_own(tmp_path, monkeypatch):
    s = planning(tmp_path, monkeypatch, permission_mode="plan")
    assert s.provider.model == "think:1" and s.model_before_plan == "build:1"
    s.set_mode("default")
    assert s.provider.model == "build:1" and s.settings.model == "build:1"


def test_no_plan_model_or_the_same_model_changes_nothing(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec(), model="build:1")
    s.set_mode("plan")
    assert s.provider.model == "build:1" and s.ui.infos == []
    s = make_session(tmp_path, monkeypatch, ui=Rec(), model="m:1", plan_model="m:1")
    s.set_mode("plan")
    s.set_mode("default")
    assert s.provider.model == "m:1" and s.ui.infos == []


def test_a_model_the_user_picks_in_plan_mode_stays_after_leaving_it(tmp_path, monkeypatch):
    s = planning(tmp_path, monkeypatch)
    s.set_mode("plan")
    s.switch_model("mine:1")
    s.set_mode("default")
    assert s.provider.model == "mine:1" and s.settings.model == "mine:1"


def test_a_plan_model_that_cannot_be_built_warns_and_stays(tmp_path, monkeypatch):
    s = planning(tmp_path, monkeypatch)
    real = s.make_provider
    s.make_provider = lambda model, main=False: (_ for _ in ()).throw(ValueError("no such model")) if model == "think:1" else real(model, main)
    s.set_mode("plan")
    assert s.provider.model == "build:1" and s.model_before_plan is None and any("think:1" in w for w in s.ui.warnings)
    s.set_mode("default")
    assert s.provider.model == "build:1"


def split_on_models(tmp_path, monkeypatch, answers):
    """A plan-model session whose every model call is logged with the model that served it; the split and the question run from after_plan."""
    s = planning(tmp_path, monkeypatch)
    served = []

    def fake(model, main=False):
        p = ScriptedProvider([text(SPLIT)] * 4, model)
        chat = p.chat
        p.chat = lambda m, t: (served.append(model), chat(m, t))[1]
        return p
    s.make_provider = fake
    s.set_mode("plan")
    s.provider.chat([], [])                            # the plan request, on the plan model
    s.ui.answers, s.agent.stop_reason, s.ui.texts = list(answers), "completed", ["shorter"]
    return s, served


def test_the_split_runs_on_the_build_model_and_a_yes_keeps_it(tmp_path, monkeypatch):
    s, served = split_on_models(tmp_path, monkeypatch, ["y"])
    s.after_plan(ANSWER)
    assert served == ["think:1", "build:1"] and s.provider.model == "build:1" and s.permissions.mode == "default"
    assert s.ui.infos[0] == "planning with think:1" and s.ui.infos.count("building with build:1") == 1 and not any("switch" in i for i in s.ui.infos)


def test_revising_or_keeping_planning_sends_the_next_call_to_the_plan_model_again(tmp_path, monkeypatch):
    for answer in ("r", "k"):
        s, served = split_on_models(tmp_path, monkeypatch, [answer])
        s.after_plan(ANSWER)
        assert served == ["think:1", "build:1"] and s.provider.model == "think:1" and s.permissions.mode == "plan"
        s.provider.chat([], [])
        assert served[-1] == "think:1"


# --- the last check -----------------------------------------------------------------------------------------------------------

def test_every_step_proved_and_still_proved_skips_the_models_last_check_and_ends_the_plan(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(program(2), 2), *step(program(3), 3)])
    cli.run_turn(s, WATCH, "build a mini git")
    assert len(requests(s)) == 4 and s.plan_size == 0 and s.permissions.mode == "default"          # 1 + 3 steps, no last check
    assert all(t.status == "completed" for t in s.todos.items) and s.proving.table == []
    table = next(i for i in s.ui.infos if "no last check" in i)
    assert table.count(": proved") == 3


def test_a_proof_that_fails_now_gets_the_last_check_with_its_step_named(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(program(2), 2), *step(program(3), 3), text("Checked.")])
    monkeypatch.setattr(s, "rerun_proofs", lambda: {2})
    cli.run_turn(s, WATCH, "build a mini git")
    last = requests(s)[-1]
    assert len(requests(s)) == 5 and last.startswith("All 3 steps are done") and "steps 2 don't work yet" in last
    assert any("run again after the last check" in i and "(it fails now)" in i for i in s.ui.infos)


def test_all_proved_but_part_of_the_request_in_no_step_skips_the_last_check_and_says_what_is_missing(tmp_path, monkeypatch):
    """Owner (G-c): every model skips its last check when every proof passes; what no step built is shown instead of dropped."""
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(program(2), 2), *step(program(3), 3)])
    monkeypatch.setattr(s, "rerun_proofs", lambda: set())
    real = s.next_step

    def keep_missing():                       # what the coverage check found when the plan was split
        s.plan_missing = ["push"]
        return real()
    monkeypatch.setattr(s, "next_step", keep_missing)
    cli.run_turn(s, WATCH, "build a mini git")
    assert len(requests(s)) == 4 and s.plan_size == 0
    assert "not built by any step: push. Ask for it next." in s.ui.infos


# --- progress -----------------------------------------------------------------------------------------------------------------

def test_progress_is_sent_at_most_once_a_second_and_counts_thinking_and_text(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec())
    now = [100.0]
    monkeypatch.setattr("harness.session.time.monotonic", lambda: now[0])
    s.on_event("model_call", None)
    for i in range(5):
        s.on_event("thinking_delta" if i % 2 else "text_delta", "x")
    assert [d for k, d in s.ui.events if k == "progress"] == ["writing · 1 tokens"]               # one in the first second
    now[0] += 1.0
    s.step_label = "step 3 of 10"
    s.on_event("text_delta", "x")
    assert [d for k, d in s.ui.events if k == "progress"][-1] == "step 3 of 10 · writing · 6 tokens"
    s.on_event("model_call", None)
    now[0] += 1.0
    s.on_event("text_delta", "x")
    assert [d for k, d in s.ui.events if k == "progress"][-1] == "step 3 of 10 · writing · 1 tokens"
    now[0] += 1.0
    s.on_event("thinking_delta", "x")
    assert [d for k, d in s.ui.events if k == "progress"][-1] == "step 3 of 10 · thinking · 2 tokens"


def test_the_step_label_follows_the_plan(tmp_path, monkeypatch):
    s = drive(tmp_path, monkeypatch, [*step(program(1), 1), *step(program(2), 2), *step(program(3), 3)])
    labels = []
    orig = s.agent.run
    s.agent.run = lambda m: (labels.append(s.step_label), orig(m))[1]
    cli.run_turn(s, WATCH, "build a mini git")
    assert labels[-3:] == ["step 1 of 3", "step 2 of 3", "step 3 of 3"] and s.step_label == ""


def test_the_web_page_gets_the_progress_text():
    assert event_json("progress", "step 3 of 10 · 412 tokens") == {"type": "progress", "text": "step 3 of 10 · 412 tokens"}
