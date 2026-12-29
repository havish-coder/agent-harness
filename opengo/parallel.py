"""Sub-agents side by side on a cloud model (ADR 0084).

Nearly all of a sub-agent's time is spent waiting for the model's reply. So only that wait overlaps. Each sub-agent has a thread, but:

- a thread works only while it holds the **baton**, and lets go of it while it waits for the model. One agent at a time touches the session;
- whatever acts on the world (tools, hooks, questions to you, the screen, the audit log) runs on the **request's own thread**, handed over with
  `on_main`. Esc, the page's Stop and the terminal's input work there and nowhere else, and that thread already holds the session's model lock.

So nothing else in the harness has to be thread-safe. What a sub-agent changes in the session for its own use (who is acting, which files it has
read) is put back every time it takes the baton.
"""
import queue
import threading
import time
from collections import deque
from collections.abc import Callable

TICK = 0.1            # seconds: how soon Esc is noticed while every agent waits (a wait without a timeout can't be interrupted on Windows)


class Stopped(BaseException):
    """The request was cancelled: a sub-agent's thread ends. Not an Exception, so no tool or retry takes it for a failure of its own."""


class Errand:
    """Something a sub-agent's thread wants done on the request's thread."""

    def __init__(self, fn: Callable, args: tuple, kwargs: dict):
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.value, self.error, self.done = None, None, threading.Event()

    def run(self) -> None:
        try:
            self.value = self.fn(*self.args, **self.kwargs)
        except KeyboardInterrupt:
            self.error = Stopped()
            raise
        except BaseException as e:
            self.error = e
        finally:
            self.done.set()


class SideBySide:
    """One group of jobs running together. `session` lends its `actor` and `ws.reads` to whoever holds the baton."""

    def __init__(self, session, width: int):
        self.session, self.width = session, width
        self.main = threading.current_thread()
        self.baton, self.stop, self.errands, self.mine = threading.Lock(), threading.Event(), queue.Queue(), threading.local()

    # --- the request's thread ----------------------------------------------------------------------------
    def run(self, jobs: list[Callable]) -> list:
        """Every job's value, in the order of `jobs`. Cancelled (KeyboardInterrupt): nobody starts anything more, and a reply still on its way
        from the model is dropped when it comes."""
        s = self.session
        before, todo, out, failed = (s.actor, s.ws.reads), deque(enumerate(jobs)), [None] * len(jobs), []

        def work():
            try:
                while todo and not self.stop.is_set():
                    try:
                        i, job = todo.popleft()
                    except IndexError:             # another thread took the last one
                        return
                    self.mine.no, self.mine.state, self.mine.seen, self.mine.held = i + 1, before, 0, False
                    try:
                        self.take()
                        out[i] = job()
                    finally:
                        self.give()
            except Stopped:
                pass
            except BaseException as e:
                failed.append(e)
            finally:
                self.errands.put(None)

        left = min(self.width, len(jobs))
        started = shown = time.monotonic()
        try:
            for _ in range(left):
                threading.Thread(target=work, daemon=True).start()       # daemon: a reply that never comes must not keep the program open
            while left:
                try:
                    errand = self.errands.get(timeout=TICK)
                except queue.Empty:
                    pass
                else:
                    if errand is None:
                        left -= 1
                    else:
                        errand.run()
                if left and time.monotonic() - shown >= 1:
                    shown = time.monotonic()
                    s.ui("progress", f"{left} agents working · {shown - started:.0f} s")      # (the page's Stop is noticed in here)
        finally:
            self.stop.set()
            with self.baton:                       # nobody holds it for longer than a moment: tools and hooks run on this thread
                s.actor, s.ws.reads = before
        if failed:
            raise failed[0]
        return out

    # --- a sub-agent's thread ----------------------------------------------------------------------------
    def take(self) -> None:
        self.baton.acquire()
        if self.stop.is_set():
            self.baton.release()
            raise Stopped()
        self.mine.held = True
        self.session.actor, self.session.ws.reads = self.mine.state
        self.mine.mark = self.session.permissions.taint.reads

    def give(self) -> None:
        if self.mine.held:
            self.mine.seen = self.untrusted_reads()
            self.mine.state = (self.session.actor, self.session.ws.reads)
            self.mine.held = False
            self.baton.release()

    def untrusted_reads(self) -> int:
        """How often this agent, and not one beside it, has read something untrusted."""
        return self.mine.seen + self.session.permissions.taint.reads - self.mine.mark

    @property
    def holding(self) -> bool:
        return self.mine.held

    @property
    def number(self) -> int:
        return self.mine.no

    def on_main(self, fn: Callable, *args, **kwargs):
        """Have the request's thread do it, and wait. The caller holds the baton, so `fn` sees this agent's session."""
        if threading.current_thread() is self.main:       # inside a tool this thread already runs for the agent: its events and questions
            return fn(*args, **kwargs)
        if self.stop.is_set():
            raise Stopped()
        errand = Errand(fn, args, kwargs)
        self.errands.put(errand)
        while not errand.done.wait(TICK):
            if self.stop.is_set():
                raise Stopped()
        if errand.error is not None:
            raise errand.error
        return errand.value

    def while_waiting(self, fn: Callable) -> Callable:
        """For a callback that comes while this agent waits for the model (a retry notice, its audit line): take the baton just for it."""
        def call(*args, **kwargs):
            self.take()
            try:
                return self.on_main(fn, *args, **kwargs)
            finally:
                self.give()
        return call

    def sleep(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise Stopped()

    def provider(self, inner) -> "Waiting":
        return Waiting(self, inner)


class Waiting:
    """A model whose calls let go of the baton: the only thing that really happens at the same time."""

    def __init__(self, side: SideBySide, inner):
        self.side, self.inner = side, inner

    @property
    def model(self) -> str:
        return self.inner.model

    def chat(self, messages, tools):
        self.side.give()
        try:
            return self.inner.chat(messages, tools)
        finally:
            self.side.take()
