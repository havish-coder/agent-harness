"""Follow-up F4: a small model pastes the code it was asked to put in a file. Asking it to save it never worked (0 of 4, then 0 of 2 live: it pasted
the file again and said "saved"), so the harness makes the write_file call itself: you are asked as for any write, and the request ends there.

tests/replies/ holds the replies of qwen3:4b-instruct this was found with, word for word."""
import re
from pathlib import Path

from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.session import code_blocks
from tests.test_todo import make_session

REPLIES = Path(__file__).parent / "replies"
PASTED = (REPLIES / "pasted_code.md").read_text(encoding="utf-8")
ASKED = "now create a cpp file where you write the code for dijkistra algorithm"
LONG = "\n".join(f"x{i} = {i}" for i in range(30))


def ask(tmp_path, monkeypatch, request, *replies, approve=True, mode="default", session=None, **settings):
    s = session or make_session(tmp_path, monkeypatch, mode=mode, **settings)
    s.agent.provider = ScriptedProvider(list(replies))          # no spare reply: asking the model once more fails the test
    asked, events = [], []
    s.agent.approve = lambda call, tool, decision=None: asked.append(call) or approve
    s.agent.on_event = lambda kind, data: events.append((kind, data))
    return s, s.agent.run(request), asked, events


def files(s):
    return sorted(p.relative_to(s.ws.root).as_posix() for p in s.ws.root.rglob("*") if p.is_file())


def test_the_chat_that_failed_now_asks_once_and_saves(tmp_path, monkeypatch):
    s, answer, asked, events = ask(tmp_path, monkeypatch, ASKED, text(PASTED))
    assert [(c.name, c.arguments["path"]) for c in asked] == [("write_file", "dijkstra.cpp")]          # named in its first line
    code = (s.ws.root / "dijkstra.cpp").read_text(encoding="utf-8")
    assert code.startswith("// dijkstra.cpp") and code.endswith("return 0;\n}\n") and "```" not in code
    assert "dijkstra.cpp" in answer and "Created" in answer and s.agent.stop_reason == "completed"
    assert [d.arguments["path"] for k, d in events if k == "saving_code"] == ["dijkstra.cpp"]
    roles = [m.role for m in s.agent.messages]
    assert roles == ["system", "user", "assistant", "tool", "assistant"] and "#include" not in s.agent.messages[2].content      # once in the chat, not twice


def test_no_means_no_file_and_the_answer_says_so(tmp_path, monkeypatch):
    s, answer, asked, _ = ask(tmp_path, monkeypatch, ASKED, text(PASTED), approve=False)
    assert len(asked) == 1 and files(s) == [] and "not saved" in answer.lower() and s.agent.denied


def test_run_it_goes_back_to_the_model_after_the_save(tmp_path, monkeypatch):
    s, answer, _, _ = ask(tmp_path, monkeypatch, ASKED + " and run it", text(PASTED), text("a"), text("b"), text("c"))
    assert files(s) == ["dijkstra.cpp"] and any("didn't run them" in m.content for m in s.agent.messages)


def test_the_name_comes_from_the_code_the_request_or_the_reply(tmp_path, monkeypatch):
    for request, body, name in (("make waves.py", f"```python\n{LONG}\n```", "waves.py"),
                                ("make a python file", f"Here is `waves.py`:\n```python\n{LONG}\n```", "waves.py"),
                                ("make a python file", f"```python\n{LONG}\n```\nRun `python waves.py`.", "waves.py"),
                                ("make a python file", f"```python\n# src/waves.py\n{LONG}\n```", "src/waves.py"),
                                ("make a python file", f"```python\n{LONG}\n```", "program.py")):
        s, *_ = ask(tmp_path / name.replace("/", "_") / str(len(body)), monkeypatch, request, text(body))
        assert files(s) == [name], body[-60:]


def test_a_file_you_already_have_is_not_replaced(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    (s.ws.root / "waves.py").write_text("mine")
    ask(tmp_path, monkeypatch, "make waves.py", text(f"```python\n{LONG}\n```"), session=s)
    assert (s.ws.root / "waves.py").read_text() == "mine" and (s.ws.root / "waves-2.py").read_text().startswith("x0 = 0")


def test_a_page_in_three_files(tmp_path, monkeypatch):
    body = ("**index.html**\n```html\n<p>1</p>\n<p>2</p>\n<p>3</p>\n```\n**style.css**\n```css\np {\n  color: red;\n}\n```\n"
            "Open it:\n```bash\ncd .\nls\nstart index.html\n```")
    s, _, asked, _ = ask(tmp_path, monkeypatch, "create the files of a small page", text(body))
    assert files(s) == ["index.html", "style.css"] and len(asked) == 2                 # the commands are advice, not a file


def test_a_readme_with_code_in_it_is_saved_whole():
    reply = (REPLIES / "pasted_readme.md").read_text(encoding="utf-8")
    (first, *_) = code_blocks(reply)
    assert first[0] == "markdown" and first[1].startswith("# LLM Council") and "ollama pull" in first[1] and "## How to Run" in first[1]


def test_save_it_takes_the_code_from_the_answer_before(tmp_path, monkeypatch):
    s, answer, asked, _ = ask(tmp_path, monkeypatch, "give me the code for a stack in python", text(f"```python\n{LONG}\n```"))
    assert asked == [] and files(s) == [] and answer.startswith("```python")                        # you only asked to see it
    ask(tmp_path, monkeypatch, "save it", text("I've saved the code as `stack.py`."), session=s)
    assert files(s) == ["stack.py"] and (s.ws.root / "stack.py").read_text() == LONG + "\n"


def test_nothing_is_saved_when_no_file_was_asked_for(tmp_path, monkeypatch):
    for request in ("explain this code", "give me the code for waves", "how do I make a python file"):
        s, _, asked, _ = ask(tmp_path, monkeypatch, request, text(f"```python\n{LONG}\n```"))
        assert asked == [] and files(s) == []
    s, _, asked, _ = ask(tmp_path, monkeypatch, "make a python file", text("```python\nprint(1)\n```"))
    assert asked == []                                                                                # a snippet, not the file


def test_nothing_is_saved_in_plan_mode_or_after_a_real_write(tmp_path, monkeypatch):
    s, _, asked, _ = ask(tmp_path, monkeypatch, "make a python file", text(f"```python\n{LONG}\n```"), text("1. Write a.py\n2. Run it"), mode="plan")
    assert asked == [] and files(s) == []
    write = tool_calls(ToolCall("w", "write_file", {"path": "a.py", "content": "print(1)\n"}))
    s, _, asked, _ = ask(tmp_path / "b", monkeypatch, "make a python file", write, text(f"```python\n{LONG}\n```"))
    assert files(s) == ["a.py"] and len(asked) == 1


def test_the_cpp_is_complete():
    (code,) = [c for lang, c, _ in code_blocks(PASTED) if lang == "cpp"]
    assert code.count("{") == code.count("}") and re.search(r"int main\(\)", code)


def test_a_fix_of_a_file_you_have_is_not_saved_as_a_new_one(tmp_path, monkeypatch):
    """Granite 4 tiny, asked "app.py crashes. Fix it and run it.", pasted new code, and app-2.py appeared beside the broken app.py."""
    for n, request in enumerate(("app.py crashes. Fix it and run it.", "update app.py so it prints the total", "fix the bug and save the file app.py")):
        s = make_session(tmp_path / str(n), monkeypatch, todo=False)
        (s.ws.root / "app.py").write_text("broken")
        _, _, asked, _ = ask(tmp_path, monkeypatch, request, text(f"```python\n{LONG}\n```"), text("I can't."), text("I can't."), session=s)
        assert asked == [] and files(s) == ["app.py"], request
        assert sum("app.py is unchanged" in m.content and "edit_file" in m.content for m in s.agent.messages) == 1


def test_run_it_alone_is_not_a_request_for_a_file(tmp_path, monkeypatch):
    s, _, asked, _ = ask(tmp_path, monkeypatch, "run it and show me the code", text(f"```python\n{LONG}\n```"), todo=False)
    assert asked == [] and files(s) == []
