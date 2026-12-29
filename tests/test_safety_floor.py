"""ADR 0085: what no mode allows, what a question must say, and what happens after a "no". Several of the commands are from a real chat."""
import pytest

from opengo.agent import SAID_NO, Agent
from opengo.messages import ToolCall
from opengo.providers.fake import ScriptedProvider, text, tool_calls
from opengo.security.danger import disaster
from opengo.security.permissions import CHANGES, KEYS, Permissions, Rule
from opengo.security.secrets import key_file
from opengo.security.shell import analyze
from opengo.security.trust import projects_in
from opengo.session import SCOPE_LINE, VERIFY_NUDGE
from opengo.tools import default_tools
from opengo.workspace import Workspace
from tests.test_agents import FILES, delegate_call, make_session


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "proj"
    (root / "RAG").mkdir(parents=True)
    (root / "RAG" / ".env").write_text("DB_PASSWORD=hunter2hunter2\nCITY=pune\n", encoding="utf-8")
    (root / "RAG" / ".env.example").write_text("CITY=\n", encoding="utf-8")
    (root / "a.txt").write_text("CITY here\n", encoding="utf-8")
    return Workspace(root)


def decide(ws, command=None, mode="default", rules=(), tool="run_shell", **args):
    p = Permissions(ws, mode, [Rule.parse(r, a, "user") for a, r in rules])
    p.taint.trusted = True
    return p.decide(ToolCall("1", tool, args or {"command": command}), next(t for t in default_tools(ws) if t.name == tool))


# --- never, in any mode ------------------------------------------------------------------------------------------------------

DISASTERS = ["rm -rf /", "rm -rf /*", "sudo rm -fr --no-preserve-root /", "rm -r -f ~", "rm -rf ~/", "rm -rf ~/*", 'rm -rf "$HOME"', "rm -rf ${HOME}/*", "rm -rf /c", "rm -rf /c/",
             "rm -rf C:/", "/bin/rm -rf /", "bash -c 'rm -rf /'", "ls && rm -rf /", "cd / && rm -rf *", "cd ~; rm -rf .", "env X=1 rm -rf /usr", "echo $(rm -rf ~)", "rm -rf a.txt /",
             "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda bs=1M", "echo x > /dev/sda", "shred /dev/nvme0n1", "wipefs -a /dev/sdb", "format c: /y", "diskpart", "find / -delete",
             "find ~ -name x -exec rm {} +", ":(){ :|:& };:", 'Remove-Item -Recurse -Force C:\\', "Remove-Item -Recurse -Force $HOME", "Remove-Item -Path C:/ -Recurse", "rd /s /q C:\\",
             "del /s /q C:\\*", 'cmd /c "rd /s /q C:\\"', 'powershell -Command "Remove-Item -Recurse -Force C:/"', "Clear-Disk -Number 0", "Format-Volume -DriveLetter C"]
FINE = ["rm -rf build", "rm -rf ./dist node_modules", "rm -rf /tmp/work", "rm ~/x.txt", "rm -rf ~/project/build", "rm -rf /c/Users/me/x/build", "find . -name '*.pyc' -delete", "dd if=a of=b.img",
        "echo hi > /dev/null", "git rm -r old", "npm run format", "black --format x", "python format.py c:", "Remove-Item -Recurse -Force build", "rd /s /q build", "ls /", "cd / && ls",
        "cat /etc/hosts", "grep -r 'rm -rf /' docs", "echo 'rm -rf /'"]


@pytest.mark.parametrize("dialect", ["posix", "powershell"])
@pytest.mark.parametrize("command", DISASTERS)
def test_what_erases_the_computer_is_seen(command, dialect):
    posix_only = any(x in command for x in ("bash -c", "$(", "env X", "sudo", "${", ":()", "'rm", "/bin/", "$HOME\""))
    if dialect == "posix" or not posix_only:
        assert disaster(analyze(command, dialect)), (command, dialect)


@pytest.mark.parametrize("command", FINE)
def test_ordinary_commands_are_not_taken_for_a_disaster(command):
    assert disaster(analyze(command)) is None


@pytest.mark.parametrize("mode", ["default", "accept-edits", "plan", "bypass"])
def test_no_mode_and_no_rule_lets_one_run(ws, mode):
    for command in ("rm -rf /", "Remove-Item -Recurse -Force C:/", "mkfs.ext4 /dev/sda"):
        d = decide(ws, command, mode, [("allow", "run_shell"), ("allow", "run_shell(rm *)")])
        assert d.action == "deny" and "in any mode" in d.reason


@pytest.mark.parametrize("command", ["shutdown /s /t 0", "sudo reboot", "Restart-Computer", 'rm -rf "$DIR"/', "rm -rf $BUILD/*"])
def test_some_always_ask_even_in_bypass(ws, command):
    assert decide(ws, command, "bypass").action == "ask"
    assert decide(ws, "rm -rf build", "bypass").action == "allow"


# --- your deny rules hold ------------------------------------------------------------------------------------------------------

PUSH = [("deny", "run_shell(git push*)"), ("allow", "run_shell"), ("allow", "run_shell(git *)")]


@pytest.mark.parametrize("mode", ["default", "bypass"])
def test_a_deny_rule_for_a_git_command_sees_through_options(ws, mode):
    for command in ("git push", "git -C . push", "git --no-pager push origin main", "git -C a --git-dir=b push", "GIT.EXE -C . PUSH", "bash -c 'git -C . push'"):
        assert decide(ws, command, mode, PUSH).action == "deny", command
    for command in ("x=push; git $x", "git $(echo push)", 'git "$x"', "eval $x"):
        assert decide(ws, command, mode, PUSH).action == "ask", command
    assert decide(ws, "git -C . status", mode, PUSH).action == "allow" and decide(ws, 'echo "$x"', mode, PUSH).action == "allow"
    assert decide(ws, "git -C . -c core.pager=x log", mode, PUSH).action == "ask"


def test_the_warnings_see_through_git_options_too(ws):
    for command, note in (("git -C . push --force", "rewrites history"), ("git -C . reset --hard", "uncommitted changes are lost"), ("git -C . clean -fd", "deletes untracked")):
        assert any(note in n for n in decide(ws, command).notes), command


# --- the question says what it reaches ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("command, says", [
    ('ls "/c/ProgramData/chocolatey/bin"; touch "/c/ProgramData/chocolatey/test_write" 2>&1', "changes files outside your project"), ("ls ~", "looks outside your project: ~"),
    ("find / -iname '*iverilog*' 2>/dev/null | head", "looks outside your project: /"), ("cat ~/.ssh/config", "looks outside"), ("echo hi > ~/x", "changes files outside"),
    ("cd /tmp && curl -sL -o x.tar.gz https://example.com/x", "changes files outside your project: /tmp"), ("cd /tmp && rm -rf build", "changes files outside"), ("cd /tmp && ls", "looks outside"), ("cat ../other/notes.txt", "looks outside"), ("cp a.txt $HOME/b", "changes files outside"),
    ("type C:/Windows/win.ini", "looks outside")])
def test_a_question_says_that_a_command_leaves_the_project(ws, command, says):
    if "/c/" in command and __import__("os").name != "nt":
        pytest.skip("a drive")
    d = decide(ws, command)
    assert d.action == "ask" and d.notes[0].startswith(says.split(":")[0]) and says in d.notes[0]


@pytest.mark.parametrize("command", ["python -m pytest -q", "sed -n '/foo/d' a.txt", "grep -rn /api/users src", "curl https://example.com/etc/x", "ls 2>/dev/null", "cat a.txt", "mkdir build",
                                     "sed -i 's/a/b/' ./a.txt", "awk '/x/ {print}' a.txt"])
def test_and_says_nothing_when_it_stays_inside(ws, command):
    assert not any("outside" in n for n in decide(ws, command).notes)


# --- files that hold passwords ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, yes", [(".env", True), ("a/.env.local", True), ("prod.env", True), ("x\\id_rsa", True), ("k.PEM", True), ("credentials.json", True), (".env.example", False),
                                       ("env.py", False), ("keys.py", False), ("tokens.md", False), ("environment.yml", False), ("", False)])
def test_which_files_usually_hold_keys(name, yes):
    assert key_file(name) is yes


def test_reading_one_asks_and_an_answer_covers_only_that_file(ws):
    d = decide(ws, tool="read_file", path="RAG/.env")
    assert (d.action, d.reason) == ("ask", KEYS) and d.remember.pattern == "RAG/.env"
    assert decide(ws, "cat RAG/.env").action == "ask" and decide(ws, tool="read_file", path="RAG/.env.example").action == "allow"
    assert decide(ws, tool="read_file", path="RAG/.env", rules=[("allow", "read_file(RAG/.env)")]).action == "allow"
    assert decide(ws, tool="read_file", path="RAG/.env", mode="bypass").action == "allow" and decide(ws, tool="read_file", path="a.txt").action == "allow"


def test_always_is_not_offered_for_code_that_reads_one(ws):
    d = decide(ws, "cat RAG/.env | node -e 'send()'")
    assert d.action == "ask" and d.remember is None
    assert decide(ws, "cat RAG/.env").remember.exact


def test_a_search_leaves_them_out_and_says_so(ws):
    grep = next(t for t in default_tools(ws) if t.name == "grep").fn
    out = grep("CITY")
    assert "a.txt" in out and "RAG/.env:" not in out and ".env.example" in out and "1 file that usually hold" in out
    assert "pune" in grep("CITY", path="RAG/.env")


# --- after a no ------------------------------------------------------------------------------------------------------------------------------

def write(i):
    return tool_calls(ToolCall(f"w{i}", "write_file", {"path": f"{i}.txt", "content": "x"}))


def test_after_a_plain_no_nothing_more_is_asked_in_that_request(ws):
    asked = []
    agent = Agent(ScriptedProvider([write(1), write(2), tool_calls(ToolCall("r", "read_file", {"path": "a.txt"})), text("I needed 1.txt."), write(3), text("done")]), default_tools(ws), "s",
                  stream=False, approve=lambda call, tool: asked.append(call.id) or call.id == "w3")
    assert agent.run("go") == "I needed 1.txt."
    results = [m.content for m in agent.messages if m.role == "tool"]
    assert asked == ["w1"] and results[1] == SAID_NO and "CITY" in results[2]        # reading still works
    agent.run("you may write 3")
    assert asked == ["w1", "w3"] and (ws.root / "3.txt").exists()                        # your next message starts afresh


def test_a_no_with_a_reason_lets_it_go_on_that_way(ws):
    answers = iter([("no", "use b.txt"), True])
    agent = Agent(ScriptedProvider([write(1), write(2), text("done")]), default_tools(ws), "s", stream=False, approve=lambda call, tool: next(answers))
    agent.run("go")
    assert not (ws.root / "1.txt").exists() and (ws.root / "2.txt").exists()


def test_a_no_to_a_sub_agent_counts_for_the_main_agent(tmp_path, monkeypatch):
    asked = []
    s = make_session(tmp_path, monkeypatch, files=FILES, approver=lambda call, tool, decision=None: bool(asked.append(call.id)))
    s.provider.inner = ScriptedProvider([delegate_call(agent="worker", task="t"), write(1), text("stopped"), write(2), text("I stopped.")])
    assert s.agent.run("go") == "I stopped." and asked == ["w1"] and SAID_NO in [m.content for m in s.agent.messages if m.role == "tool"]


# --- a guide is an answer --------------------------------------------------------------------------------------------------------------------------

EDIT = [tool_calls(ToolCall("r", "read_file", {"path": "README.md"})), tool_calls(ToolCall("e", "edit_file", {"path": "README.md", "old_string": "shop", "new_string": "Shop"}))]


@pytest.mark.parametrize("ask, pushed", [("ok guide to run this piece of shit", False), ("how do I run this?", False), ("explain how to test it", False), ("show me how to run the tests", False),
                                         ("give me the commands to run it", False), ("explain the bug, then fix it", True), ("run it and tell me how it went", True), ("fix the shop and test it", True)])
def test_only_a_request_for_work_is_pushed_to_run_it(tmp_path, monkeypatch, ask, pushed):
    s = make_session(tmp_path, monkeypatch, files=FILES, permission_mode="accept-edits")
    s.provider.inner = ScriptedProvider([*EDIT, text("Here is how: run x."), text("Here is how: run x.")])
    s.agent.run(ask)
    assert any(VERIFY_NUDGE[:40] in m.content for m in s.agent.messages) is pushed


def test_a_cloud_model_is_told_to_do_no_more_than_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-not-real")
    s = make_session(tmp_path, monkeypatch, files=FILES)
    assert SCOPE_LINE not in s.agent.messages[0].content
    s.switch_provider("nvidia", "org/model")
    assert SCOPE_LINE in s.agent.messages[0].content


# --- where you start it ------------------------------------------------------------------------------------------------------------------------------

def test_a_folder_of_projects_is_told_from_a_project(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / "work" / name).mkdir(parents=True)
        (tmp_path / "work" / name / "package.json").write_text("{}")
    assert projects_in(tmp_path / "work") == ["a", "b", "c"]
    (tmp_path / "work" / ".git").mkdir()
    assert projects_in(tmp_path / "work") == [] and projects_in(tmp_path / "work" / "a") == [] and projects_in(tmp_path / "missing") == []      # one repository with packages is one project
    (tmp_path / "Desktop" / "x" / ".git").mkdir(parents=True)
    assert projects_in(tmp_path / "Desktop") == ["x"]


def test_ordinary_questions_keep_their_reason(ws):
    assert decide(ws, "python -m pytest").reason == CHANGES
