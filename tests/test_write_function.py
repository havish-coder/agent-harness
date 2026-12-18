"""write_function: the model sends the whole new function; the harness puts it in place. The one thing that must never happen is code disappearing."""
import ast
import re
from pathlib import Path

import pytest

import harness.tools.merge as merge_module
from harness.filehistory import FileHistory
from harness.hooks import Hooks
from harness.messages import ToolCall
from harness.security.permissions import Permissions, Rule
from harness.tools import default_tools
from harness.tools.edit import make_edit_tools
from harness.tools.fs import make_fs_tools
from harness.tools.merge import MergeError, Sent, check, merge
from harness.workspace import Workspace

BASE = '''"""Mini git."""
import sys


def add(files):
    for f in files:
        print(f)


class Repo:
    """A repo."""
    head = None

    def log(self):
        return []

    def size(self):
        return 1


def main():
    if sys.argv[1] == "add":
        add(sys.argv[2:])
    elif sys.argv[1] == "commit":
        pass
    elif sys.argv[1] == "log":
        print(Repo().log())


if __name__ == "__main__":
    main()
'''


def refused(code, text=BASE, *words):
    with pytest.raises(MergeError) as e:
        merge(text, code)
    for w in words:
        assert w in str(e.value), (w, str(e.value))
    return str(e.value)


# --- functions and methods ----------------------------------------------------------------------------------------------

def test_a_function_replaces_the_one_of_that_name_where_it_stands():
    new, notes = merge(BASE, "def add(files):\n    for f in files:\n        print(f, flush=True)\n")
    assert new == BASE.replace("print(f)", "print(f, flush=True)") and notes[0] == "replaced add"


def test_a_new_function_goes_before_the_main_block_with_two_blank_lines():
    new, notes = merge(BASE, "def tag(name):\n    return name\n")
    assert "print(Repo().log())\n\n\ndef tag(name):\n    return name\n\n\nif __name__" in new and notes[0] == "added tag"
    new, _ = merge("x = 1\n", "def f():\n    return 1\n")
    assert new == "x = 1\n\n\ndef f():\n    return 1\n"


def test_new_functions_keep_the_order_they_were_sent_in():
    new, _ = merge(BASE, "def a():\n    pass\n\n\ndef b():\n    pass\n")
    assert new.index("def a():") < new.index("def b():") < new.index("if __name__")


def test_a_method_is_replaced_in_its_class_even_sent_with_its_indentation():
    want = BASE.replace("    def log(self):\n        return []", "    def log(self):\n        return [self.head]")
    for code in ("def log(self):\n    return [self.head]\n", "    def log(self):\n        return [self.head]\n"):
        new, notes = merge(BASE, code)
        assert new == want and notes[0] == "replaced Repo.log"


def test_a_new_method_goes_at_the_end_of_the_only_class():
    new, notes = merge(BASE, "def tag(self):\n    return 1\n")
    assert "    def size(self):\n        return 1\n\n    def tag(self):\n        return 1\n\n\ndef main" in new and notes[0] == "added Repo.tag"


def test_a_method_with_several_possible_homes_is_not_guessed():
    two = BASE + "\n\nclass Other:\n    def log(self):\n        return 1\n"
    message = refused("def log(self):\n    return 2\n", two, "Repo", "Other", "send it inside its class")
    assert "class Repo:" in message
    three = BASE.replace("def main", "class Other:\n    def x(self):\n        pass\n\n\ndef main")
    refused("def tag(self):\n    return 1\n", three, "Repo", "Other")
    new, _ = merge("def f():\n    pass\n", "def g(self):\n    return 1\n")           # no class at all: a plain function
    assert new.endswith("def g(self):\n    return 1\n")


def test_decorators_are_not_doubled():
    text = "class A:\n    @property\n    def n(self):\n        return 1\n\n    @staticmethod\n    def s():\n        return 2\n"
    new, notes = merge(text, "@staticmethod\ndef s():\n    return 3\n")
    assert new == text.replace("return 2", "return 3") and new.count("@staticmethod") == 1 and notes[0] == "replaced A.s"


def test_a_multi_line_string_sent_without_indentation_keeps_its_content():
    text = "class A:\n    def doc(self):\n        return 1\n"
    new, _ = merge(text, 'def doc(self):\n    return """one\ntwo\n  three"""\n')
    assert new == 'class A:\n    def doc(self):\n        return """one\ntwo\n  three"""\n'


def test_async_functions_work_like_the_others():
    text = "class A:\n    async def go(self):\n        return 1\n"
    assert merge(text, "async def go(self):\n    return 2\n")[0] == text.replace("1", "2")
    assert merge(text, "async def run():\n    return 2\n")[0].endswith("\n\n\nasync def run():\n    return 2\n")


def test_tabs_in_the_file_and_spaces_in_the_code_still_make_valid_python():
    text = "class A:\n\tdef f(self):\n\t\treturn 1\n"
    new, _ = merge(text, "def f(self):\n    return 2\n")
    compile(new, "a.py", "exec")
    assert new.startswith("class A:\n\tdef f(self):\n")
    new, _ = merge(text, "def g(self):\n\treturn 3\n")
    assert new == text + "\n\tdef g(self):\n\t\treturn 3\n"


def test_line_separators_python_does_not_count_do_not_move_anything():
    text = 'S = "a\u2028b"\n\x0c\n\n\ndef f():\n    return "\u2028"\n\n\ndef g():\n    return 1\n'
    assert merge(text, "def g():\n    return 2\n")[0] == text.replace("return 1", "return 2")


def test_a_code_fence_is_stripped():
    assert merge(BASE, "```python\ndef add(files):\n    return 1\n```")[0] == BASE.replace("    for f in files:\n        print(f)", "    return 1")


# --- classes --------------------------------------------------------------------------------------------------------------

def test_a_partial_class_keeps_the_methods_it_leaves_out():
    new, notes = merge(BASE, "class Repo:\n    def tag(self):\n        return 1\n")
    assert new.count("class Repo") == 1 and "def log(self)" in new and "def size(self)" in new and "def tag(self)" in new and notes == ["added Repo.tag"]
    assert "    head = None" in new and '"""A repo."""' in new


def test_a_class_is_merged_member_by_member_with_assignments_after_the_leading_ones():
    new, notes = merge(BASE, "class Repo:\n    head = 1\n    ref = 2\n\n    def size(self):\n        return 2\n")
    assert '    """A repo."""\n    head = 1\n    ref = 2\n\n    def log(self)' in new and "        return 2" in new and "def log" in new
    assert notes == ["replaced Repo.head", "added Repo.ref", "replaced Repo.size"]


def test_a_class_that_is_not_in_the_file_is_added_whole():
    new, notes = merge(BASE, "class Tag:\n    def name(self):\n        return 1\n")
    assert "\n\n\nclass Tag:\n    def name(self):\n        return 1\n\n\nif __name__" in new and notes == ["added class Tag"]


def test_the_files_class_line_stays_and_a_note_says_so():
    new, notes = merge(BASE, 'class Repo(Base):\n    """Other."""\n    def tag(self):\n        return 1\n')
    assert "class Repo:\n" in new and "(Base)" not in new and '"""A repo."""' in new
    assert any("class line" in n for n in notes) and any("docstring" in n for n in notes)


def test_pass_and_ellipsis_in_a_sent_class_are_ignored_but_a_nested_class_is_refused():
    new, _ = merge(BASE, "class Repo:\n    pass\n    ...\n    def tag(self):\n        return 1\n")
    assert "def tag" in new
    refused("class Repo:\n    class Inner:\n        pass\n", BASE, "nested")
    refused("class Repo:\n    print('x')\n", BASE, "Repo")


# --- imports and constants ------------------------------------------------------------------------------------------------

def test_imports_are_added_after_the_last_import_and_only_when_missing():
    text = "import os\n\n\ndef f():\n    pass\n"
    new, notes = merge(text, "import json\nimport os\n")
    assert new == "import os\nimport json\n\n\ndef f():\n    pass\n" and notes == ["added import json"]
    new, notes = merge("from os import path\n\n\nx = 1\n", "from os import path, sep\n")
    assert new == "from os import path\nfrom os import sep\n\n\nx = 1\n"
    refused("import os\n", text, "already says exactly that")


def test_future_imports_go_first_and_after_the_docstring():
    text = '"""Doc."""\nimport os\n\n\nx = 1\n'
    assert merge(text, "from __future__ import annotations\n")[0].startswith('"""Doc."""\n\nfrom __future__ import annotations\nimport os\n')
    assert merge('"""Doc."""\n\n\ndef f():\n    pass\n', "import json\n")[0].startswith('"""Doc."""\n\nimport json\n\n\ndef f')


def test_an_import_that_would_clash_with_another_is_refused():
    text = "from datetime import datetime\n\n\ndef f():\n    return datetime.now()\n"
    message = refused("import datetime\n", text, "from datetime import datetime", "datetime")
    assert "silently" in message


def test_a_constant_replaces_the_one_of_that_name_or_is_added_in_the_right_place():
    text = "import os\nX = 1\n\n\ndef f():\n    pass\n\n\nif __name__ == '__main__':\n    f()\n"
    assert merge(text, "X = 2\n")[0] == text.replace("X = 1", "X = 2")
    assert merge(text, "X: int = 3\n")[0] == text.replace("X = 1", "X: int = 3")
    assert merge(text, "Y = 5\n")[0] == text.replace("X = 1\n", "X = 1\nY = 5\n")                  # sent before any definition: with the other constants
    new, _ = merge(text, "def g():\n    return 1\n\n\nZ = 3\n")                                   # after a definition: before the main block
    assert "def g():\n    return 1\n\n\nZ = 3\n\n\nif __name__" in new


def test_the_main_block_is_replaced_or_added_last():
    new, _ = merge(BASE, 'if __name__ == "__main__":\n    main()\n    print(1)\n')
    assert new.endswith('if __name__ == "__main__":\n    main()\n    print(1)\n') and new.count("__main__") == 1
    new, notes = merge("def f():\n    pass\n", 'if __name__ == "__main__":\n    f()\n')
    assert new == 'def f():\n    pass\n\n\nif __name__ == "__main__":\n    f()\n' and notes[0].startswith("added")


def test_other_statements_are_refused_unless_the_file_has_the_same_one():
    refused("print('x')\n", BASE, "functions, classes, imports and constants")
    refused("a, b = 1, 2\n", BASE, "functions, classes")
    text = "print('x')\n\n\ndef f():\n    pass\n"
    assert merge(text, "print('x')\n\n\ndef f():\n    return 1\n")[0] == text.replace("pass", "return 1")
    assert merge(text, '"""Doc."""\npass\ndef f():\n    return 1\n')[0] == text.replace("pass", "return 1")


# --- refusals -------------------------------------------------------------------------------------------------------------

def test_the_same_name_twice_is_refused_in_the_code_and_in_the_file():
    refused("def add(f):\n    pass\n\n\ndef add(f):\n    pass\n", BASE, "add")
    prop = "class P:\n    @property\n    def x(self):\n        return 1\n\n    @x.setter\n    def x(self, v):\n        pass\n\n    def y(self):\n        return 1\n"
    refused("def x(self):\n    return 2\n", prop, "edit_file", "write_file")
    refused("class P:\n    @property\n    def z(self):\n        return 1\n\n    @z.setter\n    def z(self, v):\n        pass\n", prop, "edit_file")
    assert "def y(self):\n        return 2" in merge(prop, "def y(self):\n    return 2\n")[0]          # a pair elsewhere in the file is no reason to refuse
    refused("def f():\n    pass\n", "def f():\n    pass\n\n\ndef f():\n    pass\n", "twice")


def test_a_name_that_exists_only_inside_an_if_block_is_refused():
    refused("def f():\n    return 2\n", "if True:\n    def f():\n        return 1\n", "inside an if/try/with block")


def test_a_function_is_not_put_over_a_class_of_the_same_name():
    refused("def Repo():\n    pass\n", BASE, "class")


def test_a_syntax_error_in_the_code_or_the_file_changes_nothing():
    message = refused("def add(:\n    pass\n", BASE, "syntax error", "line 1")
    assert "nothing was changed" in message.lower()
    message = refused("def f():\n    pass\n", "def broken(:\n", "write_file", "syntax error")
    assert "line 1" in message


@pytest.mark.skipif(merge_module.sys.version_info >= (3, 12), reason="3.12 allows the same quote inside an f-string")
def test_an_f_string_reusing_its_quote_is_explained():
    """Seen live: qwen3 sent f"{c["file"]}" 7 times; the bare "f-string: unmatched '['" never told it why."""
    message = refused('def show(c):\n    print(f"- {c["file"]}")\n', BASE, "line 2", "c['file']", 'print(f"- {c["file"]}")')
    assert "nothing was changed" in message


def test_a_function_that_says_nothing_new_is_refused():
    refused("def add(files):\n    for f in files:\n        print(f)\n", BASE, "add already says exactly that")


@pytest.mark.parametrize("comment", ["# ... existing code ...", "# rest of the function", "# unchanged", "# same as before", "# ...", "# the rest of the code stays"])
def test_a_placeholder_comment_would_delete_what_it_stands_for(comment):
    message = refused(f"def add(files):\n    {comment}\n    return 1\n", BASE, "send the whole function")
    assert "deleted" in message
    refused(f"def brand_new():\n    {comment}\n    return 1\n", BASE, "send the whole function")
    refused(f"class Repo:\n    def tag(self):\n        {comment}\n        return 1\n", BASE, "send the whole")


def test_an_ordinary_comment_and_a_comment_the_file_already_has_pass():
    assert "# check the existing file" in merge(BASE, "def add(files):\n    # check the existing file\n    return 1\n")[0]
    text = "def f():\n    # ... existing code ...\n    return 1\n"
    assert merge(text, "def f():\n    # ... existing code ...\n    return 2\n")[0] == text.replace("1", "2")


def test_an_empty_body_over_a_real_one_is_refused_but_a_new_stub_is_fine():
    for body in ("pass", "...", '"""Doc."""'):
        refused(f"def add(files):\n    {body}\n", BASE, "send the whole function")
    refused("class Repo:\n    ...\n", BASE, "send the whole")
    assert "def todo():\n    pass" in merge(BASE, "def todo():\n    pass\n")[0]


def test_comments_above_a_definition_come_with_it_only_when_it_is_new():
    new, _ = merge(BASE, "# Tags the repo.\ndef tag(name):\n    return name\n")
    assert "# Tags the repo.\ndef tag(name):" in new
    new, _ = merge(BASE, "# Adds files.\ndef add(files):\n    return 1\n")
    assert "# Adds files." not in new
    text = "# keep me\ndef f():\n    return 1\n"
    assert merge(text, "def f():\n    return 2\n")[0] == "# keep me\ndef f():\n    return 2\n"


def test_a_replaced_function_that_stops_handling_a_command_warns():
    new, notes = merge(BASE, 'def main():\n    if sys.argv[1] == "add":\n        add(sys.argv[2:])\n')
    assert "the old main also handled 'commit', 'log'; the new one doesn't" in notes and "def main" in new
    _, notes = merge(BASE, 'def main():\n    if sys.argv[1] in ("add", "commit", "log"):\n        add(sys.argv[2:])\n')
    assert not any("also handled" in n for n in notes)


def test_a_bug_in_the_placing_is_caught_by_the_check_and_nothing_is_returned(monkeypatch):
    monkeypatch.setattr(merge_module.Merger, "put", lambda self, at, block, before, after: self.lines.__setitem__(slice(None), block))     # drops the whole file
    message = refused("def tag(name):\n    return name\n", BASE, "could not be made safely", "nothing was changed")
    assert "tag" not in message


def test_the_proof_tells_a_method_from_a_function_of_the_same_name():
    """The check reads qualified names: a placing bug that replaced Repo.log instead of the module's log, or put a method at the top level, is caught."""
    text = "def log(self):\n    return 1\n\n\nclass Repo:\n    def log(self):\n        return 2\n"
    old = ast.parse(text)
    sent = Sent("def log(self):\n    return 3\n")
    assert merge(text, "def log(self):\n    return 3\n")[0] == text.replace("return 1", "return 3")
    check(old, text.replace("return 1", "return 3"), sent)
    for wrong in (text.replace("    def log(self):\n        return 2", "    def log(self):\n        return 3"),           # the method got it
                  text + "\n\ndef log(self):\n    return 3\n",                                                      # added instead of replaced
                  text.replace("return 1", "return 4")):                                                         # something else changed
        with pytest.raises(MergeError, match="could not be made safely"):
            check(old, wrong, sent)
    with pytest.raises(MergeError):
        check(old, text + "\n\ndef tag(self):\n    return 1\n", Sent("def tag(self):\n    return 1\n"))          # a method sent for Repo, found at the top level
    with pytest.raises(MergeError):
        check(old, text.replace("def log(self):\n    return 1\n\n\n", ""), Sent("def other():\n    pass\n"))             # a definition gone


def test_code_that_starts_indented_and_then_dedents_is_refused_not_cut_short():
    refused("    def log(self):\n        return 1\ndef tag(self):\n    return 2\n", BASE, "one indentation level")


MEDIAN = "def median(data):\n    return 1\n\n\nclass ND:\n    def other(self):\n        return 2\n"


def test_a_method_never_overwrites_an_unrelated_function_of_the_same_name():
    refused("def median(self):\n    return 3\n", MEDIAN, "send it inside its class", "class ND:")
    withit = MEDIAN + "\n    def median(self):\n        return 9\n"
    new, notes = merge(withit, "def median(self):\n    return 3\n")
    assert new == withit.replace("return 9", "return 3") and notes[0] == "replaced ND.median"          # the class has it: there
    mod = "def f(self):\n    return 1\n\n\nclass A:\n    pass\n"
    assert merge(mod, "def f(self):\n    return 2\n")[0] == mod.replace("return 1", "return 2")     # the namesake is itself a method
    assert merge("def median(data):\n    return 1\n", "def median(self):\n    return 3\n")[0] == "def median(self):\n    return 3\n"       # no class: a plain function
    assert "    def tag(self):" in merge(MEDIAN, "def tag(self):\n    return 1\n")[0]                    # no namesake, one class: added there


def test_code_sent_indented_came_out_of_a_class_so_its_functions_are_methods():
    text = "class ND:\n    def __truediv__(self, x):\n        return 1\n\n\ndef main():\n    pass\n"
    new, notes = merge(text, "    def __truediv__(x1, x2):\n        return 2\n")
    assert new == text.replace("self, x", "x1, x2").replace("return 1", "return 2") and notes[0] == "replaced ND.__truediv__"
    new, notes = merge(text, "    def other(a, b):\n        return 3\n")
    assert notes[0] == "added ND.other" and "\n\n    def other(a, b):\n        return 3\n" in new
    assert merge(text, "def other(a, b):\n    return 3\n")[1][0] == "added other"                  # dedented, no self: a plain function


def test_a_replacement_that_differs_only_on_blank_lines_says_nothing_new():
    text = "def f():\n    a = 1\n    \n    return a\n"
    refused("def f():\n    a = 1\n\n    return a\n", text, "f already says exactly that")
    s = 'def g():\n    return """a\n   \nb"""\n'                                                       # inside a string the spaces are content
    assert merge(s, 'def g():\n    return """a\n\nb"""\n')[0] == 'def g():\n    return """a\n\nb"""\n'


@pytest.mark.parametrize("comment", ["# e.g. a, b, ...", "# leave x unchanged", "# see the existing file", "# keep this as before"])
def test_ordinary_comments_with_dots_or_unchanged_are_not_placeholders(comment):
    assert comment in merge(BASE, f"def add(files):\n    {comment}\n    return 1\n")[0]


@pytest.mark.parametrize("comment", ["# (unchanged)", "# [same as above]", "# implementation here", "# logic unchanged", "# ...rest"])
def test_more_placeholder_shapes_are_refused(comment):
    refused(f"def add(files):\n    {comment}\n    return 1\n", BASE, "send the whole function")


# --- the tool -------------------------------------------------------------------------------------------------------------

class Env:
    def __init__(self, tmp_path):
        self.root = tmp_path / "proj"
        self.root.mkdir()
        self.ws = Workspace(self.root)
        self.hist = FileHistory(tmp_path / "hist", self.ws)
        tools = {t.name: t for t in make_fs_tools(self.ws) + make_edit_tools(self.ws, self.hist)}
        self.read_file, self.wf, self.edit, self.write = tools["read_file"], tools["write_function"], tools["edit_file"], tools["write_file"]

    def put(self, name, content, read=True):
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        (self.root / name).write_bytes(data)
        if read:
            self.read_file.fn(path=name)

    def get(self, name="a.py") -> bytes:
        return (self.root / name).read_bytes()

    def go(self, code, path="a.py"):
        return self.wf.check(path=path, code=code) or self.wf.fn(path=path, code=code)


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    e.put("a.py", BASE)
    return e


def test_the_result_says_what_was_done_and_shows_the_diff(env):
    out = env.go("def log(self):\n    return [1]\n\ndef tag(self):\n    return 2\n\nimport json\n")
    assert out.startswith("Edited a.py: replaced Repo.log, added Repo.tag, added import json.") and "a.py has no syntax errors" in out
    assert "+        return 2" in out and "-        return []" in out
    assert env.get().decode().startswith('"""Mini git."""\nimport sys\nimport json\n')
    assert not env.wf.is_read_only({}) and not env.wf.is_concurrency_safe({}) and env.wf.subject == "path"
    assert "old_string" not in env.wf.description and len(env.wf.description) < 160


def test_a_function_the_file_has_exactly_is_reported_and_the_warning_is_in_the_result(env):
    out = env.go('def main():\n    if sys.argv[1] == "add":\n        add(sys.argv[2:])\n')
    assert "the old main also handled 'commit', 'log'; the new one doesn't" in out


def test_an_unread_file_is_refused_with_its_content_and_in_this_tools_words(tmp_path):
    e = Env(tmp_path)
    e.put("a.py", BASE, read=False)
    error = e.wf.check(path="a.py", code="def add(files):\n    return 1\n")
    assert error.startswith("Error: the edit was NOT made: you hadn't read 'a.py' yet.") and "write_function" in error and "old_string" not in error
    assert "def add(files):" in error and e.get() == BASE.encode()
    assert e.wf.check(path="a.py", code="def add(files):\n    return 1\n") is None             # showing it counted as reading it


def test_a_file_changed_since_it_was_read_is_refused(env):
    (env.root / "a.py").write_text(BASE + "\n\nx = 12345\n", encoding="utf-8")
    error = env.wf.check(path="a.py", code="def add(files):\n    return 1\n")
    assert "changed since you read it" in error and "old_string" not in error and "write_function" in error


def test_only_python_files_that_exist_are_edited(env):
    env.put("b.txt", "x\n")
    assert "use edit_file" in env.wf.check(path="b.txt", code="def f():\n    pass\n")
    assert "use write_file" in env.wf.check(path="nope.py", code="def f():\n    pass\n")
    assert not (env.root / "nope.py").exists()


def test_crlf_and_bom_are_kept(env):
    env.put("w.py", BASE.replace("\n", "\r\n"))
    env.go("def add(files):\n    return 1\n", "w.py")
    data = env.get("w.py")
    assert data == BASE.replace("    for f in files:\n        print(f)", "    return 1").replace("\n", "\r\n").encode()
    env.put("b.py", b"\xef\xbb\xbf" + BASE.encode())
    env.go("def add(files):\n    return 1\n", "b.py")
    assert env.get("b.py") == b"\xef\xbb\xbf" + BASE.replace("    for f in files:\n        print(f)", "    return 1").encode()


def test_utf16_and_mixed_line_endings_are_refused(env):
    env.put("u.py", "x = 1\n".encode("utf-16"))
    assert "UTF-16" in env.wf.check(path="u.py", code="def f():\n    pass\n")
    env.put("m.py", b"def f():\r\n    return 1\n\n\ndef g():\n    pass\n")
    assert "line endings" in env.wf.check(path="m.py", code="def f():\n    return 2\n")


def test_every_refusal_leaves_the_file_exactly_as_it_was(env):
    before = env.get()
    for code in ("def add(:\n", "def add(files):\n    # ... existing code ...\n", "print(1)\n", "def add(files):\n    for f in files:\n        print(f)\n", "class Repo:\n    class In:\n        pass\n"):
        assert env.go(code).startswith("Error"), code
        assert env.get() == before
    with pytest.raises(Exception, match="nothing was changed"):
        env.wf.fn(path="a.py", code="def add(:\n")
    assert env.get() == before


def test_the_change_can_be_undone(env):
    env.hist.begin_turn("t1", "change add")
    env.go("def add(files):\n    return 1\n")
    assert env.get() != BASE.encode()
    turn = env.hist.pending_turns()[-1]
    assert env.hist.apply(env.hist.plan([turn]), False).restored == ["a.py"] and env.get() == BASE.encode()


def test_our_own_write_keeps_the_file_fresh_for_the_next_one(env):
    env.go("def add(files):\n    return 1\n")
    assert env.wf.check(path="a.py", code="def add(files):\n    return 2\n") is None


def test_edit_file_with_identical_text_points_to_write_function_for_python_only(env):
    error = env.edit.check(path="a.py", old_string="return 1", new_string="return 1")
    assert "write_function" in error and "already says exactly that" in error
    env.put("t.txt", "return 1\n")
    assert "write_function" not in env.edit.check(path="t.txt", old_string="return 1", new_string="return 1")


def test_edit_files_whole_function_fallback_no_longer_deletes_methods_or_doubles_decorators(env):
    env.edit.fn(path="a.py", old_string="class Repo:\n    def log(self):\n        return [1]", new_string="class Repo:\n    def log(self):\n        return [self.head]")
    after = env.get().decode()
    assert "return [self.head]" in after and "def size(self)" in after and "head = None" in after and after.count("class Repo") == 1
    env.put("d.py", "import functools\n\n\n@functools.cache\ndef f():\n    return 1\n")
    env.edit.fn(path="d.py", old_string="def f():\n    return 0", new_string="@functools.cache\ndef f():\n    return 2")
    assert env.get("d.py").decode() == "import functools\n\n\n@functools.cache\ndef f():\n    return 2\n"


def test_edit_files_fallback_does_not_claim_a_replacement_that_added_a_function(env):
    error = env.edit.check(path="a.py", old_string="def log():\n    return 0", new_string="def log():\n    return 1")      # no self: it would be a new function
    assert error.startswith("Error") and "was not found" in error and env.get() == BASE.encode()


def test_write_file_will_not_turn_a_working_python_file_into_a_broken_one(env):
    error = env.write.check(path="a.py", content="def f(:\n")
    assert error.startswith("Error") and "NOT applied" in error and "still works" in error
    with pytest.raises(Exception, match="NOT applied"):
        env.write.fn(path="a.py", content="def f(:\n")
    assert env.get() == BASE.encode()
    env.put("broken.py", "def f(:\n")
    assert env.write.check(path="broken.py", content="def g(:\n") is None            # it was broken already: any write may be the repair
    assert env.write.check(path="new.py", content="def g(:\n") is None                # a new file has nothing to protect
    assert env.write.check(path="a.txt", content="def f(:\n") is None


def test_write_file_says_which_definitions_the_new_content_no_longer_has(env):
    out = env.write.fn(path="a.py", content="import sys\n\n\ndef add(files):\n    pass\n\n\nclass Repo:\n    def log(self):\n        return []\n")
    assert out.startswith("Overwrote a.py") and "Repo.size" in out and "main" in out and "gone" in out
    env.put("b.py", "def f():\n    pass\n")
    assert "gone" not in env.write.fn(path="b.py", content="def f():\n    return 1\n\n\ndef g():\n    pass\n")


# --- one list, rules, hooks, modes ----------------------------------------------------------------------------------------

def test_one_list_of_edit_tools():
    from harness.tools.base import EDIT_TOOLS
    assert EDIT_TOOLS == ("write_file", "edit_file", "write_function")
    pair = re.compile(r'\(?"(?:write_file|edit_file)", "(?:write_file|edit_file)"[,)]')
    root = Path(__file__).resolve().parent.parent
    leftovers = [str(p.relative_to(root)) for folder in ("harness", "scripts") for p in (root / folder).rglob("*.py") if p.name != "base.py" and pair.search(re.sub(r".*EDIT_TOOLS = .*", "", p.read_text(encoding="utf-8")))]
    assert leftovers == []
    assert "write_function" in (root / "harness/web/static/app.js").read_text(encoding="utf-8")


@pytest.fixture
def perm_tools(tmp_path):
    ws = Workspace(tmp_path)
    return ws, {t.name: t for t in default_tools(ws)}


def decide(perms, tools, path="src/app.py", name="write_function"):
    args = {"path": path, "code": "def f():\n    pass\n"} if name == "write_function" else {"path": path, "old_string": "a", "new_string": "b"}
    return perms.decide(ToolCall("1", name, args), tools[name])


def test_a_deny_or_ask_rule_on_edit_file_also_covers_write_function(perm_tools):
    ws, tools = perm_tools
    assert "write_function" in tools
    perms = Permissions(ws, "bypass", [Rule.parse("edit_file(src/**)", "deny")])
    assert decide(perms, tools).action == "deny" and decide(perms, tools, "other/x.py").action == "allow"
    assert Permissions(ws, "bypass", [Rule.parse("edit_file", "deny")]).decide(ToolCall("1", "write_function", {"path": "a.py", "code": "x"}), tools["write_function"]).action == "deny"
    asking = Permissions(ws, "bypass", [Rule.parse("edit_file(src/**)", "ask")])
    assert decide(asking, tools).action == "ask" and decide(asking, tools, "other/x.py").action == "allow"
    assert decide(Permissions(ws, "bypass", [Rule.parse("edit_file", "ask")]), tools, "z.py").action == "ask"


def test_an_allow_rule_for_edit_file_does_not_extend_to_write_function(perm_tools):
    ws, tools = perm_tools
    perms = Permissions(ws, "default", [Rule.parse("edit_file", "allow"), Rule.parse("edit_file(src/**)", "allow")])
    assert decide(perms, tools, name="edit_file").action == "allow" and decide(perms, tools).action == "ask"
    assert decide(Permissions(ws, "default", [Rule.parse("write_function", "allow")]), tools).action == "allow"


def test_modes_treat_write_function_like_the_other_edits(perm_tools):
    ws, tools = perm_tools
    assert decide(Permissions(ws, "accept-edits"), tools).action == "allow"
    assert decide(Permissions(ws, "plan"), tools).action == "deny"
    assert decide(Permissions(ws, "default"), tools).action == "ask"
    assert decide(Permissions(ws, "accept-edits"), tools, ".git/hooks/x.py").action == "ask"
    assert decide(Permissions(ws, "bypass"), tools, ".github/workflows/x.py").action == "ask"


def test_a_hook_that_matches_edit_file_also_matches_write_function(perm_tools):
    ws, tools = perm_tools
    call = ToolCall("1", "write_function", {"path": "src/app.py", "code": "x"})
    for perms in (Permissions(ws), None):
        hooks = Hooks([], ws.root, perms)
        assert hooks.matches(Rule.parse("edit_file", "ask"), call, tools["write_function"])
        assert not hooks.matches(Rule.parse("read_file", "ask"), call, tools["write_function"])
    hooks = Hooks([], ws.root, Permissions(ws))
    assert hooks.matches(Rule.parse("edit_file(src/**)", "ask"), call, tools["write_function"])
    assert not hooks.matches(Rule.parse("edit_file(docs/**)", "ask"), call, tools["write_function"])


# --- what the model is told, and the plan's Python steps ------------------------------------------------------------------------

def test_the_prompts_mention_write_function_and_the_fail_nudge_keeps_edit_file():
    from harness.plan import IDLE_STEP, LATER_STEP
    from harness.session import EDIT_NUDGE, FAIL_NUDGE, HOW
    for text in (HOW, EDIT_NUDGE, FAIL_NUDGE, IDLE_STEP, LATER_STEP):
        assert "write_function" in text
    assert "edit_file" in FAIL_NUDGE and "edit_file" in HOW and "edit_file" in LATER_STEP


STEP_PY = "File: a.py\nAdd: the log command\nProve it with: python a.py log"


def test_edit_file_is_not_offered_while_the_plans_step_is_a_python_file(tmp_path, monkeypatch):
    from tests.test_plan import make_session, tool_names
    s = make_session(tmp_path, monkeypatch)
    names = lambda: tool_names(s)    # noqa: E731
    assert "edit_file" in names() and "write_function" in names()
    s.plan_size, s.plan_now = 3, (STEP_PY, 0)
    assert "edit_file" not in names() and "write_function" in names() and "write_file" in names()
    _, error = s.agent.tools.resolve(ToolCall("1", "edit_file", {"path": "a.py", "old_string": "a", "new_string": "b"}))
    assert "write_function" in error
    s.plan_now = ("File: notes.txt\nAdd: x\nProve it with: cat notes.txt", 0)
    assert "edit_file" in names()
    s.plan_now = ("Edit shop/cart.py: multiply price by quantity", 0)                  # a step without a File: line keeps it
    assert "edit_file" in names()
    s.plan_now = (STEP_PY, 0)
    s.plan_size = 0                                                                     # the plan is over
    assert "edit_file" in names()
