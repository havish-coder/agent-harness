"""Starts the real `harness` command line with a scripted model, for tests that run it as a subprocess (mcp-serve, acp).

    python tests/serve_fake.py mcp-serve --workspace DIR ...

The replies come from the JSON file named by HARNESS_FAKE_REPLIES: a list of reply dicts (messages.reply_to_dict), each with an optional
"delay" (seconds the model takes to answer, so a test can have a task running while it does something else).
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import cli, session  # noqa: E402
from harness.messages import reply_from_dict  # noqa: E402
from harness.providers.fake import ScriptedProvider  # noqa: E402


class Slow(ScriptedProvider):
    def __init__(self, items):
        super().__init__([reply_from_dict({k: v for k, v in i.items() if k != "delay"}) for i in items])
        self.delays = [i.get("delay", 0) for i in items]

    def chat(self, messages, tools):
        time.sleep(self.delays.pop(0) if self.delays else 0)
        return super().chat(messages, tools)


session.make_provider = lambda *a, **k: Slow(json.loads(Path(os.environ["HARNESS_FAKE_REPLIES"]).read_text(encoding="utf-8")))
cli.main(sys.argv[1:])
