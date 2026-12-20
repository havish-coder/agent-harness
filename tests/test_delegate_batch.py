"""delegate_batch: several sub-agent jobs in one call, run one after another, with checked structured results."""
import json

import pytest

from harness.agents import MAX_BATCH_SPAWNS, MAX_JOBS, check, find_json
from harness.messages import ToolCall
from harness.providers.fake import text, tool_calls
from tests.test_agents import FILES, make_session, script

SCHEMA = {"type": "object", "required": ["file", "functions"],
          "properties": {"file": {"type": "string"}, "functions": {"type": "array", "items": {"type": "string"}}}}
GOOD = '{"file": "shop.py", "functions": ["apply_tax"]}'


def batch_call(jobs, call_id="b"):
    return tool_calls(ToolCall(call_id, "delegate_batch", {"jobs": jobs}))


def run_batch(s, jobs, *child_replies):
    """The parent calls delegate_batch once; the sub-agents answer from the same script, in order. Returns (the tool result, the model)."""
    model = script(s, batch_call(jobs), *child_replies, text("ok"))
    s.agent.run("go")
    return [m.content for m in s.agent.messages if m.role == "tool"][-1], model


def entries(result):
    return json.loads(result)


# --- the validator and the extractor -------------------------------------------------------------------------------

def test_check_required_types_nested_enum_items():
    assert check({"a": 1}, {"type": "object", "required": ["a"]}) is None
    assert "missing the key 'b'" in check({"a": 1}, {"type": "object", "required": ["a", "b"]})
    assert "should be string, not int" in check({"a": 1}, {"properties": {"a": {"type": "string"}}})
    assert "the answer.a.b should be integer" in check({"a": {"b": "x"}}, {"properties": {"a": {"properties": {"b": {"type": "integer"}}}}})
    assert "should be one of" in check("z", {"enum": ["x", "y"]}) and check("x", {"enum": ["x", "y"]}) is None
    assert "the answer[1] should be string" in check(["a", 2], {"type": "array", "items": {"type": "string"}})


def test_check_bool_is_not_a_number_and_integer_is_a_number():
    assert check(True, {"type": "integer"}) and check(True, {"type": "number"})
    assert check(3, {"type": "number"}) is None and check(1.5, {"type": "integer"}) and check(None, {"type": "null"}) is None
    assert check([], {"type": "object"}) and check({}, {"type": "array"}) and check(False, {"type": "boolean"}) is None


def test_find_json_takes_a_fenced_block_or_the_first_object_that_parses():
    assert find_json('Here:\n```json\n{"a": 1}\n```\nbye') == {"a": 1}
    assert find_json('I found {not json} and then {"a": [1, 2]} done') == {"a": [1, 2]}
    with pytest.raises(ValueError, match="no JSON"):
        find_json("nothing here")


# --- the tool --------------------------------------------------------------------------------------------------------

def test_jobs_run_in_order_and_a_plain_job_returns_its_report(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    result, model = run_batch(s, [{"agent": "explore", "task": "first"}, {"agent": "worker", "task": "second"}], text("one"), text("two"))
    assert entries(result) == [{"agent": "explore", "ok": True, "result": "one"}, {"agent": "worker", "ok": True, "result": "two"}]
    assert [r[0][1].content for r in model.requests[1:3]] == ["first", "second"]


def test_a_schema_valid_answer_in_a_json_block_and_a_bare_one_both_pass(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    jobs = [{"agent": "explore", "task": "a", "schema": SCHEMA}, {"agent": "explore", "task": "b", "schema": SCHEMA}]
    result, model = run_batch(s, jobs, text(f"Done.\n```json\n{GOOD}\n```"), text(f"The answer is {GOOD}"))
    assert [e["result"] for e in entries(result)] == [json.loads(GOOD)] * 2
    task = model.requests[1][0][1].content
    assert task.startswith("a") and "ONLY a JSON object" in task and '"required": ["file", "functions"]' in task


def test_an_invalid_answer_gets_one_retry_with_the_error_then_is_an_error_entry(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    result, model = run_batch(s, [{"agent": "explore", "task": "a", "schema": SCHEMA}], text('{"file": "x.py"}'), text("still no json"))
    e = entries(result)[0]
    assert e["ok"] is False and "no JSON object" in e["error"]
    retry = model.requests[2][0][1].content
    assert '{"file": "x.py"}' in retry and "missing the key 'functions'" in retry
    assert len(model.requests) == 4                           # the parent twice, the child twice: no third try


def test_a_retry_that_fixes_the_answer_is_ok(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    result, _ = run_batch(s, [{"agent": "explore", "task": "a", "schema": SCHEMA}], text("no idea"), text(GOOD))
    assert entries(result) == [{"agent": "explore", "ok": True, "result": json.loads(GOOD)}]


def test_a_failed_job_does_not_stop_the_others(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    jobs = [{"agent": "nobody", "task": "a"}, {"agent": "explore", "task": "b"}]
    result, _ = run_batch(s, jobs, text("fine"))
    first, second = entries(result)
    assert first["ok"] is False and "no agent called 'nobody'" in first["error"] and second == {"agent": "explore", "ok": True, "result": "fine"}


def test_bad_arguments_are_errors_for_the_model(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    for jobs, why in [([], "non-empty list"), ([{"agent": "explore"}], "non-empty text"), ([{"agent": "explore", "task": "a", "schema": {"x": "y" * 600}}], "schema")]:
        result = run_batch(s, jobs)[0]
        assert why in result and result.startswith("Error")


def test_more_than_max_jobs_is_an_error_that_says_to_split(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    result, model = run_batch(s, [{"agent": "explore", "task": "a"}] * (MAX_JOBS + 1))
    assert f"at most {MAX_JOBS} per call; split" in result and len(model.requests) == 2           # no sub-agent ran


def test_the_spawn_cap_counts_across_calls_in_one_request_and_resets_for_the_next(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    job = [{"agent": "explore", "task": f"q{i}"} for i in range(MAX_JOBS)]
    assert MAX_BATCH_SPAWNS == 2 * MAX_JOBS
    script(s, batch_call(job, "b1"), *[text("r")] * MAX_JOBS, batch_call(job[::-1], "b2"), *[text("r")] * MAX_JOBS, batch_call(job[:1], "b3"), text("ok"),
           batch_call(job[:1], "b4"), text("r"), text("ok"))
    s.agent.run("go")
    last = entries([m.content for m in s.agent.messages if m.role == "tool"][-1])
    assert [e["ok"] for e in last] == [False] and "no sub-agent runs left" in last[0]["error"]
    s.agent.run("again")
    assert entries([m.content for m in s.agent.messages if m.role == "tool"][-1]) == [{"agent": "explore", "ok": True, "result": "r"}]


def test_sub_agents_do_not_get_delegate_batch(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    _, model = run_batch(s, [{"agent": "worker", "task": "a"}], text("done"))
    assert "delegate_batch" in [t["name"] for t in model.requests[0][1]]
    assert "delegate_batch" not in [t["name"] for t in model.requests[1][1]]


def test_a_child_that_read_untrusted_content_fences_the_whole_result(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES, trusted=False)
    result, _ = run_batch(s, [{"agent": "explore", "task": "a", "schema": SCHEMA}],
                          tool_calls(ToolCall("r", "read_file", {"path": "shop.py"})), text(GOOD))
    assert result.startswith('<untrusted source="results from sub-agents') and result.endswith("</untrusted>") and '"apply_tax"' in result
    assert s.permissions.taint.active


def test_an_oversized_result_is_cut_not_left_to_break_the_list(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, files=FILES)
    result, _ = run_batch(s, [{"agent": "explore", "task": "a"}] * 6, *[text("x" * 3000)] * 6)
    assert len(result) < 8_000 and all(e["ok"] and e["result"].endswith("(cut)") for e in entries(result))
