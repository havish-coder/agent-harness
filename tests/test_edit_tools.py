"""Lesson 12: edits are exact, fresh, reviewable and preserve the file's format."""
import os

import pytest

from harness.agent import Agent
from harness.tools.edit import EditError, make_edit_tools
from harness.tools.fs import make_fs_tools
from harness.workspace import Workspace
from tests.fakes import ScriptedProvider, call, calls, final

CART = "class Cart:\n    def subtotal(self):\n        return sum(price for _, price, qty in self.items)\n"


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "cart.py").write_text(CART, encoding="utf-8")
    (tmp_path / "dup.txt").write_text("x = 1\ny = 2\nx = 1\n", encoding="utf-8")
    (tmp_path / "win.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    return Workspace(tmp_path)


@pytest.fixture
def t(ws):
    return {tool.name: tool for tool in make_fs_tools(ws) + make_edit_tools(ws)}


def read(t, path):
    return t["read_file"].fn(path=path)


def edit(t, **args):
    return t["edit_file"].fn(**args)


def test_an_unread_file_is_refused_with_its_content(t):
    error = t["edit_file"].check(path="cart.py", old_string="price for", new_string="price * qty for")
    assert error.startswith("Error: the edit was NOT made: you hadn't read 'cart.py' yet.")
    assert "     3\t        return sum(price for _, price, qty in self.items)" in error   # the file, as read_file shows it
    # showing it counts as reading it: the same call now goes through
    assert t["edit_file"].check(path="cart.py", old_string="price for", new_string="price * qty for") is None


def test_edit_applies_once_and_returns_a_diff(ws, t):
    read(t, "cart.py")
    out = edit(t, path="cart.py", old_string="sum(price for", new_string="sum(price * qty for")
    assert out.startswith("Edited cart.py: 1 replacement.")
    assert "-        return sum(price for _, price, qty in self.items)" in out
    assert "+        return sum(price * qty for _, price, qty in self.items)" in out
    assert "price * qty" in (ws.root / "cart.py").read_text(encoding="utf-8")
    # our own edit keeps the file "fresh": a second edit needs no re-read
    assert edit(t, path="cart.py", old_string="def subtotal", new_string="def sub_total").startswith("Edited")


def test_not_found_gives_the_closest_line(t):
    read(t, "cart.py")
    err = t["edit_file"].check(path="cart.py", old_string="  return sum(price for _, price in self.items)",
                               new_string="x")
    assert "was not found" in err
    assert "most similar line in the file is line 3" in err


def test_ambiguous_match_lists_lines_and_replace_all_works(ws, t):
    read(t, "dup.txt")
    err = t["edit_file"].check(path="dup.txt", old_string="x = 1", new_string="x = 3")
    assert "appears 2 times" in err and "(lines 1, 3)" in err
    assert edit(t, path="dup.txt", old_string="x = 1", new_string="x = 3", replace_all=True).startswith(
        "Edited dup.txt: 2 replacements.")
    assert (ws.root / "dup.txt").read_text(encoding="utf-8") == "x = 3\ny = 2\nx = 3\n"


def test_stale_file_is_refused_but_touch_alone_is_not(ws, t):
    read(t, "cart.py")
    p = ws.root / "cart.py"
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))   # only the timestamp changes
    assert t["edit_file"].check(path="cart.py", old_string="qty", new_string="q") is None
    p.write_text(CART + "# edited by the user\n", encoding="utf-8")    # real change
    error = t["edit_file"].check(path="cart.py", old_string="qty", new_string="q")
    assert "NOT made: 'cart.py' changed since you read it" in error and "# edited by the user" in error


def test_write_file_refuses_a_changed_file_with_edit_file_first(ws, t):
    read(t, "cart.py")
    (ws.root / "cart.py").write_text(CART + "# edited by the user\n", encoding="utf-8")
    error = t["write_file"].check(path="cart.py", content="x\n")
    head, _, body = error.partition("\n")
    assert error.startswith("Error: write_file was NOT run: 'cart.py' changed since you read it")
    assert "edit_file" in head and "# edited by the user" in body


def test_crlf_files_keep_their_line_endings(ws, t):
    read(t, "win.txt")
    edit(t, path="win.txt", old_string="one\ntwo", new_string="ONE\nTWO")
    assert (ws.root / "win.txt").read_bytes() == b"ONE\r\nTWO\r\nthree\r\n"


def test_copied_line_numbers_are_stripped(ws, t):
    read(t, "cart.py")
    out = edit(t, path="cart.py", old_string="     2\t    def subtotal(self):", new_string="     2\t    def subtotal(self) -> float:")
    assert out.startswith("Edited")
    assert "    def subtotal(self) -> float:\n" in (ws.root / "cart.py").read_text(encoding="utf-8")


def test_other_edit_errors(t):
    read(t, "cart.py")
    check = t["edit_file"].check
    assert "identical" in check(path="cart.py", old_string="a", new_string="a")
    assert "use write_file" in check(path="new.py", old_string="a", new_string="b")
    assert "old_string is empty" in check(path="cart.py", old_string="", new_string="b")


def test_write_creates_files_and_folders(ws, t):
    assert t["write_file"].check(path="pkg/new.py", content="x = 1\n") is None
    assert not t["write_file"].is_destructive({"path": "pkg/new.py"})
    assert t["write_file"].fn(path="pkg/new.py", content="x = 1\ny = 2\n") == "Created pkg/new.py (2 lines). new.py has no syntax errors."
    assert (ws.root / "pkg" / "new.py").read_bytes() == b"x = 1\ny = 2\n"


def test_overwrite_requires_a_read_and_is_destructive(ws, t):
    assert t["write_file"].is_destructive({"path": "cart.py"})
    error = t["write_file"].check(path="cart.py", content="")
    head = error.split("\n")[0]
    assert error.startswith("Error: write_file was NOT run: you hadn't read 'cart.py' yet") and "edit_file" in head
    ws.reads.clear()
    with pytest.raises(EditError):
        t["write_file"].fn(path="cart.py", content="")       # the tool itself refuses too
    out = t["write_file"].fn(path="cart.py", content="pass\n")   # the refusal showed the file
    assert out.startswith("Overwrote cart.py (1 line, was 3).")


def big(ws, name, n=200):
    (ws.root / name).write_text("".join(f"line {i}\n" for i in range(n)), encoding="utf-8")


def test_a_small_change_to_a_large_file_must_use_edit_file(ws, t):
    big(ws, "server.js")
    read(t, "server.js")
    old = (ws.root / "server.js").read_text(encoding="utf-8")
    new = old.replace("line 5\n", "line five\n").replace("line 90\n", "").replace("line 150\n", "line 150\nextra\n")
    error = t["write_file"].check(path="server.js", content=new)
    assert error.startswith("Error: server.js already exists (200 lines) and this write changes only 3 of them.")
    assert "use edit_file" in error and "write_function" not in error
    assert "old_string:\nline 5\nnew_string:\nline five" in error          # the old lines, verbatim
    assert "old_string:\nline 89\nline 90\nline 91" not in error
    assert "(empty: delete them)" in error and "line 150\nextra" in error
    with pytest.raises(EditError):
        t["write_file"].fn(path="server.js", content=new)
    assert (ws.root / "server.js").read_text(encoding="utf-8") == old      # nothing written


def test_writing_a_whole_file_read_only_in_part_is_refused(ws, t):
    big(ws, "inv.py", 244)
    old = (ws.root / "inv.py").read_text(encoding="utf-8")
    t["read_file"].fn(path="inv.py", offset=1, limit=50)
    error = t["write_file"].check(path="inv.py", content="x = 1\n")
    assert error.startswith("Error: you have read only lines 1-50 of inv.py (244 lines)")
    assert "read_file(path='inv.py', offset=51)" in error and "write_function" in error
    with pytest.raises(EditError):
        t["write_file"].fn(path="inv.py", content="x = 1\n")
    assert (ws.root / "inv.py").read_text(encoding="utf-8") == old          # nothing written
    t["read_file"].fn(path="inv.py", offset=51, limit=100)
    assert "lines 1-150, " not in t["write_file"].check(path="inv.py", content="x = 1\n")
    assert "offset=151" in t["write_file"].check(path="inv.py", content="x = 1\n")
    t["read_file"].fn(path="inv.py", offset=151)
    assert t["write_file"].check(path="inv.py", content="x = 1\n") is None   # every line seen, in three reads


def test_a_gap_in_the_reads_is_named(ws, t):
    big(ws, "gap.txt", 100)
    t["read_file"].fn(path="gap.txt", offset=1, limit=10)
    t["read_file"].fn(path="gap.txt", offset=50, limit=51)
    error = t["write_file"].check(path="gap.txt", content="x\n")
    assert "lines 1-10, 50-100 of gap.txt (100 lines)" in error and "offset=11" in error


def test_whole_reads_own_writes_and_new_files_are_not_partial(ws, t):
    big(ws, "full.txt", 30)
    read(t, "full.txt")
    assert t["write_file"].check(path="full.txt", content="x\n") is None
    assert t["write_file"].check(path="brand_new.txt", content="x\n") is None
    t["write_file"].fn(path="mine.txt", content="".join(f"new {i}\n" for i in range(300)))
    assert t["write_file"].check(path="mine.txt", content="again\n") is None   # its own write counts as seen


def test_a_python_file_is_pointed_at_write_function(ws, t):
    big(ws, "app.py")
    (ws.root / "app.py").write_text("".join(f"x{i} = {i}\n" for i in range(100)), encoding="utf-8")
    read(t, "app.py")
    new = (ws.root / "app.py").read_text(encoding="utf-8").replace("x3 = 3", "x3 = 33")
    assert "write_function" in t["write_file"].check(path="app.py", content=new)


def test_real_rewrites_small_files_and_new_files_are_allowed(ws, t):
    big(ws, "a.txt")
    read(t, "a.txt")
    mostly = "".join(f"new {i}\n" if i % 10 < 7 else f"line {i}\n" for i in range(200))     # 70% changed
    assert t["write_file"].check(path="a.txt", content=mostly) is None
    big(ws, "small.txt", 50)
    read(t, "small.txt")
    assert t["write_file"].check(path="small.txt", content="line 0\nchanged\n" + "line 2\n") is None
    assert t["write_file"].check(path="brand_new.txt", content="x\n" * 300) is None
    read(t, "a.txt")
    same = (ws.root / "a.txt").read_text(encoding="utf-8")
    assert t["write_file"].check(path="a.txt", content=same) is None         # nothing changes: harmless


def test_previews_are_diffs(t):
    read(t, "cart.py")
    diff = t["edit_file"].preview(path="cart.py", old_string="subtotal", new_string="sub")
    assert diff.splitlines()[:2] == ["--- a/cart.py", "+++ b/cart.py"]
    assert t["write_file"].preview(path="new.txt", content="a\nb\n") == "new file new.txt (2 lines)\n+a\n+b"


def test_agent_never_asks_to_approve_a_doomed_edit(ws, t):
    asked = []
    provider = ScriptedProvider([calls(call("edit_file", path="cart.py", old_string="nope", new_string="x")),
                                 final("ok")])
    agent = Agent(provider, list(t.values()), "s", approve=lambda c, tool: asked.append(c) or True)
    agent.run("edit")
    assert asked == []                                               # the check failed first
    assert "edit was NOT made" in [m.content for m in agent.messages if m.role == "tool"][0]


def test_utf16_edit_explains(ws, t):
    (ws.root / "u16.txt").write_bytes("hello\n".encode("utf-16"))
    assert "hello" in read(t, "u16.txt")
    error = t["edit_file"].check(path="u16.txt", old_string="hello", new_string="bye")
    assert "is UTF-16" in error and "Convert it first" in error


def test_a_utf8_bom_file_is_editable_and_keeps_its_bom(ws, t):
    (ws.root / "bom.txt").write_bytes(b"\xef\xbb\xbfhello\nworld\n")
    read(t, "bom.txt")
    edit(t, path="bom.txt", old_string="hello", new_string="bye")
    assert (ws.root / "bom.txt").read_bytes() == b"\xef\xbb\xbfbye\nworld\n"


def test_a_huge_file_read_then_edit_is_refused_by_size(ws, t):
    (ws.root / "huge.log").write_bytes((b"x" * 99 + b"\n") * 500_000)
    read(t, "huge.log")
    error = t["edit_file"].check(path="huge.log", old_string="x", new_string="y")
    assert "too large to edit" in error


# --- an edit that removes a function says so (the Gemini run deleted `commit` with an edit_file and never knew) ---------------

GIT = "def commit(message):\n    return message\n\n\ndef log():\n    return []\n"


def test_an_edit_that_drops_a_python_function_names_it(t, ws):
    (ws.root / "git.py").write_text(GIT, encoding="utf-8")
    read(t, "git.py")
    out = edit(t, path="git.py", old_string="def commit(message):\n    return message\n", new_string="def branch(name):\n    return name\n")
    assert "These definitions are gone: commit." in out and "put them back" in out


def test_an_edit_that_keeps_every_function_says_nothing_of_it(t, ws):
    (ws.root / "git.py").write_text(GIT, encoding="utf-8")
    read(t, "git.py")
    assert "gone" not in edit(t, path="git.py", old_string="return []", new_string="return ['x']")


@pytest.mark.parametrize(("name", "text", "old", "new", "gone"), [
    ("app.js", "function save(x) {\n  return x;\n}\nfunction load() {}\n", "function save(x) {\n  return x;\n}\n", "", "save"),
    ("main.go", "package main\n\nfunc Add(a int) int {\n\treturn a\n}\n", "func Add(a int) int {\n\treturn a\n}\n", "", "Add"),
    ("lib.rs", "pub fn parse() {}\nfn helper() {}\n", "fn helper() {}\n", "", "helper"),
])
def test_other_languages_say_which_definitions_an_edit_dropped(t, ws, name, text, old, new, gone):
    (ws.root / name).write_text(text, encoding="utf-8")
    read(t, name)
    assert f"These definitions are gone: {gone}." in edit(t, path=name, old_string=old, new_string=new)


def test_a_text_file_edit_never_talks_of_definitions(t):
    read(t, "dup.txt")
    assert "gone" not in edit(t, path="dup.txt", old_string="y = 2\n", new_string="")
