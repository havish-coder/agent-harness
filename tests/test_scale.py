"""Scale S1: size limits tuned for 8K grow with the window; at 8K nothing changes."""
import pytest

from harness.context.windows import scale
from harness.tools import base
from harness.tools.base import tool
from harness.tools.fs import make_fs_tools
from harness.tools.registry import ToolRegistry
from harness.workspace import Workspace


@pytest.fixture(autouse=True)
def reset_scale():
    yield
    base.set_scale(1.0)


def test_scale_is_one_at_8k_and_four_at_32k_and_clamped():
    assert (scale(2048), scale(8192), scale(16384), scale(32768), scale(200_000)) == (1, 1, 2, 4, 4)


def read_lines_returned(tmp_path, window):
    (tmp_path / "big.log").write_text("".join(f"line {i}\n" for i in range(1, 2001)), encoding="utf-8")
    base.set_scale(scale(window))
    read_file = {t.name: t for t in make_fs_tools(Workspace(tmp_path))}["read_file"]
    return read_file.fn(path="big.log").splitlines()[0]


def test_read_file_reads_more_lines_by_default_in_a_bigger_window(tmp_path):
    assert read_lines_returned(tmp_path, 8192).startswith("big.log: lines 1-300 of 2000")
    assert read_lines_returned(tmp_path, 32768).startswith("big.log: lines 1-1200 of 2000")


def cut_length(window):
    @tool(read_only=True)
    def long() -> str:
        """Return a long text."""
        return "x" * 50_000
    base.set_scale(scale(window))
    return len(ToolRegistry([long]).invoke(long, {}))


def test_the_registry_cap_grows_with_the_window():
    small, big = cut_length(8192), cut_length(32768)
    assert 8_000 <= small < 9_000 and big > 3 * small
