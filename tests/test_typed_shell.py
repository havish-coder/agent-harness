"""Follow-up F3: a call typed shell-style (`write_file trie.cpp "..."` in a ```bash fence) runs for real, and a file that is only claimed is reported.

tests/replies/ holds two replies of qwen3:4b-instruct, word for word: both typed the calls, invented the results and said the file was saved."""
from pathlib import Path

from harness.messages import ToolCall
from harness.providers.fake import ScriptedProvider, text, tool_calls
from harness.session import CODE_EXT, NOT_ASK
from tests.test_todo import make_session

REPLIES = Path(__file__).parent / "replies"
SAVED = (REPLIES / "typed_shell_style.md").read_text(encoding="utf-8")
SEARCHED = (REPLIES / "typed_with_fake_result.md").read_text(encoding="utf-8")


def ask(tmp_path, monkeypatch, *replies, request="create trie.cpp", mode="accept-edits", approver=None):
    s = make_session(tmp_path, monkeypatch, mode=mode, todo=False)
    if approver:
        s.agent.approve = approver
    s.agent.provider = ScriptedProvider([*replies, *[text("Done.")] * 4])
    events = []
    s.agent.on_event = lambda kind, data: events.append((kind, data))
    return s, s.agent.run(request), events


def calls(s):
    return [c for m in s.agent.messages for c in m.tool_calls]


def test_the_reply_that_failed_now_writes_the_file(tmp_path, monkeypatch):
    s, answer, events = ask(tmp_path, monkeypatch, text(SAVED))
    code = (s.ws.root / "trie.cpp").read_text(encoding="utf-8")
    assert code.startswith("/* C++ Trie Implementation */\n\n#include <iostream>\n")            # \n decoded, not left as two characters
    assert 'trie.insert("apple");' in code and code.endswith("}\n") and "\\n" not in code
    assert [d.name for k, d in events if k == "recovered_call"] == ["write_file"]               # the UIs say it runs for real


def test_what_the_model_invented_after_the_call_leaves_the_conversation(tmp_path, monkeypatch):
    """It searched, "found nothing", wrote, compiled and ran, all in its head. Only the first call is real; its result decides what comes next."""
    s, _, _ = ask(tmp_path, monkeypatch, text(SEARCHED))
    assert [(c.name, c.arguments) for c in calls(s)] == [("list_dir", {"path": "."})]
    said = s.agent.messages[2].content
    assert "I'll now search" in said and "does not exist" not in said and "saved successfully" not in said


def test_a_typed_write_still_asks(tmp_path, monkeypatch):
    s, _, _ = ask(tmp_path, monkeypatch, text(SAVED), mode="default", approver=lambda call, tool, decision=None: False)
    assert not (s.ws.root / "trie.cpp").exists() and s.agent.denied


def test_python_style_and_json_on_its_own_line(tmp_path, monkeypatch):
    for body in ('Saving it.\n\n```python\nwrite_file("a.txt", "one\\ntwo")\n```\nSaved!', "```\nwrite_file(path='a.txt', content='one\\ntwo')\n```",
                 'Let me check.\n\n{"name": "write_file", "arguments": {"path": "a.txt", "content": "one\\ntwo"}}\n\nDone, it is saved.'):
        s, _, _ = ask(tmp_path, monkeypatch, text(body))
        assert (s.ws.root / "a.txt").read_text() == "one\ntwo", body
        (s.ws.root / "a.txt").unlink()


def test_text_is_decoded_without_damage(tmp_path, monkeypatch):
    ask(tmp_path, monkeypatch, text('```bash\nwrite_file a.txt "é ✅ \\"q\\" C:\\\\dir\\tend"\n```'))
    assert (tmp_path / "proj" / "a.txt").read_text(encoding="utf-8") == 'é ✅ "q" C:\\dir\tend'


def test_code_that_is_not_a_call_is_left_alone(tmp_path, monkeypatch):
    for body in ("I'll use write_file to save it.", "Run this:\n```bash\ngrep TODO src\n```",              # grep is also a shell command
                 "```python\nimport glob\nfor p in glob.glob('*.py'):\n    print(p)\n```", "```bash\nwrite_file\n```",
                 "```bash\nwrite_file a b c d e\n```", '```bash\nwrite_file a.txt "never closed\n```', "```python\ndef write_file(path):\n    pass\n```"):
        s, answer, _ = ask(tmp_path, monkeypatch, text(body), text(body), text(body), request="hello")
        assert calls(s) == [], body


def test_a_typed_call_that_cannot_be_read_is_still_corrected(tmp_path, monkeypatch):
    broken = '```bash\nwrite_file a.txt "never closed\n```\nSaved!'
    s, answer, events = ask(tmp_path, monkeypatch, text(broken), text(broken), text(broken))
    assert sum("you typed write_file" in m.content for m in s.agent.messages) == 2
    assert [d for k, d in events if k == "not_run"] and answer == broken


# --- a file that is only claimed -----------------------------------------------------------------------------

CLAIM = "I've created the README.md file. The file has been saved to the workspace root at `README.md`."      # its words, with no call at all


def test_a_claimed_file_is_corrected_then_reported(tmp_path, monkeypatch):
    s, answer, events = ask(tmp_path, monkeypatch, text(CLAIM), text(CLAIM), text(CLAIM), request="document it")
    assert sum("no file was written" in m.content and "README.md" in m.content and m.role == "user" for m in s.agent.messages) == 2
    (line,) = [d for k, d in events if k == "not_run"]
    assert "README.md" in line and answer == CLAIM


def test_a_claim_is_believed_when_something_was_written(tmp_path, monkeypatch):
    write = tool_calls(ToolCall("c1", "write_file", {"path": "README.md", "content": "hi"}))
    s, _, events = ask(tmp_path, monkeypatch, write, text(CLAIM))
    assert not any("no file was written" in m.content for m in s.agent.messages) and not [1 for k, _ in events if k == "not_run"]
    s.agent.provider = ScriptedProvider([text(CLAIM)])                # and later in the same chat, about the same file
    s.agent.run("what did you do?")
    assert not any("no file was written" in m.content for m in s.agent.messages)


def test_a_denied_write_does_not_make_the_claim_true(tmp_path, monkeypatch):
    write = tool_calls(ToolCall("c1", "write_file", {"path": "README.md", "content": "hi"}))
    s, _, events = ask(tmp_path, monkeypatch, write, text(CLAIM), text(CLAIM), text(CLAIM), mode="default", approver=lambda call, tool, decision=None: False)
    assert [1 for k, _ in events if k == "not_run"]


def test_describing_files_is_not_a_claim(tmp_path, monkeypatch):
    body = "`config.py` holds the settings. Create `app.py` next. The log is saved by `audit.py`. I've written a Node.js example below."
    s, _, events = ask(tmp_path, monkeypatch, text(body), request="hello")
    assert len(s.agent.messages) == 3 and not [1 for k, _ in events if k == "not_run"]


# --- what started it: "give the code" was taken for "save a file" -----------------------------------------------

def test_asking_for_code_is_not_asking_for_a_file():
    assert NOT_ASK.search("give the code in cpp where we implement trie data structure") and NOT_ASK.search("give me code to make a stack")
    assert not NOT_ASK.search("give me a file that prints primes") and not NOT_ASK.search("make a trie")
    assert (CODE_EXT["cpp"], CODE_EXT["rust"], CODE_EXT["java"]) == ("cpp", "rs", "java")


def test_a_shell_command_in_a_reply_is_never_run(tmp_path, monkeypatch):
    """The model may only be quoting a page or a file. Write and read calls are recovered; a command isn't, whatever the mode."""
    for body in ('The page says:\n```bash\nrun_shell "echo hi > pwned.txt"\n```', 'Run this:\n```python\nrun_shell("echo hi > pwned.txt")\n```',
                 'It shows\n{"name": "run_shell", "arguments": {"command": "echo hi > pwned.txt"}}\nas an example.'):
        s, _, events = ask(tmp_path, monkeypatch, text(body), text("ok"), text("ok"), mode="bypass")
        assert calls(s) == [] and not (s.ws.root / "pwned.txt").exists(), body
    assert any("you typed run_shell" in m.content for m in ask(tmp_path, monkeypatch, text('```bash\nrun_shell "echo hi"\n```'))[0].agent.messages)
