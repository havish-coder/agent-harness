"""Lesson 45: plan mode. Look first, then propose, then wait for a yes.

Permission mode `plan` (Lesson 29) already makes every tool that changes something refuse: the agent can read, search and think, nothing more. What it
lacked was the way out. A model that has finished looking has nowhere to put its plan except its answer, and nothing for the user to approve.

    /plan             turn plan mode on (or `--mode plan` at start)
    ...the agent reads, then calls exit_plan_mode(plan="1. ... 2. ..."), or (Lesson 58) just writes the plan as its answer
    the plan is shown, and the user chooses:
        [y] accept and implement, asking before each change   -> mode "default", and the harness asks the agent to carry it out
        [a] accept and implement, accepting file edits        -> mode "accept-edits", the same
        [e] edit the plan yourself (where the interface can edit text: the web page), then choose again
        [r] revise: say what to change                         -> the user's words go back to the model, still in plan mode
        [k] keep planning

Lesson 58: a 4B model called exit_plan_mode 0 times in 5 (Lesson 45's lab); it wrote its plan as its answer, nothing was offered, and the user had to
leave plan mode and ask again by hand. So the harness offers the same choices itself when a plan-mode request ends with an answer that looks like a plan.

Three properties carry the weight, and none of them depends on the model:
  * **The refusal is the permission layer's**, not a request in a prompt. In plan mode a write_file call is denied however the model was persuaded.
  * **Only the user's answer changes the mode.** `exit_plan_mode` is read-only for permissions (so plan mode allows it) but it does nothing itself: it shows
    the plan and asks, and the harness switches the mode when the user says yes. The model has no tool that leaves plan mode on its own say-so.
  * **The tool exists only in plan mode** (`Tool.enabled`): outside it the model isn't told about it and can't call it.

An approved plan is saved in the user's folder (not in the project), and its numbered steps start the todo list (Lesson 44), because a model that has just
written six steps has no excuse to need a second tool call to write them again, and the harness can parse them without asking the model to.
"""
import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from harness.todo import MAX_ITEMS, TodoItem, clean
from harness.tools.base import Tool, tool

PLAN_RULE = ("You are in plan mode. You can read and search, and you cannot change anything. For a change to this project, look at the files it needs. "
             "For something new, don't search this project for it: plan from what you know, use web_search for what you don't, and give it its own folder. "
             "Say how it really works inside (the data structures, file formats and algorithms of the real thing), not only its features. "
             "Then give your plan, with exit_plan_mode or as your answer: a one-line goal, numbered steps that each name the file and what goes in it "
             "or changes, how to check it works, and anything you are unsure of. Make each step one small piece that can be run and checked by itself: "
             "when the request lists commands or features, one step for each, never one step for all. "
             "Don't write the code yet. The user then accepts it, revises it, or asks you to keep planning.")
CHOICES = {"y": "Accept and implement (ask before each change)", "a": "Accept and implement (accept file edits)",
           "e": "Edit the plan myself", "r": "Revise: I'll say what to change", "k": "Keep planning"}
IMPLEMENT = "Your plan is approved. Carry it out now, and say what you did when you are done."       # a plan without numbered steps (you edited it)
# An approved plan is carried out one step per request (ADR 0068): asked for all of it at once, a small model writes everything, runs nothing and says it works.
STEP_REQUEST = """Step {k} of {n} of the approved plan:

{step}

Think only about this step: its file, its function, its command. Keep your reasoning short. Don't plan later steps and don't restate the task.

Do this step only, not the next ones. {how} Then run it with run_shell to check that it really works. If it fails, read the error, fix it and run it again."""
# A plan's own steps are often topics ("Data structures"): nothing to do, so nothing was done. Asked for exactly this, the model splits the job well.
SPLIT_REQUEST = """Here is what the user asked for:

{request}

Here is the plan they approved:

{plan}

Turn it into build steps for a programmer who does one at a time. Each step adds ONE small thing to one file and can be proved at once with one shell command. The first step \
makes the smallest program that runs. When the user lists commands or features, give each its own step, in an order where each builds on the ones before. Leave nothing out. The programmer sees only its own step, never this request: copy into each step, exactly as the request writes them, \
the commands, file formats and names that step needs.

Write only the steps, one per line, 3 to 14 lines. Put a real file name first. Each line has four parts, exactly like this:
app.py | add the login command, which checks the password against users.json | python app.py login ann secret | prints logged in

The third part is ONE command that proves the step: python, then a .py file of the plan, then plain arguments (no argument starting with / or \\, none with .. ~ $ : | < >, no loops). \
To prove a step that needs an earlier one, join the commands with &&. The files a.txt, b.txt and file.txt and an empty folder remote exist when it runs.
The fourth part says what it must show, in one of these forms: prints TEXT (a few words the program prints; they are not in the command), prints an id (a 40-character hex id), \
creates PATH (a file the command makes), page shows TEXT (the command starts a web page: write {{port}} where its port number goes)."""
# The second ask, when steps of the first leave out things the request names (E-C): the same text, then this.
RESPLIT = """

Your steps leave out these parts of the request, which no step carries:
{items}

Write all the steps again. Copy each of these, exactly as written above, into the step that needs it."""
PROVEN_STEP = """File: {file}
Add: {add}
Prove it with: {proof}"""
EXPECTED_FORM = re.compile(r"(?:prints|creates|page shows)\b", re.I)        # a fourth part that says what to expect (anything else is a pipe in the command)
# The harness ran the step's own command in a clean folder (stage D): what it did, and what to fix. `head`: "isn't proved yet" or "broke step 1".
RETRY_PROOF = """Step {k} of {n} {head}. The harness ran its own check in a clean folder:

Command: {command}
Result: {why}
Expected: {expected}
Output:
{output}

{step}

Look at the file as it is now, find what is wrong, fix only that. The harness runs the check again after your answer."""
IDLE_STEP = ("[Note from the harness: nothing happened in this step: no file was written and nothing was run. Do it now: make the change with write_file, write_function (Python) or edit_file, "
             "then run it with run_shell.]")
RETRY_STEP = """Step {k} of {n} isn't proved yet: no command that uses it has succeeded since the last change.

{step}

Look at the file as it is now, find what is wrong, fix only that, and run the command that proves it."""
# The same failure came back (stuck.py): the tries are cut out of the chat and the file is put back, so the model has nothing to copy. `search` is one line about what the harness
# looked up on the web about the error (empty when it didn't).
FRESH_RETRY = """{request}

The harness started this step again: its last tries failed the same way, so they were removed from the chat. {files}
What was tried: {tried}
The harness ran its own check on the last try:

Command: {command}
Result: {why}
Expected: {expected}
Output:
{output}

{search}That approach failed twice. Use a DIFFERENT approach, not the same fix."""
MAX_RETRIES = 2                # of a step, as a request of its own (a plain one, or a fresh start when the same failure came back); then the plan goes on and the last check says what is broken
FIRST_STEP = "Write only what this step needs."
LATER_STEP = "Read the files from the earlier steps first and add to them with write_function (Python) or edit_file; don't write them again."
LAST_CHECK = """All {n} steps are done. Now check the whole thing against my first request, as I would use it: run each command or feature it asks for, one after the other, in order.
Fix what fails and run it again. Then tell me in a short list which ones you ran and saw working, and which don't work."""
UNPROVED = "\nThe harness's own proofs say steps {steps} don't work yet or have no proof: look at those first."
STEPS_COME = "The harness now gives you its {n} steps one at a time. Don't start yet: answer only \"Ready.\""
# Stage H (setting plan_steps off): the whole plan is one request, as Claude Code does it; `todo` says how the list is kept.
BUILD_REQUEST = ("Build the approved plan above, all of it, in this one request. {todo} For each point: write the code (write_function for Python), run it with run_shell, "
                 "fix what fails, {mark}go on. Stuck, or the same error twice? Call harness_help.")
BUILD_STEPS = 80      # the agent's step limit for that request
MAX_STEP_CHARS = 900
MAX_PROVEN_STEP_CHARS = 1_600     # a split step: it carries the request's own words, because its programmer sees nothing else
MAX_MISSING = 12
MIN_PLAN_CHARS = 20
NOT_A_PLAN = ("[Note from the harness: that isn't a plan yet. Write it now as your answer: the goal in one line, then numbered steps (1. 2. 3. ...) that each "
              "name a file and what goes in it, and how to check it works.]")
MAX_PLAN_CHARS = 8_000
# a numbered line at the left margin: "1. Edit cart.py", "### Step 1: Edit cart.py", "**1. Edit cart.py**"
STEP = re.compile(r"^\s{0,3}(?:#{1,4}\s+)?(?:\*\*)?(?:(?:step\s+)\d{1,2}[.:)]|\d{1,2}[.)])\s+(\S.*?)\s*$", re.I)


def steps(plan: str) -> list[str]:
    """The numbered steps of a plan, one line each, cleaned for display. Lines indented under a step are its detail, not steps."""
    found = [clean(m.group(1).replace("**", "")) for line in plan.splitlines() if (m := STEP.match(line))]
    return [s for s in found if s][:MAX_ITEMS]


def step_blocks(plan: str) -> list[str]:
    """Each numbered step with the lines under it, which say what goes in it."""
    blocks: list[list[str]] = []
    for line in plan.splitlines():
        if STEP.match(line) and clean(line):
            blocks.append([line])
        elif blocks and (not line.strip() or line[:1] in " \t-*"):       # a new heading or paragraph at the margin ends the last step
            blocks[-1].append(line)
        elif blocks:
            break
    return ["\n".join(b).strip()[:MAX_STEP_CHARS] for b in blocks][:MAX_ITEMS]


def proven_steps(text: str) -> list[tuple[str, str]]:
    """The model's "file | what to add | command" lines: (one line for the todo list, the step's text). Lines of any other shape are left out."""
    out = []
    for line in text.splitlines():
        parts = [p.strip(" `*") for p in re.sub(r"^\s*(?:[-*]|\d{1,2}[.)])\s+", "", line).split("|")]
        if parts and parts[0].upper() == "FILE":               # it copied the word instead of naming the file
            parts = parts[1:]
        expected = ""
        if len(parts) == 4 and EXPECTED_FORM.match(parts[3]):
            parts, expected = parts[:3], parts[3]
        elif len(parts) > 3:
            parts = [parts[0], parts[1], " | ".join(parts[2:])]                # a pipe in the command
        if len(parts) == 3 and all(parts) and re.fullmatch(r"[\w./\\ -]+\.\w{1,5}", parts[0]):
            out.append((clean(f"{parts[0]}: {parts[1]}"), proof_text(parts[0], parts[1], parts[2], expected)))
    return out[:MAX_ITEMS]


def proof_text(file: str, add: str, proof: str, expected: str) -> str:
    """The step as the model reads it. Cut from the description when it is too long: the proof and what to expect must stay whole."""
    proof, expect = proof[:300], f"\nExpect: {expected[:150]}" if expected else ""
    room = MAX_PROVEN_STEP_CHARS - len(PROVEN_STEP.format(file=file, add="", proof=proof)) - len(expect)
    return PROVEN_STEP.format(file=file, add=add[:max(room, 40)], proof=proof) + expect


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\bpython3\b", "python", text.lower()))


def _flat(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def missing(request: str, steps: str) -> list[str]:
    """What the request names that no step carries: its command lines (`python app.py cmd`, the first 3 words) and the text it puts in quotes or
    backticks (compared by letters and digits only). In the order of the request, at most MAX_MISSING, each once."""
    words, letters, out = _norm(steps), _flat(steps), []
    for line in request.splitlines():
        line = line.strip()
        if re.match(r"python3?\s", line):
            item = " ".join(_norm(re.split(r"\s{2,}", line)[0]).split()[:3])
            out += [item] if item not in words else []
        else:
            out += [q for m in re.finditer(r'"([^"\n]{4,})"|`([^`\n]{4,})`', line) if _flat(q := m[1] or m[2]) not in letters]
    return list(dict.fromkeys(out))[:MAX_MISSING]


def looks_like_plan(answer: str) -> bool:
    return len(steps(answer)) >= 2


def plan_items(plan: str) -> list[TodoItem]:
    """The steps as a todo list: the first one in progress."""
    items = [TodoItem(s, "pending") for s in steps(plan)]
    if items:
        items[0].status = "in_progress"
    return items


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "plan"


def title_of(plan: str) -> str:
    """A name for the plan's file: its first heading, or its first line."""
    for line in plan.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line
    return "plan"


def save_plan(directory: Path, plan: str) -> Path:
    """Write an approved plan to `directory` (in the user's folder). The name starts with the time, so the newest sorts last."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now():%Y%m%d-%H%M%S}-{slug(title_of(plan))}.md"
    path.write_text(plan.rstrip() + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass                                              # Windows and some file systems: the folder's own permissions apply
    return path


def latest_plan(directory: Path) -> tuple[Path, str] | None:
    """The newest saved plan, or None."""
    files = sorted(directory.glob("*.md")) if directory.is_dir() else []
    if not files:
        return None
    return files[-1], files[-1].read_text(encoding="utf-8", errors="replace")


def age(path: Path) -> str:
    seconds = time.time() - path.stat().st_mtime
    return f"{int(seconds // 60)} min ago" if seconds < 3_600 else f"{int(seconds // 3_600)} h ago" if seconds < 86_400 else f"{int(seconds // 86_400)} days ago"


def make_plan_tools(review: Callable[[str], str], enabled: Callable[[], bool]) -> list[Tool]:
    """`exit_plan_mode(plan)`: show the plan to the user and report their answer. `review` does the asking (the session's)."""

    @tool(read_only=True, concurrency_safe=False, enabled=enabled)
    def exit_plan_mode(plan: str) -> str:
        """Give the user your plan to approve, when you have finished looking. Nothing can change until they say yes.
        Markdown: a one-line goal, numbered steps that each name the file and the change, then anything you are unsure of.

        Args:
            plan: the whole plan.
        """
        return review(plan)

    return [exit_plan_mode]
