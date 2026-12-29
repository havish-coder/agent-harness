"""The secret filter and ordinary code. It once hid `pass_count = pass_count + 1;` ("pass" is a secret word), so the model couldn't see the line,
and 10 of its 17 edits failed. In a code file an unquoted value is a variable; in a .env file it is the password itself."""
import time

import pytest

from opengo.agent import Agent
from opengo.chats import Chat
from opengo.mentions import expand_mentions
from opengo.messages import Message, ToolCall
from opengo.providers.fake import ScriptedProvider, text, tool_calls
from opengo.security.redact import is_code, redact, redacted
from opengo.tools import default_tools
from opengo.workspace import Workspace

SECRETS = [                                        # hidden everywhere, in a code file too
    "DB_PASSWORD=supersecretvalue", "export API_TOKEN=correct_horse_battery", "DB_PASSWORD=supersecretvalue  # prod", "password=hunter2hunter2",
    'password = "supersecretvalue"', "client_secret: 'abcdefghijkl'", 'self.password = "correct_horse_battery";', "--password=hunter2hunter2 --user bob",
    "password = hunter2hunter2;", "auth_token = 9f8e7d6c5b4a3f2e;", "# password = correct_horse_battery;", "// the token = correct_horse_battery;",
    "x = 1  # password: supersecretvalue", "password = 1234567890", "token = blue-horse-battery",
]
CONFIG_ONLY = [                                    # hidden unless the file is known to be code
    "password: supersecretvalue", "password = supersecretvalue", "Server=db;Password=correcthorse;User=sa", "Password=correct_horse_battery;Server=db",
    "password = correcthorse - change it monthly", "password = correcthorse and user = bob", "user=bob,password=correcthorse,host=db", "password = correcthorse;",
    "{password: correcthorse, user: bob}", "password = correct.horse.battery", "PASSWORD=supersecretvalue; ./run", "TOKEN=supersecretvalue && ./run",
    "password = correct_horse_battery;", "password = CorrectHorseBattery; // note", "password = correct.horse.battery;", "password=password-2024", "client_secret = secret_river_local;", "aws.secret = secret_admin;",
    "password = correcthorse | admin",
]
PLAIN = [                                          # shown everywhere: nothing but code reads like this
    "            pass_count = pass_count + 1;", "pass_count = pass_count+1;", "token_count = token_count + 1", "auth_state = auth_state_next;", "self.max_tokens = max_tokens",
    "    client_secret=client_secret,", "fsm.auth_state = r.auth_state_next;   // on the clock", "if key == wanted_key:\n        continue",
]
CODE_ONLY = [                                      # shown in a code file
    "auth_state = next_state", "tokens = usage.input_tokens + usage.output_tokens", "def auth(self, auth: AuthTypes | None) -> None:", "    self.tokens = out_tokens",
    'usage = {"input_tokens": r.usage.input_tokens}', "sorted(names, key=scheme.sort_name)", "key = call.name + dumps(call)", "auth_token = !reset_pending;", "secret.token = response.headers.token;",
]


@pytest.mark.parametrize("code", [False, True])
@pytest.mark.parametrize("line", SECRETS)
def test_a_real_secret_is_hidden_in_every_kind_of_file(line, code):
    assert redact(line, code).count == 1 and "[REDACTED" in redacted(line, code)


@pytest.mark.parametrize("line", CONFIG_ONLY)
def test_an_unquoted_value_is_hidden_unless_the_file_is_code(line):
    assert redact(line).count == 1


@pytest.mark.parametrize("line", PLAIN)
def test_a_line_that_can_only_be_code_is_shown(line):
    assert redacted(line) == redacted(line, True) == line


@pytest.mark.parametrize("line", CODE_ONLY)
def test_a_code_file_shows_its_variables(line):
    assert redacted(line, True) == line


@pytest.mark.parametrize("path, code", [("a/b.py", True), ("tb.V", True), ("x.ts", True), (".env", False), ("prod.env", False), ("c.yaml", False), ("run.sh", False),
                                        ("d.ini", False), ("notes.md", False), ("noext", False), ("", False), (None, False)])
def test_which_files_are_code(path, code):
    assert is_code(path) is code


LINE = "    auth_state = next_state"


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "a.py").write_text(f"def f(next_state):\n{LINE}\n    return auth_state\n", encoding="utf-8")
    (tmp_path / "conf.ini").write_text("user = bob\npassword = supersecretvalue\n", encoding="utf-8")
    return Workspace(tmp_path)


def run(ws, *calls):
    agent = Agent(ScriptedProvider([*(tool_calls(c) for c in calls), text("done")]), default_tools(ws), "s", approve=lambda call, tool: True, stream=False, redact_results=True)
    agent.run("go")
    return [m.content for m in agent.messages if m.role == "tool"]


def test_the_model_sees_code_and_not_the_password_beside_it(ws):
    code, conf = run(ws, ToolCall("1", "read_file", {"path": "a.py"}), ToolCall("2", "read_file", {"path": "conf.ini"}))
    assert LINE in code and "supersecretvalue" not in conf and "[REDACTED" in conf


def test_a_search_in_a_folder_named_like_a_code_file_still_hides(ws, tmp_path):
    (tmp_path / "lib.js").mkdir()
    (tmp_path / "lib.js" / "settings.txt").write_text("password = supersecretvalue\n", encoding="utf-8")
    found = run(ws, ToolCall("1", "grep", {"pattern": "password", "path": "lib.js"}))[0]
    assert "settings.txt" in found and "supersecretvalue" not in found


@pytest.mark.parametrize("unit", ["a", "a.", "a_b.", "aB->", "a "])
def test_a_very_long_value_takes_linear_time(unit):
    started = time.perf_counter()
    redact("auth_token = " + unit * 50_000 + "-x;", True)
    redact(("auth_token = next." + unit + ";") * 5_000, True)
    assert time.perf_counter() - started < 2


def test_an_attached_file_and_a_saved_chat_follow_the_same_rule(ws, tmp_path):
    sent, _ = expand_mentions("look at @a.py and @conf.ini", ws, redact=True)
    assert LINE.strip() in sent and "supersecretvalue" not in sent
    log = Chat(tmp_path / "chats" / "c.jsonl", "c", "m")
    call = ToolCall("1", "write_file", {"path": "a.py", "content": LINE + "\n"})
    log.message(Message("assistant", "", tool_calls=[call, ToolCall("2", "write_file", {"path": "conf.ini", "content": "password = supersecretvalue"})]))
    log.message(Message.tool_result(call, f"Created a.py\n+{LINE}"))
    saved = log.path.read_text(encoding="utf-8")
    assert saved.count("auth_state = next_state") == 2 and "supersecretvalue" not in saved


# --- the placeholder never gets into a file ------------------------------------------------------------------------------

HIDDEN = "password = [REDACTED: secret value]"


def test_an_edit_with_the_placeholder_is_refused_and_says_why(ws, tmp_path):
    read = ToolCall("0", "read_file", {"path": "conf.ini"})
    before = (tmp_path / "conf.ini").read_bytes()
    _, find, put, write = run(ws, read, ToolCall("1", "edit_file", {"path": "conf.ini", "old_string": HIDDEN, "new_string": "password = x"}),
                              ToolCall("2", "edit_file", {"path": "conf.ini", "old_string": "user = bob", "new_string": "user = eve\n" + HIDDEN}),
                              ToolCall("3", "write_file", {"path": "conf.ini", "content": "user = eve\n" + HIDDEN + "\n"}))
    for result in (find, put, write):
        assert result.startswith("Error") and "hid" in result and "supersecretvalue" not in result
    assert (tmp_path / "conf.ini").read_bytes() == before


def test_a_new_file_or_a_function_with_the_placeholder_is_refused_too(ws, tmp_path):
    new, fn = run(ws, ToolCall("1", "write_file", {"path": "new.ini", "content": HIDDEN}), ToolCall("2", "read_file", {"path": "a.py"}))[0], \
        run(ws, ToolCall("1", "read_file", {"path": "a.py"}), ToolCall("2", "write_function", {"path": "a.py", "code": f"def f(x):\n    p = '{HIDDEN}'\n    return p\n"}))[1]
    assert new.startswith("Error") and not (tmp_path / "new.ini").exists() and fn.startswith("Error") and "REDACTED" not in (tmp_path / "a.py").read_text()


def test_a_file_that_really_holds_the_text_can_still_be_edited(ws, tmp_path):
    (tmp_path / "doc.md").write_text("It shows `[REDACTED: api key]` there.\nold\n", encoding="utf-8")
    results = run(ws, ToolCall("1", "read_file", {"path": "doc.md"}),
                  ToolCall("2", "edit_file", {"path": "doc.md", "old_string": "`[REDACTED: api key]` there", "new_string": "`[REDACTED: api key]` here"}))
    assert results[1].startswith("Edited") and "here" in (tmp_path / "doc.md").read_text()
