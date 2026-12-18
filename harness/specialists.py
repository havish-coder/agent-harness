"""Stage E: a plan step that has a harness proof is built by two small specialists, each with a clean chat, instead of by the main agent.

The 4B model does one narrow job better than a long conversation of many: the Builder sees only the step and the file and sends the functions; if the harness's
proof (stage D) then fails, the Fixer sees the failure and the code as it is now and sends the repaired functions. Neither has tools: each answers with a
```python block, and the harness merges it into the file with the stage C merger and writes it through the same permission question as any other write. They
take turns, because there is room for one model on the GPU, and what they say never enters the main conversation: the main agent gets one short note per step.

Each specialist has at most 4 model calls (a reply with no block, a block that doesn't parse, a merge that was refused, a reply that looped or was cut off, a
model error: each is one call used), and the Fixer at most 2 tries per step (session.build_step).
"""
import ast
import hashlib
import re
from dataclasses import dataclass, field

from harness.messages import Message, ToolCall
from harness.plan import proof_text
from harness.proofs import FIELD, parse_proof
from harness.providers.base import ProviderError, StreamingProvider, TextDelta, ThinkingDelta
from harness.tools.merge import MergeError, merge
from harness.workspace import SEEN_MAX, FileStamp

MAX_CALLS = 4                  # model calls of one specialist for one job
MAX_FIXES = 2                  # Fixer tries for one step
TICK = 10                      # a "specialist_tick" event for every this many pieces of a streamed reply: where Esc and the page's Stop can land
WHOLE_FILE = 150               # lines: a file this short is shown to the Fixer whole, a longer one only in the parts that matter
ECHO = 600                     # characters of its last reply a specialist is shown again with the reason

BUILDER = """You write Python for one small step of a project. You see only the step and the current file.
Reply with ONE ```python block that holds the whole functions and classes that are new or change (each complete, nothing left out, no "..." for code that is the same), \
the imports they need and, when the program needs it, the `if __name__ == "__main__":` block. Don't repeat the parts of the file that don't change. \
If the file doesn't exist yet, the block is the whole file. You have no tools: don't ask to run or read anything, just send the code."""
FIXER = """You repair Python code for one step of a project. You see what the harness's check of the step found and the code as it is now.
Reply with ONE ```python block that holds the whole functions and classes you changed (each complete, nothing left out, no "..." for code that is the same), \
and any import they need. Fix only what the check shows is wrong. You have no tools: don't ask to run or read anything, just send the code."""
TESTER = """You prove one step of a project. You see only the step. Reply with ONE line, two parts split by |, that proves the step:
command | expected
The command is ONE shell command: python, then a .py file of the plan, then plain arguments (no argument starting with / or \\, none with .. ~ $ : | < >, no loops). To prove a step that needs an earlier one, \
join the commands with &&. The files a.txt, b.txt and file.txt and an empty folder remote exist when it runs.
The expected part says what it must show, in one of these forms: prints TEXT (a few words the program prints; they are not in the command), prints an id (a 40-character hex id), \
creates PATH (a file the command makes), page shows TEXT (the command starts a web page: write {port} where its port number goes). Example:
python app.py login ann secret | prints logged in"""
NO_FILE = "The file doesn't exist yet: send the whole file."
FORMAT = "Please send one ```python block with the whole functions."
FIX_REPORT = """The step {head}. The harness ran its check in a clean folder:

Command: {command}
Result: {why}
Expected: {expected}
Output:
{output}

What the step had to add: {add}

{file} as it is now{part}:
```python
{code}
```"""
TOOLS = re.compile(r"\b(edit_file|write_file|read_file)\b")


class Stop(Exception):
    """The plan can't go on: a limit was reached, or a write was refused (by the user, a rule or a hook) or had no one to ask."""


@dataclass
class Built:
    """What a specialist's accepted reply did."""
    names: set = field(default_factory=set)    # the functions and classes it sent
    wrote: bool = True                         # False: the file already said exactly that


# --- one specialist, a few calls -------------------------------------------------------------------------------------------------

def run(session, role: str, k: int, system: str, user: str, check, max_calls: int = MAX_CALLS):
    """Ask until `check(reply text) -> (result, why not)` gives a result (returned), or `max_calls` calls are used (None). Each call is a fresh chat: the
    system text, the user text and, after a failure, the last reply with the reason. Raises Stop when a limit is reached (or `check` does)."""
    messages, down = [Message.system(system), Message.user(user)], 0
    for n in range(1, max_calls + 1):
        if reason := session.limit_reason():
            session.on_event("limit", reason)
            raise Stop(reason)
        reply, failed = ask(session, messages, role, k, n)
        down += reply is None
        if down == max_calls:                                  # the model never answered: the next step would fail the same way, so the plan stops (as a model error does for the main agent)
            say(session, role, k, n, f"failed: {failed}")
            raise Stop(failed)
        if failed is None:
            result, failed = check(reply.message.content or "")
            if result is not None:
                say(session, role, k, n, "ok")
                return result
        say(session, role, k, n, f"{'failed' if n == max_calls else 'again'}: {failed.split('. ')[0][:100]}")
        messages = messages[:2] + ([Message("assistant", (reply.message.content or "")[:ECHO]), Message.user(failed)] if reply else [])
    return None


def say(session, role: str, k: int, n: int, outcome: str) -> None:
    session.on_event("specialist", (role, k, n, outcome))
    session.audit("specialist", role=role, step=k, call=n, outcome=outcome)


def ask(session, messages: list, role: str, k: int, n: int):
    """One model call, streamed when the provider can, so a reply that repeats itself is stopped (stop_reason "loop") and Esc or the page's Stop lands
    between pieces. (the reply or None, why the call failed or None). The text is never shown as the answer: only a tick goes out."""
    agent = session.agent
    try:
        with session.exclusive():
            if agent.stream and isinstance(agent.provider, StreamingProvider):
                reply, pieces = None, 0
                for item in agent.provider.stream(messages, []):
                    if isinstance(item, (TextDelta, ThinkingDelta)):
                        pieces += 1
                        if pieces % TICK == 1:
                            session.on_event("specialist_tick", (role, k, n))
                    else:
                        reply = item
                if reply is None:
                    raise ProviderError("the model's stream ended without a complete reply", retryable=True)
            else:
                reply = agent.provider.chat(messages, [])
    except ProviderError as e:
        return None, f"the model failed: {e}"
    session.side_reply(reply)
    if reply.stop_reason == "loop":
        return reply, "Your reply repeated itself. Send the code once, without repeating anything."
    if reply.stop_reason == "max_tokens":
        return reply, "Your reply was cut off. Send only the functions that change, each once."
    return reply, None


# --- reading a reply, writing it into the file -----------------------------------------------------------------------------------------

def python_block(reply: str) -> tuple[str | None, str]:
    """(the code of the LAST ```python block that parses, "") or (None, what to tell the model)."""
    from harness.session import code_blocks  # (session imports this module)
    problem = ""
    for lang, code, _ in reversed(code_blocks(reply)):
        if lang in ("python", "py") and code.strip():
            try:
                ast.parse(code)
                return code, ""
            except (SyntaxError, ValueError) as e:
                problem = problem or f"The code in your ```python block has a syntax error at line {getattr(e, 'lineno', None) or 1}: {getattr(e, 'msg', e)}. "
    return None, problem + FORMAT


def defined(code: str) -> set[str]:
    return {n.name for n in ast.parse(code).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


def for_specialist(message: str) -> str:
    """A merge or write refusal as the specialist should read it: the tools say "use edit_file" and "call write_function again", and it has no tools."""
    text = message.removeprefix("Error: ").replace("write_function", "the harness")
    return re.sub(r"\s*[^.]*" + TOOLS.pattern + r"[^.]*\.", "", text).strip() + " Send the code again, corrected."


def stamp(ws, p, data: bytes) -> None:
    """Record that the specialist read exactly these bytes (the file is then fresh for the write)."""
    st = p.stat()
    ws.reads[p] = FileStamp(st.st_mtime_ns, st.st_size, digest=hashlib.sha256(data).hexdigest(), seen=data if len(data) <= SEEN_MAX else None)


def read(session, rel: str) -> str | None:
    """The file as the specialist is shown it (and recorded as read in its own reads), or None when there is none. A file that was there before the plan
    counts as a read for the taint rule (T31); one the plan made does not."""
    p = session.ws.path(rel)
    if not p.is_file():
        return None
    data = p.read_bytes()
    stamp(session.ws, p, data)
    if rel in session.proving.existing:
        session.permissions.taint.add("file", f"{rel} (shown to the specialists)")
    text = data.decode("utf-8", errors="replace").removeprefix("\ufeff")
    return session.agent.hide_secrets(ToolCall(f"{rel}-shown", "read_file", {"path": rel}), text)      # as the main agent's reads: no key reaches the model


def write(session, role: str, k: int, n: int, rel: str, code: str) -> tuple[Built | None, str]:
    """Merge the code into the file (or make the file) through the tool and the permission question the main agent's writes go through.
    (what was done, "") or (None, the reason to send back). Raises Stop on a no."""
    agent, p = session.agent, session.ws.path(rel)
    names = defined(code)
    if p.exists():
        tool, args = agent.tools.get("write_function"), {"path": rel, "code": code}
        if bad := tool.check(**args):
            return (Built(names, False), "") if "already says exactly that" in bad else (None, for_specialist(bad))
        before = p.read_bytes().removeprefix(b"\xef\xbb\xbf").decode("utf-8").replace("\r\n", "\n")
        try:
            gone = [note for note in merge(before, code)[1] if "also handled" in note]       # the merger only warns: a specialist can't be asked to read a warning
        except MergeError as e:
            return None, for_specialist(str(e))
        if gone:
            return None, f"{'; '.join(gone)}. Send it again so that it still does everything the old one did."
    else:
        tool, args = agent.tools.get("write_file"), {"path": rel, "content": code}
    call = ToolCall(f"{role}-{k}-{n}", tool.name, args)
    session.on_event("tool_call", call)
    if not session.allow_write(call, tool):
        raise Stop(f"{tool.name} {rel}")
    result = agent.tools.invoke(tool, args)
    result += agent.post_hooks(call, result)                     # a formatter or linter hook sees the specialists' writes too
    session.on_event("tool_result", (call, result))
    return (None, for_specialist(result)) if result.startswith("Error") else (Built(names), "")


# --- the Tester ---------------------------------------------------------------------------------------------------------------------

def test(session, k: int, step: str, files: list[str]) -> str | None:
    """The Tester: a step whose proof is missing or can't be judged, as the split made it (nothing else), and a `command | expected` line back that the harness
    can run and judge. The step's text with that proof, or None when no reply was accepted (the step stays as it was)."""
    got = dict(FIELD.findall(step))
    add = (re.search(r"^Add: (.*)$", step, re.M) or [None, ""])[1]

    def check(reply: str):
        why = "Send one line: command | expected."
        for line in reply.splitlines():
            parts = [p.strip(" `*") for p in line.split("|")]
            if len(parts) == 2 and parts[0].startswith("python"):
                proof = parse_proof(got.get("File", ""), parts[0], parts[1], files)
                if proof and proof.kind:
                    return (parts[0], parts[1]), ""
                why = ("That command is not one the harness can run: python, a .py file of the plan, plain arguments, nothing else."
                       if proof is None else "That expected part is not one of the forms: prints TEXT, prints an id, creates PATH, page shows TEXT.") + " Send the line again, corrected."
        return None, why
    found = run(session, "tester", k, TESTER, step, check)
    return proof_text(got["File"], add, *found) if found else None


# --- the Builder and the Fixer -----------------------------------------------------------------------------------------------------

def writer(session, role: str, k: int, rel: str, calls: list):
    """The `check` of a specialist: take the last block that parses and write it. `calls` counts the calls (for the call's name in the audit log)."""
    def check(reply: str):
        calls.append(1)
        code, problem = python_block(reply)
        if code is None:
            return None, problem
        built, problem = write(session, role, k, len(calls), rel, code)
        return built, problem
    return check


def build(session, k: int, rel: str, step: str) -> Built | None:
    """The Builder: the step, exactly as the split made it, and the file as it is. None: no reply was accepted."""
    with session.own_reads(rel):
        current = read(session, rel)
        user = f"{step}\n\n" + (NO_FILE if current is None else f"{rel} as it is now:\n```python\n{current}\n```")
        return run(session, "builder", k, BUILDER, user, writer(session, "builder", k, rel, []))


def parts(source: str, names: set[str]) -> tuple[str, str]:
    """(the code to show, what to say about it): the whole file when it is short, else main() and the definitions whose name is in `names`."""
    lines = source.split("\n")
    if len(lines) <= WHOLE_FILE:
        return source, ""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "\n".join(lines[:WHOLE_FILE]), f" (the first {WHOLE_FILE} lines)"
    picked = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inside = {node.name} | {m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            if node.name == "main" or inside & names:
                first = min([node.lineno] + [d.lineno for d in node.decorator_list])
                picked.append("\n".join(lines[first - 1:node.end_lineno]))
    return ("\n\n".join(picked), " (only the parts that matter: main and what the check or the step names)") if picked else ("\n".join(lines[:WHOLE_FILE]), f" (the first {WHOLE_FILE} lines)")


def fix(session, k: int, rel: str, step: str, built: Built, check) -> Built | None:
    """One Fixer try: the failure the harness found, the step's Add line, and the code as it is now. None: no reply was accepted."""
    with session.own_reads(rel):
        source = read(session, rel) or ""
        add = (re.search(r"^Add: (.*)$", step, re.M) or [None, step])[1]
        report = session.failure_text(check)
        code, part = parts(source, built.names | set(re.findall(r"\w+", f"{report['output']} {report['why']} {add}")))
        user = FIX_REPORT.format(**report, add=add, file=rel, code=code.rstrip("\n"), part=part)
        found = run(session, "fixer", k, FIXER, user, writer(session, "fixer", k, rel, []))
        if found is not None:
            built.names |= found.names
        return found
