"""Scale S4: the rolling summary. A scripted streaming model, real threads, no sleeps longer than a blink."""
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from harness import config
from harness.agent import Agent
from harness.chats import replay
from harness.cli import handle_line
from harness.commands import load_commands
from harness.config import Settings
from harness.context.compact import is_summary
from harness.context.rolling import DIGEST_NOTE, FOLD_NOTE, Roll, Rolling, describe
from harness.context.tokens import ContextBudget, estimate_tokens, message_tokens
from harness.messages import Message, Reply, ToolCall, Usage
from harness.providers.base import TextDelta
from harness.security.taint import Taint
from harness.session import Session
from harness.tools.base import tool
from harness.tui.plain import PlainApprover, PlainUI
from harness.web.server import Hub, WebApp, WebUI
from harness.workspace import Workspace

NOTE = DIGEST_NOTE.split("{")[0]            # how a digest request begins


def filler(tokens: int) -> str:
    return "abcd " * tokens                  # one token per five characters


def turn(n: int, tokens: int = 600) -> list[Message]:
    call = ToolCall(f"c{n}", "read_file", {"path": f"file{n}.txt"})
    return [Message.user(f"request {n}", checkpoint=f"t{n}"), Message("assistant", "", tool_calls=[call]),
            Message.tool_result(call, filler(tokens)), Message("assistant", f"answer {n}")]


def conversation(turns: int, tokens: int = 600, system: str = "system") -> list[Message]:
    return [Message.system(system)] + [m for n in range(turns) for m in turn(n, tokens)]


class Fake:
    """A streaming model. A digest request gets `digest` (slowly: `chunks` pieces, `pause` apart), a fold gets `chapter`, anything else "ok".
    It counts how many requests are open at once."""
    model = "fake"

    def __init__(self, digest: str = filler(100) + "FACT", chapter: str = "CHAPTER", pause: float = 0.0, chunks: int = 1):
        self.digest, self.chapter, self.pause, self.chunks = digest, chapter, pause, chunks
        self.requests: list[tuple[list[Message], list[dict]]] = []
        self.active = self.most = 0
        self.guard = threading.Lock()

    def reply(self, messages) -> tuple[str, bool]:
        if messages[-1].content.startswith(NOTE):
            return self.digest, True
        return (self.chapter, False) if messages[-1].content.startswith(FOLD_NOTE.split("{")[0]) else ("ok", False)

    def begin(self, messages, tools) -> None:
        with self.guard:
            self.requests.append((list(messages), tools))
            self.active += 1
            self.most = max(self.most, self.active)

    def end(self) -> None:
        with self.guard:
            self.active -= 1

    def chat(self, messages, tools) -> Reply:
        self.begin(messages, tools)
        try:
            return Reply(Message("assistant", self.reply(messages)[0]), "end", Usage())
        finally:
            self.end()

    def stream(self, messages, tools):
        self.begin(messages, tools)
        try:
            text, slow = self.reply(messages)
            pieces = self.chunks if slow else 1
            size = max(1, len(text) // pieces)
            for i in range(0, len(text), size):
                time.sleep(self.pause if slow else 0)
                yield TextDelta(text[i:i + size])
            yield Reply(Message("assistant", text), "end", Usage())
        finally:
            self.end()                       # also when the reader closes the stream early


@tool(read_only=True)
def lookup(q: str) -> str:
    """Look something up. It takes many words to say what this tool does, because a definition like this one is sent with every
    request and counts against the window: it names the thing looked up, the places searched, the order they are tried in,
    what comes back when nothing is found, how long a result may be, and what to do with one that is cut off at the end."""
    return q


def make_agent(provider, turns=8, tokens=600, system="system", tools=(), **kw):
    events = []
    agent = Agent(provider, list(tools), system, context=ContextBudget(8_192, 2_048), stream=True,
                  on_event=lambda k, d: events.append((k, d)), **kw)
    agent.messages[:] = conversation(turns, tokens, system)
    agent.rolling = Rolling(agent, threading.RLock())
    return agent, events


def settle(rolling: Rolling) -> None:
    rolling.cancel()
    if rolling.thread is not None:
        rolling.thread.join(5)
        assert not rolling.thread.is_alive()


def kinds(events, kind):
    return [d for k, d in events if k == kind]


# --- the threshold ----------------------------------------------------------------------------

def test_the_threshold_counts_the_conversation_against_what_is_left_of_the_window():
    small, _ = make_agent(Fake(), turns=3)
    big, _ = make_agent(Fake(), turns=3, system=filler(1_000), tools=[lookup])
    ctx = small.context
    room_small = ctx.limit - message_tokens(small.messages[0])
    parts = big.context.check(big.messages, big.tools.schemas()).breakdown
    room_big = ctx.limit - parts.system - parts.tools
    assert parts.tools > 50 and room_big < room_small - 1_000
    # the same conversation: the load differs only by the room, so system and tool tokens are not in the numerator
    assert big.rolling.load() / small.rolling.load() == pytest.approx(room_small / room_big, rel=0.02)


def test_a_huge_system_prompt_alone_does_not_start_anything():
    agent, _ = make_agent(Fake(), turns=1, tokens=300, system=filler(4_500))     # everything is ~80% of the limit, the conversation ~20% of its room
    assert agent.context.check(agent.messages).estimated > 0.6 * agent.context.limit and agent.rolling.load() < 0.3
    agent.rolling.start()
    assert agent.rolling.thread is None


def test_nothing_starts_below_half_the_threshold():
    agent, _ = make_agent(Fake(), turns=1, tokens=100)
    agent.rolling.start()
    assert agent.rolling.thread is None and agent.rolling.ready() is None


# --- the digest -------------------------------------------------------------------------------

def test_a_digest_is_the_conversation_unchanged_plus_one_appended_note():
    fake = Fake()
    agent, events = make_agent(fake)
    agent.run("one more")
    before = list(agent.messages)
    agent.rolling.start()
    agent.rolling.thread.join(5)
    request, tools = fake.requests[-1]
    assert request[:-1] == before and request[-1].role == "user" and request[-1].content.startswith(NOTE)
    assert tools == fake.requests[-2][1] == agent.tools.schemas()               # the same definitions: the server's cache still applies
    assert '"request 0"' in request[-1].content and '"one more"' in request[-1].content   # from the first uncovered turn, up to the last
    assert [t for t, _ in agent.rolling.digests] == [fake.digest.strip()] and agent.rolling.upto == agent.messages[-2].checkpoint
    assert [r.what for r in agent.rolling.news] == ["digest"] and agent.messages == before      # the conversation itself is untouched


def test_the_digest_is_cut_at_its_cap_and_ignores_tool_calls():
    agent, _ = make_agent(Fake(digest=filler(2_000)))
    agent.rolling.write(threading.Event())
    assert estimate_tokens(agent.rolling.digests[0][0]) <= 350


def test_a_new_message_stops_a_running_digest_within_a_second_and_nothing_half_written_is_kept():
    fake = Fake(pause=0.1, chunks=200)                       # 20 s if left alone
    agent, _ = make_agent(fake)
    agent.rolling.start()
    deadline = time.monotonic() + 3
    while not fake.requests and time.monotonic() < deadline:
        time.sleep(0.01)
    assert fake.active == 1
    started = time.monotonic()
    agent.rolling.cancel()
    with agent.rolling.lock:                                 # what a foreground turn does next
        waited = time.monotonic() - started
    assert waited < 1 and fake.active == 0
    settle(agent.rolling)
    assert agent.rolling.digests == [] and agent.rolling.upto is None


def test_a_digest_that_fails_is_dropped_quietly():
    class Down(Fake):
        def stream(self, messages, tools):
            raise ConnectionError("down")
            yield
    agent, events = make_agent(Down())
    agent.rolling.start()
    settle(agent.rolling)
    assert agent.rolling.digests == [] and not agent.rolling.news


def test_the_digests_are_dropped_when_the_conversation_they_describe_is_gone():
    agent, _ = make_agent(Fake())
    agent.rolling.write(threading.Event())
    assert agent.rolling.digests
    del agent.messages[-8:]                                  # /rewind past the covered turns
    assert agent.rolling.sync() and agent.rolling.digests == [] and agent.rolling.upto is None
    agent.rolling.write(threading.Event())
    agent.messages[:] = conversation(8)                      # /reset or /resume: other message objects
    assert agent.rolling.sync() and agent.rolling.digests == []


# --- folding ----------------------------------------------------------------------------------

def test_digests_beyond_their_share_are_folded_into_a_chapter():
    fake = Fake(digest=filler(200))
    agent, events = make_agent(fake, turns=4)
    agent.rolling.share = 0.05                               # a cap of ~410 tokens: two digests of 200 are over 70% of it
    agent.rolling.write(threading.Event())
    assert len(agent.rolling.digests) == 1 and agent.rolling.chapters == []
    agent.messages.extend(m for n in (4, 5) for m in turn(n))
    agent.rolling.write(threading.Event())
    assert agent.rolling.chapters == ["CHAPTER"] and len(agent.rolling.digests) == 1
    assert agent.rolling.upto == "t5" and [r.what for r in agent.rolling.news] == ["digest", "digest", "chapter"]
    folded, tools = fake.requests[-1]
    assert folded[:-1] == agent.messages and folded[-1].content.startswith(FOLD_NOTE.split("{")[0]) and tools == agent.tools.schemas()   # an append, too
    assert agent.rolling.text().startswith("CHAPTER")


# --- rolling over -----------------------------------------------------------------------------

def test_the_next_request_is_system_summary_last_exchange_and_the_new_prompt():
    fake = Fake()
    agent, events = make_agent(fake)
    before = list(agent.messages)
    agent.rolling.write(threading.Event())
    agent.run("new prompt")
    messages = agent.messages
    assert messages[0] is before[0] and is_summary(messages[1]) and "FACT" in messages[1].content
    assert messages[2:6] == before[-4:]                      # the last exchange, as it was
    assert [m.role for m in messages[6:]] == ["user", "assistant"] and messages[6].content == "new prompt"
    sent = fake.requests[-1][0]
    assert sent[:6] == messages[:6] and sent[6].content == "new prompt" and len(sent) == 7
    assert not any(NOTE in m.content for m in sent)
    done = kinds(events, "compact")[0]
    assert done.archived == before[1:-4] and done.removed == len(before) - 5 and done.after < done.before and not done.fenced
    assert [r.what for r in kinds(events, "rolling")][-1] == "rolled" and agent.compactions == 1 and agent.archive == before[1:-4]
    assert agent.turn_start == 6 and agent.rolling.chapters and "FACT" in agent.rolling.chapters[0]


def test_a_rolled_over_summary_of_untrusted_content_is_fenced():
    agent, events = make_agent(Fake(), fence_untrusted=True)
    agent.permissions = SimpleNamespace(taint=Taint(sources=["web_fetch https://example.com"]))
    agent.rolling.write(threading.Event())
    agent.run("go")
    assert agent.messages[1].content.count("<untrusted") >= 1 and kinds(events, "compact")[0].fenced


def test_the_second_rollover_still_carries_the_first_summary():
    fake = Fake()
    agent, _ = make_agent(fake)
    agent.rolling.write(threading.Event())
    agent.run("first")
    fake.digest = filler(100) + "SECOND"
    agent.messages.extend(m for n in range(10, 17) for m in turn(n))
    agent.rolling.write(threading.Event())
    agent.run("second")
    text = agent.messages[1].content
    assert agent.compactions == 2 and "FACT" in text and "SECOND" in text


def test_without_digests_nothing_changes_and_a_full_window_is_summarised_the_old_way():
    fake = Fake()
    agent, events = make_agent(fake, turns=5)                # past the threshold, below full
    before = list(agent.messages)
    agent.run("go")
    assert agent.messages[:len(before)] == before and not kinds(events, "compact") and fake.requests[-1][0][:-1] == before
    agent, events = make_agent(Fake(), turns=12, auto_compact=True)         # beyond the window: the synchronous summary
    agent.run("go")
    assert agent.compactions == 1 and [d.removed > 0 for d in kinds(events, "compact")] == [True]
    assert agent.rolling.digests == [] and agent.rolling.chapters == [agent.messages[1].content.split("\n\n")[-2]]


def test_digests_that_do_not_reach_the_last_exchange_do_not_roll_over():
    agent, _ = make_agent(Fake())
    agent.rolling.write(threading.Event())
    agent.messages.extend(turn(8))                           # a new turn: the old last exchange is now unsummarised
    assert agent.rolling.ready() is None


# --- the session: one lock, chats, the switch -------------------------------------------------

class Quiet(PlainUI):
    def __init__(self):
        super().__init__()
        self.events = []

    def __call__(self, kind, data):
        self.events.append((kind, data))

    def warn(self, text_):
        pass


QUIET = {"journal": "off", "auto_memory": "off", "file_history": False, "todo": False, "audit_log": False, "background_tasks": False, "microcompact": False, "auto_compact": False}


def make_session(tmp_path, monkeypatch, ui=None, **settings):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    root = tmp_path / "work"
    root.mkdir(exist_ok=True)
    return Session(Settings(**(QUIET | settings)), Workspace(root), ui or Quiet(), PlainApprover(), interface="web" if ui else "terminal")


def grow(session, load: float) -> None:
    """Add turns until the conversation uses this share of the room it has."""
    n = 0
    while session.agent.rolling.load() < load:
        session.agent.messages.extend(turn(n, 300))
        n += 1


def test_the_settings_reach_the_agent(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, rolling_threshold=0.5, rolling_share=0.2)
    assert (s.agent.rolling.threshold, s.agent.rolling.share, s.agent.rolling.lock) == (0.5, 0.2, s.gpu_lock)
    (tmp_path / "x").mkdir()
    assert make_session(tmp_path / "x", monkeypatch, rolling_summary=False).agent.rolling is None


def test_a_saved_chat_replays_to_the_rolled_over_conversation(tmp_path, monkeypatch):
    ui = Quiet()
    s = make_session(tmp_path, monkeypatch, ui)
    s.agent.provider = fake = Fake()
    grow(s, 0.8)
    for m in s.agent.messages[1:]:                           # the chat log learns of each message, as it does when a turn adds them
        s.save_event("message", m)
    s.agent.rolling.write(threading.Event())
    s.agent.run("new prompt")
    done = [d for k, d in ui.events if k == "compact"]
    assert len(done) == 1 and [d.what for k, d in ui.events if k == "rolling"][-1] == "rolled"
    found = replay(s.chat.path)
    assert found.compactions == 1 and len(found.archive) == done[0].removed
    assert [(m.role, m.content) for m in found.messages] == [(m.role, m.content) for m in s.agent.messages[1:]]
    assert fake.requests[-1][0][1].content.startswith("[Summary")


def test_a_message_during_a_digest_waits_for_it_to_stop_and_never_overlaps_it(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch)
    s.agent.provider = fake = Fake(pause=0.05, chunks=60)    # a digest would take 3 s
    grow(s, 0.4)
    watcher, commands = SimpleNamespace(watching=nullcontext), load_commands(s.ws.root)
    handle_line(s, watcher, commands, "one")                 # the digest starts as the turn ends
    deadline = time.monotonic() + 3
    while fake.active == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert fake.active == 1
    started = time.monotonic()
    handle_line(s, watcher, commands, "two")
    assert time.monotonic() - started < 1.5
    settle(s.agent.rolling)
    assert fake.most == 1 and s.agent.rolling.digests == []
    assert [m.content for m in s.agent.messages if m.role == "user"][-2:] == ["one", "two"]


def test_the_web_worker_shares_the_lock(tmp_path, monkeypatch):
    ui = WebUI(Hub())
    s = make_session(tmp_path, monkeypatch, ui)
    s.agent.provider = fake = Fake(pause=0.05, chunks=60)
    grow(s, 0.4)
    app = WebApp(s, load_commands(s.ws.root))
    assert app.send("one")
    ui.turn.join(10)
    deadline = time.monotonic() + 3
    while fake.active == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert fake.active == 1
    assert app.send("two")
    ui.turn.join(10)
    assert not ui.turn.is_alive()
    settle(s.agent.rolling)
    assert fake.most == 1 and [m.content for m in s.agent.messages if m.role == "user"][-2:] == ["one", "two"]


def test_the_journal_checkpoint_waits_for_the_lock(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr("harness.session.update_journal", lambda *a, **k: called.append(1) or SimpleNamespace(ok=False, reason="stub"))
    s = make_session(tmp_path, monkeypatch, journal="on")
    with s.gpu_lock:
        t = threading.Thread(target=lambda: s.checkpoint("test"), daemon=True)
        t.start()
        t.join(0.3)
        assert t.is_alive() and not called                   # held back by another thread's turn
    t.join(5)
    assert not t.is_alive() and called == [1]


def test_turned_off_it_changes_nothing(tmp_path, monkeypatch):
    s = make_session(tmp_path, monkeypatch, rolling_summary=False)
    s.agent.provider = fake = Fake()
    s.agent.messages.extend(conversation(3)[1:])
    before = list(s.agent.messages)
    handle_line(s, SimpleNamespace(watching=nullcontext), load_commands(s.ws.root), "go")
    assert s.agent.rolling is None and s.agent.messages[:len(before)] == before
    assert len(fake.requests) == 1 and not any(t.name == "harness-digest" for t in threading.enumerate())
    assert not any(k == "rolling" for k, _ in s.ui.events)


def test_the_line_every_interface_shows():
    assert describe(Roll("digest", 120, 300, 900)) == "rolling summary: digest written (~120 tokens; the summary holds ~300 of at most 900)"
    assert describe(Roll("rolled", 800, 300, 900)) == "rolling summary: started again from the digests (~800 tokens now)"
