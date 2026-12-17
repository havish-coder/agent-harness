"""A stand-in for llama-server in tests: /health, and /v1/chat/completions that answers with what it was started with."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[sys.argv.index("--port") + 1])


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send(200, {"status": "ok"})

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + os.environ["LLAMA_API_KEY"]:
            return self.send(401, {"error": "bad key"})
        if asked["messages"][-1]["content"] == "crash":
            os._exit(3)
        said = {"pid": os.getpid(), "args": sys.argv[1:], "top_k": asked.get("top_k"), "temperature": asked.get("temperature")}
        self.send(200, {"choices": [{"message": {"content": json.dumps(said)}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 40}, "timings": {"predicted_ms": 2000}})

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
