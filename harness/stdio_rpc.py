"""The server side of newline-delimited JSON-RPC 2.0 over stdio: what `harness mcp-serve` and `harness acp` talk through.

harness/mcp.py is the client side of the same wire (one JSON message per line on a child's stdin and stdout). Here the other program starts us
and we answer. Three things keep the wire safe:

  * we own stdout. `claim_stdio` keeps the real stdout's binary buffer for frames and points `sys.stdout` at stderr, so a stray print, a
    `ui.info` or an engine message can never land in the middle of the protocol. Frames are UTF-8 bytes and "\\n", never the console's code page;
  * we own stdin. A reader thread reads it; a child that inherited it would swallow the client's next message, so every program the harness
    starts passes `stdin=subprocess.DEVNULL` (or a pipe);
  * every frame is written under one lock, because the reader thread (answers) and the agent's thread (notifications, our own requests) both write.

A handler is `fn(params) -> result`; it raises `RpcError(code, message)` to answer with an error (any other exception is -32603). A handler
runs on the reader thread, so one that takes long must be named in `threaded` (it then runs on its own thread, and the reader stays free for
`ping`, a cancel, or the answer to our own request). `call` sends a request to the client and blocks until the reader thread brings its answer.
"""
import io
import itertools
import json
import queue
import sys
import threading
from collections.abc import Callable

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class RpcError(Exception):
    """An error answer: raised by a handler to send one, and by `call` when the client answered with one."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class Closed(Exception):
    """The client closed the connection while we waited for its answer."""


def claim_stdio():
    """(stdin, stdout) as binary streams for frames; afterwards `print` goes to stderr and `input()` finds nothing."""
    frames_in, frames_out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin = io.StringIO("")
    return frames_in, frames_out


class Rpc:
    def __init__(self, handlers: dict[str, Callable[[dict], object]], inp, out, threaded=()):
        self.handlers, self.inp, self.out, self.threaded = handlers, inp, out, set(threaded)
        self.write_lock = threading.Lock()
        self.ids = itertools.count(1)
        self.pending: dict[int, queue.Queue] = {}
        self.closed = threading.Event()               # the client's end of stdin ended (or we can't write any more)

    # --- the wire -----------------------------------------------------------------------------
    def send(self, message: dict) -> None:
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n"    # json.dumps escapes newlines: one line
        with self.write_lock:
            try:
                self.out.write(data)
                self.out.flush()
            except (OSError, ValueError):             # the client is gone: nobody to tell
                self.closed.set()

    def notify(self, method: str, params: dict | None = None) -> None:
        self.send({"method": method, **({"params": params} if params is not None else {})})

    def call(self, method: str, params: dict | None = None, timeout: float | None = None):
        """Send a request to the client and wait for its result. RpcError: it answered with an error. Closed: it went away.
        TimeoutError: no answer in `timeout` seconds (None waits for ever)."""
        number = next(self.ids)
        answer: queue.Queue = queue.Queue(maxsize=1)
        self.pending[number] = answer
        if self.closed.is_set():                      # checked after registering, so the reader can't end between the two unseen
            self.pending.pop(number, None)
            raise Closed("the client has gone")
        self.send({"id": number, "method": method, **({"params": params} if params is not None else {})})
        try:
            message = answer.get(timeout=timeout)
        except queue.Empty:
            self.pending.pop(number, None)
            raise TimeoutError(f"no answer to {method} in {timeout:g} s") from None
        if message is None:
            raise Closed("the client has gone")
        if "error" in message:
            error = message["error"] if isinstance(message["error"], dict) else {}
            raise RpcError(error.get("code", INTERNAL_ERROR), str(error.get("message", "unknown error")))
        return message.get("result")

    # --- reading ------------------------------------------------------------------------------
    def serve(self) -> None:
        """Read until the client closes stdin (the end of the program). ponytail: a line has no size limit; the client is the user's own editor."""
        for line in iter(self.inp.readline, b""):
            if line.strip():
                self.handle_line(line)
        self.closed.set()                             # wake whoever is still waiting for an answer
        for waiting in list(self.pending.values()):
            waiting.put(None)

    def handle_line(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError:                            # bad UTF-8 and bad JSON alike
            return self.send({"id": None, "error": {"code": PARSE_ERROR, "message": "parse error"}})
        if not isinstance(message, dict):             # a batch (removed from MCP in 2025-06-18) or a bare value
            return self.send({"id": None, "error": {"code": INVALID_REQUEST, "message": "invalid request: expected one JSON object"}})
        method, number = message.get("method"), message.get("id")
        if method is None and "id" in message and ("result" in message or "error" in message):      # the answer to one of our calls
            waiting = self.pending.pop(number, None) if isinstance(number, int) else None
            if waiting is not None:
                waiting.put(message)
            return
        if not isinstance(method, str) or isinstance(number, (dict, list, bool)):
            return self.send({"id": number if isinstance(number, (int, str)) else None,
                              "error": {"code": INVALID_REQUEST, "message": "invalid request"}})
        params = message.get("params", {})
        if "id" not in message:                       # a notification: no answer, whatever happens
            handler = self.handlers.get(method)
            if handler is not None:
                try:
                    handler(params if isinstance(params, dict) else {})
                except Exception as e:                # ponytail: logged to stderr only; the client can't be told
                    print(f"notification {method} failed: {type(e).__name__}: {e}", file=sys.stderr)
            return
        if method in self.threaded:
            threading.Thread(target=self.answer, args=(number, method, params), name=f"rpc-{method}", daemon=True).start()
        else:
            self.answer(number, method, params)

    def answer(self, number, method: str, params) -> None:
        handler = self.handlers.get(method)
        try:
            if handler is None:
                raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = handler(params)
        except RpcError as e:
            return self.send({"id": number, "error": {"code": e.code, "message": e.message}})
        except Exception as e:                        # a bug in a handler must not end the connection
            return self.send({"id": number, "error": {"code": INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}"}})
        self.send({"id": number, "result": result})
