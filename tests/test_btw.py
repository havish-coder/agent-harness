"""/btw: a side question answered from the conversation so far, kept nowhere."""
from harness.commands import load_commands
from harness.messages import Message, Reply, ToolCall, Usage
from tests.test_proof_flow import Rec, make_session


class Asker:
    model = "m"

    def __init__(self, text="an answer"):
        self.text, self.requests = text, []

    def chat(self, messages, tools):
        self.requests.append((list(messages), tools))
        return Reply(Message("assistant", self.text), "end", Usage(7, 3))


def test_btw_sends_a_copy_without_tools_and_keeps_nothing(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec(), save_chats=True)
    asker = s.provider = Asker()
    s.agent.messages += [Message.user("fix a.py"), Message("assistant", tool_calls=[ToolCall("c1", "read_file", {"path": "a.py"})])]
    before, tokens = list(s.agent.messages), s.limits.tokens
    out = load_commands(s.ws.root).get("btw").run(s, "what is a.py?")
    assert out == "an answer"
    [(sent, tools)] = asker.requests
    assert tools == [] and sent[-1].role == "user" and "what is a.py?" in sent[-1].content and "side question" in sent[-1].content
    assert not any(m.tool_calls for m in sent)                                  # the unanswered tool call is cut off
    assert s.agent.messages == before and s.chat is None                         # no history, no chat file
    assert s.limits.tokens == tokens + 10                                        # counted like any side call


def test_btw_without_a_question_says_how_it_is_used(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, ui=Rec())
    s.provider = Asker()
    assert "usage: /btw" in load_commands(s.ws.root).get("btw").run(s, "  ")
    assert s.provider.requests == []
