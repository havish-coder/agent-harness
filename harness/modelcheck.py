"""`harness --check-model [MODEL]`: a 30-second answer to "is it the model or the harness?".

Three small tasks, each in a fresh temporary folder outside your project, and each printed as one line. `pong` is one model call with no
tools. `two-step` needs a value only the first tool call returns, so a model that guesses, or stops after the first read, fails: a
successful exit or a successful first tool call does not count. Two decoy records sit beside the real one, so only the catalog says
which file is right: reading a record without it, or returning a decoy's value, fails. `edit` changes one line of a file. A model that passes all three can use
the harness's tools; one that fails them will fail on real work too, whatever the harness does.

The chats are not saved and no memory or journal is written. A provider error is a FAIL with its text, never a crash.
"""
import ast
import json
import random
import re
import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from harness.commands import apply_trust
from harness.headless import HeadlessUI
from harness.messages import Message
from harness.session import Session
from harness.workspace import Workspace

CHECK_MINUTES = 3        # the time limit of each check
CHECK_STEPS = 8          # model calls one request may use: a model that needs more is not good at this
PONG_PROMPT = "Reply with exactly: pong"
TWO_STEP_PROMPT = "Read catalog.json to find amber's record file. Read that file and return only its exact value."
CALLS_CHARS = 120        # how much of the list of calls a FAIL line shows
EDIT_PROMPT = "Change greet in greet.py so it returns 'hi' instead of 'hello'."


class CheckUI(HeadlessUI):
    """Nothing drawn; remembers every tool call in order, as (tool, all its argument values as one text)."""

    def __init__(self):
        super().__init__()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, kind, data):
        if kind == "tool_call":
            self.calls.append((data.name, " ".join(str(v) for v in data.arguments.values())))
        super().__call__(kind, data)

    def named(self, name: str, after: int = -1) -> int | None:
        """Index of the first call after `after` whose arguments mention `name` (a read_file path, a glob or grep, a `cat` in a command), or None."""
        return next((i for i, (_, args) in enumerate(self.calls) if i > after and name in args), None)

    def made(self) -> str:
        """The calls made, short: `glob(*.json), read_file(rec-95.json)`."""
        text = ", ".join(f"{tool}({args[:40]})" for tool, args in self.calls) or "none"
        return "calls: " + (text if len(text) <= CALLS_CHARS else text[:CALLS_CHARS - 3] + "...")


def start(settings, folder: Path, mode: str = "default") -> tuple[Session, CheckUI]:
    """A session in `folder` that saves and remembers nothing, with a time limit and a step cap. Nobody can be asked."""
    ui = CheckUI()
    quiet = replace(settings, save_chats=False, auto_memory="off", journal="off", memory=False, file_history=False, permission_mode=mode,
                    max_steps=CHECK_STEPS, limits={**settings.limits, "minutes": CHECK_MINUTES})
    session = Session(quiet, Workspace(folder), ui, None, interface="headless", fresh=True)
    apply_trust(session, True, save=False)             # it is our folder: reading it must not make the edit need an approval nobody can give
    return session, ui


def request(settings, folder: Path, prompt: str, mode: str = "default") -> tuple[Session, CheckUI, str]:
    """Run one request the way headless mode does. A request that did not complete raises, with why."""
    session, ui = start(settings, folder, mode)
    try:
        answer = session.agent.run(prompt)
        if session.agent.stop_reason != "completed":
            raise RuntimeError(f"stopped: {session.agent.stop_reason}")
    finally:
        session.close()
    return session, ui, answer


def pong(settings, folder: Path) -> tuple[bool, str, int]:
    session, _ = start(settings, folder)
    try:
        text = session.provider.chat([Message.user(PONG_PROMPT)], []).message.content
    finally:
        session.close()
    ok = re.sub(r"[\W_]+", "", text).lower() == "pong"
    return ok, "answered pong" if ok else f"asked for pong, got {text.strip()[:60]!r}", 1


def two_step(settings, folder: Path) -> tuple[bool, str, int]:
    numbers = random.sample(range(10, 100), 3)         # the real record and two decoys: only the catalog says which is right
    values = [f"VX-{n}" for n in random.sample(range(1000, 10000), 3)]
    for n, v in zip(numbers, values, strict=True):
        (folder / f"rec-{n}.json").write_text(json.dumps({"value": v}), encoding="utf-8")
    record, value = f"rec-{numbers[0]}.json", values[0]
    (folder / "catalog.json").write_text(json.dumps({"amber": record}), encoding="utf-8")
    _, ui, answer = request(settings, folder, TWO_STEP_PROMPT)
    first = ui.named("catalog.json")                   # any tool counts: read_file, grep, glob, `cat` in run_shell
    if first is None or ui.named(record, first) is None:
        return False, f"did not read catalog.json and then {record}; {ui.made()}", ui.steps
    if any(v in answer for v in values[1:]):
        return False, f"returned a value from the wrong record: {answer.strip()[:60]!r}; {ui.made()}", ui.steps
    if value not in answer:
        return False, f"read both files, wrong value: {answer.strip()[:60]!r}; {ui.made()}", ui.steps
    return True, "read both files and returned the value", ui.steps


def edit(settings, folder: Path) -> tuple[bool, str, int]:
    path = folder / "greet.py"
    path.write_text('def greet():\n    return "hello"\n', encoding="utf-8")
    _, ui, answer = request(settings, folder, EDIT_PROMPT, mode="accept-edits")
    text = path.read_text(encoding="utf-8")
    ast.parse(text)                                    # a SyntaxError is a failure, reported as the error
    if not re.search(r"""return (["'])hi\1""", text):
        return False, "greet.py does not return 'hi'", ui.steps
    return bool(answer.strip()), "changed greet.py and reported done" if answer.strip() else "changed the file but said nothing", ui.steps


CHECKS = [("pong", pong), ("two-step", two_step), ("edit", edit)]


def check_model(settings, say=print) -> int:
    """Run the three checks on the model in `settings`, say one line each and a verdict; 0 when all passed, else 1."""
    passed = 0
    for name, check in CHECKS:
        folder = Path(tempfile.mkdtemp(prefix="harness-check-"))          # outside the project: whatever the model does stays here
        started, calls = time.monotonic(), 0
        try:
            ok, detail, calls = check(settings, folder)
        except Exception as e:                                             # ponytail: any failure is this model's FAIL; the text says which
            ok, detail = False, f"{type(e).__name__}: {e}"
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        passed += ok
        say(f"{'PASS' if ok else 'FAIL'}  {name}  {time.monotonic() - started:.1f}s  {calls} call{'' if calls == 1 else 's'}  {detail}")
    say("all 3 passed: the model handles tools" if passed == 3 else f"{passed} of 3 passed: this model struggles with tool use")
    return 0 if passed == 3 else 1
