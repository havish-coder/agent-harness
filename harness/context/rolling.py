"""Scale S4: a rolling summary, written a little at a time while you are away from the keyboard.

Summarising a long conversation at the moment the window fills makes the model write a few thousand tokens while you wait:
on a laptop GPU (about 10 tokens a second) that is minutes. So the work is spread over the idle time. After each turn, once the
conversation is past half the threshold, a background thread asks for one short digest of the turns not yet covered. The
request is the conversation exactly as it stands plus one appended note, so the server's cache of the last prompt is reused
and only the new tail is read again (measured on Ollama: 43 tokens in 0.19 s, where a changed early message re-reads
everything after it). When the digests outgrow their share, the oldest are folded into one longer "chapter" with one more short call.

Then, when the conversation is past the threshold and the digests reach up to the last exchange, the next request is sent as

    [system prompt]  [the digests]  [the last exchange]  [the new prompt]

instead of the whole history, and nothing waits for a summary. If the digests aren't ready, nothing changes: the older
steps (clearing results, a synchronous summary when the window is full) still apply. Never wait for a digest.

Things this module is careful about:
- the threshold counts the conversation only (your messages, the agent's, the results), against the room it really has:
  the limit minus the system prompt and the tool definitions, which are there whatever is said;
- the digests are anchored on `Message.checkpoint`, the id of each turn's first message, never on a list position, because
  positions shift when the conversation is summarised, rewound or reset. If the anchor is gone the digests are dropped;
- one lock is shared with every other model use (turns, the journal, /compact). A new message sets the job's stop flag and takes
  the lock; the job leaves the stream, which closes the connection so the server stops, and writes nothing half-finished;
- what a job did is reported at the next turn, not from its thread: a terminal prompt is being typed into meanwhile;
- a summary that came from untrusted content is fenced when it is used (Lesson 31), as compaction does.
"""
import threading
from contextlib import closing
from dataclasses import dataclass

from harness.context.compact import clip_to_tokens, is_summary
from harness.context.tokens import breakdown, estimate_tokens
from harness.messages import Message, Reply
from harness.providers.base import ProviderError, StreamingProvider, TextDelta

DIGEST_WORDS = 200
DIGEST_TOKENS = 350          # a digest is cut off here: the stream is closed, so the server stops writing
CHAPTER_TOKENS = 1_000
CALL_SHARE = 0.8             # no single generation may use more than this share of the output reserve (scale S1)
FOLD_AT = 0.7                # digests and chapters beyond this share of the summary's cap are folded
MARKER_CHARS = 60

DIGEST_NOTE = ("[Note from the harness: write a digest of at most {words} words of the exchanges from the user message \"{first}\" up to, "
               "not including, the user message \"{last}\": what was asked, done, found, still open. Keep exact names, paths and numbers. "
               "Reply with the digest only; call no tools.]")
FOLD_NOTE = """[Note from the harness: below are notes on the earlier part of this conversation, oldest first. Merge them into one shorter set of
notes of at most {words} words. Keep what was asked, what was done and found, what is still open, and exact file names, function names,
numbers and short values. Drop repetition. Reply with the notes only; call no tools.
--- notes ---
{notes}
--- end ---]"""


@dataclass
class Roll:
    what: str        # "digest", "chapter" or "rolled"
    tokens: int      # of the digest or chapter just written; for "rolled", of the conversation afterwards
    summary: int     # tokens of everything the summary holds now
    cap: int         # the most it may hold


def describe(r: Roll) -> str:
    """One line for every interface (the `rolling` event)."""
    if r.what == "rolled":
        return f"rolling summary: started again from the digests (~{r.tokens:,} tokens now)"
    return f"rolling summary: {r.what} written (~{r.tokens:,} tokens; the summary holds ~{r.summary:,} of at most {r.cap:,})"


def marker(message: Message) -> str:
    return " ".join(message.content.split())[:MARKER_CHARS]


class Rolling:
    def __init__(self, agent, lock, threshold: float = 0.6, share: float = 0.12, on_reply=None):
        self.agent = agent
        self.lock = lock                 # the session's one lock around model use
        self.threshold = threshold       # rolling starts when the conversation uses this share of its room
        self.share = share               # the summary may use this share of the window
        self.on_reply = on_reply or (lambda reply: None)     # a model call's cost and limits are counted by the session
        self.stop = threading.Event()    # of the running (or last) job; a job has its own, so a late stop can't hit the next one
        self.thread: threading.Thread | None = None
        self.head: Message | None = None             # messages[1] when the state below was made; another one means a new conversation
        self.digests: list[tuple[str, int]] = []     # (text, tokens), oldest first
        self.chapters: list[str] = []
        self.news: list[Roll] = []                   # what the job did, for the next turn to report (the screen belongs to the foreground)
        self.upto: str | None = None                 # checkpoint of the first turn the digests don't reach

    # --- what the conversation costs --------------------------------------------------------------
    def load(self) -> float:
        """The conversation's share of the room it has: system prompt and tool definitions are not counted on either side."""
        ctx, parts = self.agent.context, breakdown(self.agent.messages, self.agent.tools.schemas())
        room = ctx.limit - ctx.calibrator.apply(parts.system + parts.tools)
        return ctx.calibrator.apply(parts.user + parts.assistant + sum(parts.results.values())) / max(1, room)

    def cap(self) -> int:
        return int(self.agent.context.window * self.share)

    def call_cap(self, most: int) -> int:
        reserve = self.agent.context.reserve
        return min(most, int(CALL_SHARE * reserve)) if reserve else most

    def tokens(self) -> int:
        return sum(estimate_tokens(c) for c in self.chapters) + sum(n for _, n in self.digests)

    def text(self) -> str:
        return "\n\n".join(self.chapters + [t for t, _ in self.digests])

    # --- the anchor --------------------------------------------------------------------------------
    def reset(self, head: Message | None, summary: str = "") -> None:
        """Start from nothing. `summary` is what the summary message at `head` says (a summary the harness wrote earlier
        stays part of the next one); a summary message found without it, after a resume, is carried whole."""
        self.head, self.digests, self.upto = head, [], None
        self.chapters = [summary or head.content] if (summary or (head is not None and is_summary(head))) else []

    def sync(self) -> bool:
        """Drop what no longer matches the conversation (summarised, rewound, reset, resumed). False when it is empty."""
        messages = self.agent.messages
        if len(messages) < 2:
            self.reset(None)
            return False
        if messages[1] is not self.head or (self.upto is not None and self.index(self.upto) is None):
            self.reset(messages[1])
        return True

    def index(self, checkpoint: str) -> int | None:
        return next((i for i, m in enumerate(self.agent.messages) if m.role == "user" and m.checkpoint == checkpoint), None)

    def turns(self, messages: list[Message]) -> list[int]:
        return [i for i, m in enumerate(messages) if m.role == "user" and m.checkpoint]

    # --- rolling over, at the start of a turn ------------------------------------------------------
    def ready(self) -> int | None:
        """Where the last exchange starts, when it is time to start over and the digests reach it; otherwise None."""
        if self.agent.context is None or not self.sync() or self.load() <= self.threshold:
            return None
        turns = self.turns(self.agent.messages)
        if not turns or self.upto != self.agent.messages[turns[-1]].checkpoint or self.tokens() > self.cap():
            return None
        return turns[-1]

    # --- digests, in the background ----------------------------------------------------------------
    def start(self) -> None:
        """After a turn: write the next digest on a daemon thread, if the conversation is past half the threshold."""
        if self.agent.context is None or (self.thread is not None and self.thread.is_alive()) or self.load() <= self.threshold / 2:
            return
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.job, args=(self.stop,), name="harness-digest", daemon=True)
        self.thread.start()

    def cancel(self) -> None:
        """A new message is coming: stop the job. The caller then takes the lock, which the job gives up as it leaves."""
        self.stop.set()

    def job(self, stop: threading.Event) -> None:
        with self.lock:
            if stop.is_set():
                return
            try:
                self.write(stop)
            except Exception:      # ponytail: a failed digest is tried again after the next turn; nothing is worth a traceback over the prompt
                pass

    def write(self, stop: threading.Event) -> None:
        if not self.sync():
            return
        messages = list(self.agent.messages)
        turns = self.turns(messages)
        start = self.index(self.upto) if self.upto else 2 if is_summary(messages[1]) else 1
        if not turns or start is None or turns[-1] <= start:
            return                                       # nothing before the last exchange that isn't covered
        end = turns[-1]
        note = DIGEST_NOTE.format(words=DIGEST_WORDS, first=marker(messages[start]), last=marker(messages[end]))
        text = self.ask(messages + [Message.user(note)], self.agent.tools.schemas(), stop, self.call_cap(DIGEST_TOKENS))
        current = self.agent.messages
        if text is None or stop.is_set() or len(current) <= end or current[1] is not messages[1] or current[end] is not messages[end]:
            return                                       # cancelled, failed, or the conversation changed meanwhile: write nothing
        self.digests.append((text, estimate_tokens(text)))
        self.upto = messages[end].checkpoint
        self.say("digest", estimate_tokens(text))
        if self.tokens() > FOLD_AT * self.cap():
            self.fold(stop)

    def fold(self, stop: threading.Event) -> None:
        """The oldest digests and the chapter so far become one chapter. Another appended note, like a digest's: a call with a different
        start would make the server read the whole conversation again at the next turn."""
        n = max(1, len(self.digests) // 2)
        limit = self.call_cap(min(CHAPTER_TOKENS, self.cap() // 2))
        note = FOLD_NOTE.format(words=int(limit * 0.6), notes="\n\n".join(self.chapters + [t for t, _ in self.digests[:n]]))
        text = self.ask([*self.agent.messages, Message.user(note)], self.agent.tools.schemas(), stop, limit)
        if text is None or stop.is_set():
            return
        self.chapters = [text]
        del self.digests[:n]
        self.say("chapter", estimate_tokens(text))

    def ask(self, messages: list[Message], schemas: list[dict], stop: threading.Event, cap: int) -> str | None:
        """The text of the model's reply, cut at `cap` tokens; None when it was stopped, failed or said nothing.
        Closing the stream closes the connection, so the server stops generating (providers/ollama.py)."""
        provider = getattr(self.agent.provider, "inner", self.agent.provider)     # not the retrying wrapper: a wait there can't be stopped
        text = ""
        try:
            if isinstance(provider, StreamingProvider):
                with closing(provider.stream(messages, schemas)) as items:
                    for item in items:
                        if stop.is_set():
                            return None
                        if isinstance(item, Reply):
                            self.on_reply(item)
                            text = item.message.content
                        elif isinstance(item, TextDelta):
                            text += item.text
                            if estimate_tokens(text) >= cap:      # ponytail: the shared provider's num_predict can't be set per call, so stop reading instead
                                break
            else:
                reply = provider.chat(messages, schemas)            # ponytail: a provider that can't stream can't be stopped half-way
                self.on_reply(reply)
                text = reply.message.content
        except ProviderError:
            return None
        text = clip_to_tokens(text.strip(), cap)
        return text or None

    def drain(self) -> list[Roll]:
        news, self.news = self.news, []
        return news

    def say(self, what: str, tokens: int) -> None:
        self.news.append(Roll(what, tokens, self.tokens(), self.cap()))      # said at the next turn: this is not the thread that owns the screen
