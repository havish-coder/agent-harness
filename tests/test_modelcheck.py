"""`harness --check-model`: three small tasks that tell a weak model from a broken harness. No network: the models here are scripted."""
import re
import tempfile
from pathlib import Path

import pytest

from harness import cli, modelcheck
from harness.config import Settings
from harness.providers.base import ProviderError
from tests.fakes import call, calls, final


class Model:
    """A model that does each task from what the conversation shows it. `skip_read`: answers the two-step task after the first read, guessing."""

    model = "scripted"

    def __init__(self, skip_read=False, pong="pong", shell=False, rec_first=False, decoy=False):
        self.skip_read, self.pong, self.shell = skip_read, pong, shell      # shell: reads the catalog with `cat`, not read_file
        self.rec_first, self.decoy = rec_first, decoy   # rec_first: reads a record, never the catalog; decoy: answers with another record's value

    def chat(self, messages, tools):
        task = next(m.content for m in messages if m.role == "user")
        tool_results = [m for m in messages if m.role == "tool"]
        if "pong" in task:
            return final(self.pong)
        if "catalog.json" in task:
            if self.rec_first:                         # lists the folder and reads the first record, skipping the catalog
                if not tool_results:
                    return calls(call("glob", pattern="rec-*.json"))
                if len(tool_results) == 1:
                    return calls(call("read_file", path=re.search(r"rec-\d+\.json", tool_results[0].content).group()))
                return final(re.search(r"VX-\d+", tool_results[1].content).group())
            if self.decoy and len(tool_results) == 2:  # has read the catalog and the right record, then lists the folder and reads another
                return calls(call("glob", pattern="rec-*.json"))
            if self.decoy and len(tool_results) == 3:
                other = next(r for r in re.findall(r"rec-\d+\.json", tool_results[2].content) if r not in tool_results[0].content)
                return calls(call("read_file", path=other))
            if self.decoy and len(tool_results) == 4:
                return final(re.search(r"VX-\d+", tool_results[3].content).group())
            if not tool_results:
                return calls(call("run_shell", command="cat catalog.json") if self.shell else call("read_file", path="catalog.json"))
            if self.skip_read:
                return final("VX-0000")
            if len(tool_results) == 1:
                return calls(call("read_file", path=re.search(r"rec-\d+\.json", tool_results[0].content).group()))
            return final(re.search(r"VX-\d+", tool_results[1].content).group())
        if not tool_results:                           # edit_file refuses a file the model has not read
            return calls(call("read_file", path="greet.py"))
        if len(tool_results) == 1:
            return calls(call("edit_file", path="greet.py", old_string='return "hello"', new_string='return "hi"'))
        return final("Done.")


class Broken:
    model = "broken"

    def chat(self, messages, tools):
        raise ProviderError("connection refused")


@pytest.fixture
def run(monkeypatch):
    """run(provider) -> (exit code, printed lines)."""
    def go(provider):
        monkeypatch.setattr("harness.session.make_provider", lambda *a, **k: provider)
        lines: list[str] = []
        return modelcheck.check_model(Settings(), lines.append), lines
    return go


def test_a_model_that_does_all_three_passes(run):
    code, lines = run(Model())
    assert code == 0
    assert [line.split()[:2] for line in lines[:3]] == [["PASS", "pong"], ["PASS", "two-step"], ["PASS", "edit"]]
    assert lines[-1].startswith("all 3 passed")


def test_the_pong_line_has_the_time_and_one_model_call(run):
    _, lines = run(Model())
    assert re.fullmatch(r"PASS  pong  \d+\.\ds  1 calls?  .+", lines[0])


def test_a_wrong_pong_fails(run):
    code, lines = run(Model(pong="ping"))
    assert code == 1 and lines[0].startswith("FAIL  pong")


def test_pong_ignores_case_and_punctuation(run):
    _, lines = run(Model(pong=" Pong!\n"))
    assert lines[0].startswith("PASS  pong")


def test_guessing_the_value_without_the_second_read_fails(run):
    code, lines = run(Model(skip_read=True))
    assert code == 1
    assert lines[1].startswith("FAIL  two-step") and "rec-" in lines[1]
    assert lines[-1].startswith("2 of 3 passed")


def test_two_decoy_records_sit_beside_the_real_one_with_distinct_names_and_values(monkeypatch):
    monkeypatch.setattr("harness.session.make_provider", lambda *a, **k: Model())
    with tempfile.TemporaryDirectory() as tmp:
        ok, _, _ = modelcheck.two_step(Settings(), Path(tmp))
        records = sorted(Path(tmp).glob("rec-*.json"))
        values = [p.read_text(encoding="utf-8") for p in records]
    assert ok and len(records) == 3 and len(set(values)) == 3


def test_reading_a_record_without_the_catalog_fails(run):
    code, lines = run(Model(rec_first=True))
    assert code == 1 and lines[1].startswith("FAIL  two-step") and "did not read catalog.json" in lines[1]


def test_an_answer_with_a_decoys_value_fails(run):
    code, lines = run(Model(decoy=True))
    assert code == 1 and lines[1].startswith("FAIL  two-step") and "wrong record" in lines[1]


def test_reading_the_catalog_with_a_shell_command_counts(run):
    code, lines = run(Model(shell=True))
    assert code == 0 and lines[1].startswith("PASS  two-step")


def test_a_failed_two_step_lists_the_calls_made(run):
    _, lines = run(Model(skip_read=True))
    assert lines[1].startswith("FAIL  two-step") and "calls: read_file(catalog.json)" in lines[1]


def test_the_calls_listed_are_capped_and_a_record_named_before_the_catalog_does_not_count():
    ui = modelcheck.CheckUI()
    for n in range(30):
        ui("tool_call", call("glob", pattern=f"*{n}.json"))
    assert len(ui.made()) <= len("calls: ") + modelcheck.CALLS_CHARS and ui.made().endswith("...")
    ui = modelcheck.CheckUI()
    ui("tool_call", call("read_file", path="rec-12.json"))
    ui("tool_call", call("read_file", path="catalog.json"))
    assert ui.named("catalog.json") == 1 and ui.named("rec-12.json", 1) is None


def test_a_provider_error_fails_every_check_and_does_not_crash(run):
    code, lines = run(Broken())
    assert code == 1
    assert [line.split()[0] for line in lines[:3]] == ["FAIL"] * 3
    assert "connection refused" in lines[0] and lines[-1].startswith("0 of 3 passed")


def test_temp_folders_are_deleted(run, monkeypatch):
    made = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(modelcheck.tempfile, "mkdtemp", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    run(Model())
    ours = [p for p in made if "harness-check-" in p]
    assert len(ours) == 3 and not any(Path(p).exists() for p in ours)


def test_the_flag_sets_the_model_and_the_exit_code(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli.modelcheck, "check_model", lambda settings, say=print: seen.update(model=settings.model) or 1)
    with pytest.raises(SystemExit) as e:
        cli.main(["--workspace", str(tmp_path), "--check-model", "qwen3:8b"])
    assert e.value.code == 1 and seen == {"model": "qwen3:8b"}


def test_the_flag_without_a_name_keeps_the_configured_model(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli.modelcheck, "check_model", lambda settings, say=print: seen.update(model=settings.model) or 0)
    with pytest.raises(SystemExit) as e:
        cli.main(["--workspace", str(tmp_path), "--model", "m1", "--check-model"])
    assert e.value.code == 0 and seen == {"model": "m1"}
