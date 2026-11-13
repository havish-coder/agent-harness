"""Upgrade U10: headless mode. `harness -p PROMPT` runs one request with no terminal and no one to ask."""
import io
import json

import pytest

from harness import cli
from harness.config import Settings
from harness.providers.base import ProviderError
from tests.fakes import ScriptedProvider, call, calls, final


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """run(replies, *flags) -> (exit code, stdout, stderr), with a scripted model and an empty workspace."""
    def go(replies, *flags):
        monkeypatch.setattr("harness.session.make_provider", lambda *a, **k: replies if hasattr(replies, "chat") else ScriptedProvider(list(replies)))
        code = 0
        try:
            cli.main(["--workspace", str(tmp_path), "--no-stream", *flags])
        except SystemExit as e:
            code = e.code
        out = capsys.readouterr()
        return code, out.out, out.err
    go.ws = tmp_path
    return go


def test_print_shows_only_the_answer(run):
    code, out, _ = run([final("hello there")], "-p", "hi", "--no-save")
    assert (code, out.strip()) == (0, "hello there")


def test_json_has_the_result_and_the_numbers(run):
    code, out, _ = run([final("done")], "-p", "hi", "--output-format", "json")
    data = json.loads(out)
    assert code == 0
    assert data["result"] == "done" and data["stop_reason"] == "completed" and data["steps"] == 1
    assert data["usage"] == {"input_tokens": 10, "output_tokens": 5}
    assert "cost_usd" in data and data["chat_id"]          # saved like any chat


def test_no_save_has_no_chat_id(run):
    _, out, _ = run([final("x")], "-p", "hi", "--output-format", "json", "--no-save")
    assert json.loads(out)["chat_id"] is None


def test_stream_json_is_one_object_per_line_ending_in_the_result(run):
    code, out, _ = run([calls(call("list_files", path=".")), final("ok")], "-p", "look", "--output-format", "stream-json")
    lines = [json.loads(line) for line in out.splitlines()]
    assert code == 0
    assert {"tool_call", "tool_result"} <= {e["type"] for e in lines}
    assert lines[-1]["type"] == "result" and lines[-1]["result"] == "ok"


def test_a_change_without_yes_is_refused_and_the_run_fails_or_says_so(run):
    replies = [calls(call("write_file", path="x.txt", content="hi")), final("could not write")]
    code, out, _ = run(replies, "-p", "write it", "--output-format", "stream-json")
    assert not (run.ws / "x.txt").exists()
    results = [json.loads(line) for line in out.splitlines()]
    refused = [e for e in results if e["type"] == "tool_result"]
    assert refused and refused[0]["error"]


def test_yes_lets_the_change_through(run):
    code, _, _ = run([calls(call("write_file", path="x.txt", content="hi")), final("done")], "-p", "write it", "--yes")
    assert code == 0 and (run.ws / "x.txt").read_text() == "hi"


def test_a_run_that_does_not_complete_exits_1(run):
    replies = [calls(call("list_files", path=".", id="a")), calls(call("list_files", path=".", id="b"))]
    code, out, err = run(replies, "-p", "loop", "--max-steps", "2", "--output-format", "json")
    assert code == 1 and json.loads(out)["stop_reason"] == "max_steps"


def test_max_cost_stops_the_run(run):
    model = ScriptedProvider([calls(call("list_files", path=".")), final("never")], model="claude-sonnet-5-5")    # a model with a price
    code, out, _ = run(model, "-p", "x", "--max-cost", "0.0000001", "--provider", "anthropic", "--output-format", "json")
    assert code == 1 and json.loads(out)["stop_reason"] == "limit"


def test_output_format_needs_print(run):
    code, _, err = run([], "--output-format", "json")
    assert code == 2 and "--output-format" in err


def test_dash_reads_the_prompt_from_stdin(run, monkeypatch):
    model = ScriptedProvider([final("got it")])
    monkeypatch.setattr("sys.stdin", io.StringIO("from stdin"))
    code, out, _ = run(model, "-p", "-")
    assert out.strip() == "got it" and "from stdin" in model.requests[0][0][-1].content


class Raises:
    """A model whose first call fails with `error`."""
    model = "scripted"

    def __init__(self, error):
        self.error = error

    def chat(self, messages, tools):
        raise self.error


def test_ctrl_c_during_the_run_exits_130_with_no_answer(run):
    code, out, err = run(Raises(KeyboardInterrupt()), "-p", "hi", "--no-save")
    assert code == 130 and out.strip() == "" and "cancelled" in err


def test_ctrl_c_in_json_mode_still_prints_a_final_object_saying_cancelled(run):
    code, out, _ = run(Raises(KeyboardInterrupt()), "-p", "hi", "--no-save", "--output-format", "json")
    data = json.loads(out)
    assert code == 130 and data["stop_reason"] == "cancelled" and data["result"] == ""


def test_a_provider_error_exits_1_with_the_message_on_stderr(run):
    code, out, err = run(Raises(ProviderError("the model is down")), "-p", "hi", "--no-save")
    assert code == 1 and out.strip() == "" and "the model is down" in err


def test_a_provider_error_in_json_mode_prints_a_final_error_object(run):
    code, out, err = run(Raises(ProviderError("the model is down")), "-p", "hi", "--no-save", "--output-format", "json")
    data = json.loads(out)
    assert code == 1 and data["stop_reason"] == "error" and data["steps"] == 0 and "the model is down" in err


def test_a_slash_command_as_the_prompt_prints_its_output_without_calling_the_model(run):
    model = ScriptedProvider([])
    code, out, _ = run(model, "-p", "/cost", "--no-save")
    assert code == 0 and out.strip() and model.requests == []
    code, out, _ = run(model, "-p", "/cost", "--no-save", "--output-format", "json")
    data = json.loads(out)
    assert code == 0 and data["stop_reason"] == "completed" and data["steps"] == 0 and data["result"]


def test_plan_mode_ends_without_a_hang_and_changes_nothing(run):
    replies = [calls(call("exit_plan_mode", plan="1. write x.txt")), calls(call("write_file", path="x.txt", content="hi")), final("planned")]
    code, out, _ = run(replies, "-p", "do it", "--mode", "plan", "--output-format", "json")
    assert not (run.ws / "x.txt").exists()
    assert code == 0 and json.loads(out)["stop_reason"] == "completed"       # nobody to approve: the plan is not carried out, the run still ends


def test_max_cost_without_print_sets_the_limit(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli, "load_settings", lambda *a, **k: (seen.setdefault("s", Settings()), []))
    cli.main(["--workspace", str(tmp_path), "--max-cost", "1.5", "--show-config"])
    assert seen["s"].limits["cost"] == 1.5
