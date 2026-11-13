"""Lesson 09: the registry rejects bad calls with errors the model can act on."""
import os
import time
from pathlib import Path
from typing import Literal

import pytest

from harness.messages import ToolCall
from harness.security.permissions import Permissions, Rule
from harness.tools import default_tools
from harness.tools.base import tool
from harness.tools.fs import make_fs_tools
from harness.tools.registry import (
    RESULTS_DIR,
    ToolRegistry,
    signature,
    sweep_results,
    truncate,
    validate_arguments,
)
from harness.tools.search import make_search_tools
from harness.workspace import Workspace


@tool(read_only=True)
def grep(pattern: str, limit: int = 10, mode: Literal["files", "lines"] = "files",
         ignore_case: bool = False, globs: list[str] | None = None) -> str:
    """Search."""
    return f"{pattern}|{limit}|{mode}|{ignore_case}|{globs}"


@tool(read_only=True)
def boom() -> str:
    """Always fails."""
    raise RuntimeError("disk on fire")


@pytest.fixture
def registry():
    return ToolRegistry([grep, boom])


def resolve(registry, name, **args):
    return registry.resolve(ToolCall("1", name, args))


def test_unknown_tool_lists_the_real_ones(registry):
    tool, error = resolve(registry, "search_files", pattern="x")
    assert tool is None
    assert error == "Error: unknown tool 'search_files'. Available tools: grep, boom"


def test_missing_and_unknown_arguments_show_the_signature(registry):
    _, error = resolve(registry, "grep", query="x")
    assert "missing required argument 'pattern'" in error
    assert "unknown argument 'query'" in error
    assert ('Expected: grep(pattern: string, limit: integer = 10, mode: "files"|"lines" = "files", '
            'ignore_case: boolean = false, globs: array = null)') in error


def test_wrong_types_and_enum(registry):
    _, error = resolve(registry, "grep", pattern="x", limit="ten", mode="words")
    assert "'limit' must be an integer, got str 'ten'" in error
    assert "'mode' must be one of ['files', 'lines'], got 'words'" in error
    _, error = resolve(registry, "grep", pattern="x", limit=True)
    assert "'limit' must be an integer, got bool" in error     # True is not a number in JSON
    _, error = resolve(registry, "grep", pattern="x", globs=["*.py", 3])
    assert "'globs[1]' must be a string" in error


def test_quoted_scalars_are_coerced_exactly(registry):
    call = ToolCall("1", "grep", {"pattern": "x", "limit": "30", "ignore_case": "TRUE"})
    tool, error = registry.resolve(call)
    assert error is None
    assert call.arguments == {"pattern": "x", "limit": 30, "ignore_case": True}
    assert registry.invoke(tool, call.arguments) == "x|30|files|True|None"
    for bad in ["", "3.5", "1e3", " 3"]:
        assert validate_arguments({"pattern": "x", "limit": bad}, grep.parameters), bad


def test_null_means_default_for_optional_arguments(registry):
    call = ToolCall("1", "grep", {"pattern": "x", "globs": None})
    tool, error = registry.resolve(call)
    assert error is None and "globs" not in call.arguments
    _, error = resolve(registry, "grep", pattern=None)
    assert "'pattern' must not be null" in error


def test_exceptions_become_text(registry):
    tool, _ = resolve(registry, "boom")
    assert registry.invoke(tool, {}) == "Error: RuntimeError: disk on fire"


def test_duplicate_names_are_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        ToolRegistry([grep, grep])


def test_truncate_keeps_head_and_tail():
    text = "".join(f"line {i}\n" for i in range(10_000))
    out = truncate(text, 1000)
    assert out.startswith("line 0\n") and out.endswith("line 9999\n")
    assert "characters cut" in out and f"{len(text):,}" in out
    assert truncate("short", 1000) == "short"


def test_signature():
    assert signature(boom) == "boom()"


# --- upgrade U1: a result over the limit is kept whole in a file ---

@tool(read_only=True)
def big() -> str:
    """Returns a lot."""
    return "line\n" * 10_000


@tool(name="read_file", read_only=True, content_kind="file")
def paging_reader() -> str:
    """Pages itself, like the real read_file."""
    return "line\n" * 10_000


@tool(name="grep", read_only=True, content_kind="file")
def long_search() -> str:
    """Shares read_file's content_kind but doesn't page: spilled."""
    return "match\n" * 10_000


@tool(read_only=True)
def leaky() -> str:
    """Prints a key."""
    return "key=sk-ant-" + "a1B2c3D4" * 4 + "\n" + "x" * 20_000


def spilling(tmp_path, *tools):
    return ToolRegistry(list(tools), results_dir=tmp_path / RESULTS_DIR)


def test_a_big_result_keeps_a_preview_and_the_path(tmp_path):
    out = spilling(tmp_path, big).invoke(big, {})
    path = out.split("read_file(path='")[1].split("'")[0]
    assert path.startswith(".harness/tool-results/") and path.endswith(".txt")
    assert "50,000 characters" in out and "read_file" in out
    assert out.startswith("line\n" * 100) and len(out) < 8_500
    assert (tmp_path / path).read_text(encoding="utf-8") == "line\n" * 10_000


def test_a_tool_that_pages_itself_is_never_spilled(tmp_path):
    out = spilling(tmp_path, paging_reader).invoke(paging_reader, {})
    assert "characters cut" in out
    assert not (tmp_path / RESULTS_DIR).exists()


def test_grep_is_spilled_though_it_reads_files(tmp_path):
    out = spilling(tmp_path, long_search).invoke(long_search, {})
    assert "is in .harness/tool-results/" in out
    assert len(list((tmp_path / RESULTS_DIR).glob("*.txt"))) == 1


def test_a_secret_is_redacted_in_the_file(tmp_path):
    spilling(tmp_path, leaky).invoke(leaky, {})
    (saved,) = (tmp_path / RESULTS_DIR).glob("*.txt")
    assert "sk-ant-" + "a1B2c3D4" * 4 not in saved.read_text(encoding="utf-8")


def test_without_a_results_dir_the_middle_is_cut_as_before():
    out = ToolRegistry([big]).invoke(big, {})
    assert "characters cut" in out and "tool-results" not in out
    assert truncate("x" * 100, 50, None) == truncate("x" * 100, 50)


def test_the_sweep_removes_old_files_and_keeps_new_ones(tmp_path):
    folder = tmp_path / RESULTS_DIR
    folder.mkdir(parents=True)
    old, new = folder / "old.txt", folder / "new.txt"
    old.write_text("a")
    new.write_text("b")
    stale = time.time() - 25 * 3600
    os.utime(old, (stale, stale))
    sweep_results(folder)
    assert not old.exists() and new.exists()
    sweep_results(tmp_path / "missing")   # no folder: nothing to do, no error


def test_read_file_and_grep_can_open_a_spilled_result(tmp_path):
    out = spilling(tmp_path, big).invoke(big, {})
    path = out.split("read_file(path='")[1].split("'")[0]
    ws = Workspace(tmp_path)
    read_file = next(t for t in make_fs_tools(ws) if t.name == "read_file")
    assert "line" in read_file.fn(path=path, offset=9_000)
    grep = next(t for t in make_search_tools(ws) if t.name == "grep")
    assert "line" in grep.fn(pattern="line", path=path, limit=3)
    assert "line" in grep.fn(pattern="line", path=RESULTS_DIR, limit=3)


def test_an_unwritable_results_folder_falls_back_to_the_cut(tmp_path):
    blocker = tmp_path / "tool-results"
    blocker.write_text("a file, so the folder can't be made", encoding="utf-8")
    out = ToolRegistry([big], results_dir=blocker).invoke(big, {})
    assert "characters cut" in out and "is in .harness" not in out


def test_a_failed_write_of_the_results_falls_back_to_the_cut(tmp_path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise PermissionError("read-only disk")
    monkeypatch.setattr(Path, "write_text", refuse)
    out = spilling(tmp_path, big).invoke(big, {})
    assert "characters cut" in out and "is in .harness" not in out


def test_the_model_cannot_write_the_saved_results_silently(tmp_path):
    ws = Workspace(tmp_path)
    write_file = next(t for t in default_tools(ws) if t.name == "write_file")
    call = ToolCall("1", "write_file", {"path": f"{RESULTS_DIR}/x.txt", "content": "x"})
    for perms in (Permissions(ws), Permissions(ws, "accept-edits"),
                  Permissions(ws, "bypass", [Rule.parse("write_file", "allow")])):
        d = perms.decide(call, write_file)
        assert d.action in ("ask", "deny") and "is protected" in d.reason, d.reason
