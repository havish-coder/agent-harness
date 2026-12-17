"""Upgrade to edit_file (ADR 0068): a small model has the right change and can't copy 30 lines of old text exactly; nine tries in a row were refused."""
import pytest

from harness.tools.edit import make_edit_tools
from harness.tools.fs import make_fs_tools
from harness.workspace import Workspace

CODE = '''import sys


def add(files):
    for f in files:
        print(f)


class Repo:
    def log(self):
        if self.head:
            return [self.head]
        return []

    def size(self):
        return 1


def main():
    add(sys.argv[1:])
'''


@pytest.fixture
def edit(tmp_path):
    ws = Workspace(tmp_path)
    (tmp_path / "a.py").write_text(CODE, encoding="utf-8")
    {t.name: t for t in make_fs_tools(ws)}["read_file"].fn(path="a.py")
    tool = {t.name: t for t in make_edit_tools(ws)}["edit_file"]

    def go(old, new, path="a.py"):
        error = tool.check(path=path, old_string=old, new_string=new)
        return error or tool.fn(path=path, old_string=old, new_string=new), (tmp_path / path).read_text(encoding="utf-8")
    return go


def test_a_whole_new_version_of_a_function_replaces_it(edit):
    new = "def add(files):\n    for f in files:\n        store(f)\n    return len(files)"
    said, after = edit('def add(files):\n    """Add files."""\n    for file in files:\n        print(file)', new)            # nearly, not exactly
    assert after == CODE.replace("def add(files):\n    for f in files:\n        print(f)", new)
    assert "whole of add" in said and "-        print(f)" in said


def test_a_method_keeps_its_place_and_indentation(edit):
    said, after = edit("def log(self):\n    return self.head", "def log(self):\n    return list(self.walk())")                # sent without its indentation
    assert "    def log(self):\n        return list(self.walk())\n\n    def size(self):" in after and "whole of Repo.log" in said
    compile(after, "a.py", "exec")


def test_the_same_lines_with_other_indentation_match(edit):
    said, after = edit("if self.head:\n    return [self.head]", "if self.head:\n    return [self.head, 1]")
    assert "        if self.head:\n            return [self.head, 1]\n        return []" in after and "indentation" in said


def test_an_edit_that_would_break_the_file_is_not_applied(edit, tmp_path):
    """One unfinished string broke the file, and eleven edits couldn't repair it: every later step was lost."""
    said, after = edit("print(f)", "print(f, 'one)")
    assert said.startswith("Error") and "NOT applied" in said and "line 6" in said and "still works" in said and after == CODE
    (tmp_path / "a.py").write_text(CODE + "x = (\n", encoding="utf-8")                # already broken: any edit may be the repair
    edit("x = (", "x = (1,")                                                        # refused once: the file changed, and is shown
    said, after = edit("x = (", "x = (1,")
    assert "SYNTAX ERROR in a.py" in said and "x = (1," in after


def test_it_never_guesses(edit):
    for old, new in (("def nothing():\n    pass", "def nothing():\n    return 1"),                                        # no such function
                     ("def add(files):\n    pass", "def add(files):\n    return (1"),                                       # not a whole function
                     ("def add(files):\n    pass", "def add(files):\n    pass2\n\ndef more():\n    pass"),                    # two functions
                     ("print(x)", "print(y)"), ("def add(files):\n    pass", "x = 1")):
        said, after = edit(old, new)
        assert said.startswith("Error") and "was not found" in said and after == CODE, (old, new)


def test_two_functions_of_one_name_are_not_confused(edit, tmp_path):
    (tmp_path / "a.py").write_text(CODE + "\n\ndef add(files):\n    return 2\n", encoding="utf-8")
    said, after = edit("def add(files):\n    pass\n    pass", "def add(files):\n    return 3")
    assert said.startswith("Error")


def test_the_result_says_whether_the_file_is_valid_python(edit, tmp_path):
    """It imagined a missing bracket and "fixed" it sixteen times with the same empty edit."""
    said, _ = edit("print(f)", "print(f, 1)")
    assert "a.py has no syntax errors" in said
    said, _ = edit("return 1", "return 1")
    assert "already says exactly that" in said and "a.py has no syntax errors" in said           # nothing to change, and nothing wrong either
    ws = Workspace(tmp_path)
    write = {t.name: t for t in make_edit_tools(ws)}["write_file"].fn
    assert "b.py has no syntax errors" in write(path="b.py", content="x = 1\n") and "syntax" not in write(path="b.txt", content="x = (\n").lower()
