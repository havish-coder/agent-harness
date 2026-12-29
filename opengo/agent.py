"""Lessons 06-16: the agent loop. Model → tool calls → results → model ... until it answers.

This file is the heart of the harness. Everything else (tools, policy, context, UI) plugs in
around these few lines.
"""
import ast
import inspect
import json
import re
import secrets
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

from opengo.advisor import PREFIX as ADVISOR_PREFIX
from opengo.context.compact import (
    FALLBACK_BUDGET,
    KEEP_SHARE,
    MAX_FAILURES,
    MIN_GAP,
    MIN_HEAD_TOKENS,
    Compaction,
    current_request,
    files_line,
    rebuild,
    split,
    summarise,
)
from opengo.context.micro import TARGET_SHARE, MicroResult, clear_old_requests, clear_old_results
from opengo.context.rolling import Roll
from opengo.context.tokens import ContextBudget, ContextStatus, message_tokens
from opengo.hooks import Hooks
from opengo.messages import Message, Reply, ToolCall, Usage
from opengo.providers.base import (
    Provider,
    ProviderError,
    StreamingProvider,
    TextDelta,
    ThinkingDelta,
    unloop,
)
from opengo.security.permissions import CHANGES, AskForChanges, Decision, Permissions
from opengo.security.redact import is_code, redact
from opengo.security.taint import fence
from opengo.stuck import failure_signature
from opengo.tools.base import EDIT_TOOLS, Tool
from opengo.tools.registry import ToolRegistry, validate_arguments

# on_event(kind, data) lets a UI show progress without the loop knowing anything about UIs.
# See docs/reference/events.md for the full list.
EventHandler = Callable[[str, Any], None]
# approve(call, tool[, decision]) -> True to run the call, False to refuse it, or "always" to run
# it and add `decision.remember` as a session rule. Asked only when the permissions say "ask"
# (Lesson 29). An approver that accepts a `decision` argument gets the reason it is being asked.
# It may also return ("no", "why"): a refusal that tells the model why (upgrade U11).
Approver = Callable[..., bool | str | tuple[str, str]]

DENIED = ("The user denied this tool call, so it did not run. Do not try it again. "
          "Ask the user what they want to do instead.")
SAID_NO = ("The user said no earlier in this request, so nothing more that needs their yes runs until they write again. Don't look for another way. "
           "Finish now: say what you have, what you needed and why, and let them choose.")
PARENT_DENIED = ("The main agent denied this tool call, so it did not run. Do not try it again as it is: "
                 "change your work to meet the reason below, or report back why you can't.")
REASON_CHARS = 500  # of the reason a "no" carries (upgrade U11)
FILE_TOOLS = {"read_file", *EDIT_TOOLS}      # their result is the text of the one file named in `path` (grep may search a folder called `lib.js`)
MAX_NUDGES = 2    # a model that finishes with work open is sent back at most this many times per request (Lesson 44)
MAX_CONTINUES = 2  # a reply cut off by the output limit is continued at most this many times per request (upgrade U3)
CUT_NOTE = ("[Note from the harness: your reply was cut off by the output limit. "
            "Continue exactly where it stopped: no recap, no repeated text.]")
CALL_NOW = ("[Note from the harness: your reply was cut off and called no tool. Don't explain: "
            "call one tool now, e.g. write_function or edit_file with the fix.]")   # a plan step's retry (no_continue): not the story again
THOUGHT_NOTE = ("[Note from the harness: your reply was cut off by the output limit while you were still thinking. "
                "What you had worked out so far (your own reasoning, summarised):\n{summary}\n"
                "Don't think it all through again: go on from there and give your answer now.]")
MIN_THOUGHT = 500  # a cut-off reply with at least this much reasoning gets it summarised (stage G-e)
MAX_SAME_CALL = 4  # the same call with the same result this many times in one request ends it: telling the model has not helped (ADR 0068)
MAX_SAME_ERROR = 4  # the same failure this many times in a row ends the request, whatever the arguments (the model rewrites, the error stays)
SAME_ERROR_NOTE = ("[note: this is the same error as your last attempt. Your approach is not working, so do not make the same fix again: "
                   "read the file and the error again, change the approach, or make a smaller change. Stuck? Call harness_help.]")
MAX_LOOPS = 2      # a model that repeats itself is stopped and told at most this many times per request (ADR 0068)
LOOP_NOTE = ("[Note from the harness: you were writing the same thing over and over, so you were stopped. Take one small step now: read the file again, or run it, "
             "or change one function only.]")
MAX_SEARCHES = 3   # after this many web_search calls in one request, the model is told to act (upgrade U17)
SEARCH_NOTE = ("[Note from the harness: You have searched 3 times. Act on what you found, or check this machine with run_shell, "
               "instead of searching again.]")
MAX_PARALLEL = 8   # concurrency-safe calls run on up to this many threads (Lesson 14)
MAX_CALLS_PER_REPLY = 8   # a small model can put 100 calls in one reply: only the first few run
TOO_MANY = "Error: too many calls in one reply ({n}). Do at most {max} at a time; the first {max} ran."
SAME_CALL = "Same call as above; see its result."
NAME_KEYS, ARG_KEYS = ("name", "function", "tool"), ("arguments", "parameters")   # how models spell a call typed as text
NOT_WRITTEN = ("(harness: no file was written in this request: the model typed {names} as text instead of running them. "
               "Nothing it describes exists.)")
NOT_CHECKED = "(harness: {names} {verb} typed as text, not run: what the reply says about the result was not checked.)"
RECOVERED = "the model typed {name} as text: running it for real. Ignore what it said about the result"
SAVING = "the model showed the code without saving it: saving it as {name}"
NOT_SAVED = "(harness: no file was written in this request, so {names} was not saved, whatever the reply says.)"
# Where a typed call can be: a code fence, <tool_call> tags, or a line that is one JSON object (follow-up F3).
FENCED = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", re.S | re.M)
TYPED = re.compile(FENCED.pattern + r"|<tool_call>\s*(.*?)\s*</tool_call>|^[ \t]*(\{[^\n]*\})[ \t]*$", re.S | re.M)
SHELL_WORD = re.compile(r""""(?:\\.|[^"\\])*"|'[^']*'|[^\s"']+""", re.S)
SHELL_STYLE = re.compile(rf"(\w+)((?:[ \t]+(?:{SHELL_WORD.pattern}))+)[ \t]*(?:\n|$)", re.S)
SHELL_COMMANDS = {"grep"}          # a tool of ours that is also a program: ```bash grep TODO src``` is advice, not a call
CLAIM = re.compile(r"(?:\bI(?:['’]ve| have)?(?: (?:now|just|also|already|successfully))* (?:saved|created|written|wrote|updated)\b"
                   r"|\b(?:has|have) been (?:successfully )?(?:saved|created|written|updated)\b|\bsaved file\b|\bfile saved\b)"
                   r"[^\n`]*`([\w./\\ -]*\w\.[A-Za-z]\w{0,7})`", re.I)
HOOK_REFUSAL ="a hook refused it:"


def note_line(note: str) -> str:
    """A harness note as one short line for a UI: its first sentence, without the "[Note from the harness: " frame (follow-up F2)."""
    return re.split(r"\n|(?<=\.) ", note.removeprefix("[Note from the harness: ").removesuffix("]"), maxsplit=1)[0][:120].rstrip(".")
NO_APPROVER = ("Error: this tool call can change things and needs the user's approval, "
               "but approval isn't possible in this session. Use read-only tools only.")
NOT_TRUSTED = (" It was blocked because this folder isn't trusted, so what the agent read counts as untrusted content: "
               "tell the user to run /trust in this folder (or opengo --trust) if it's their own project.")


# (tools, text in the result, what to do next): only for errors that give no advice themselves
HINTS = (
    (("read_file", "list_dir", "grep", "glob"), "no file named", "list_dir the parent folder or glob for the name, then use the exact path"),
    (("read_file", "list_dir", "grep", "glob"), "no folder named", "list_dir the parent folder or glob for the name, then use the exact path"),
    (("write_function",), "your code has a syntax error", "fix that line and send the whole function again"),
    (("run_shell",), "is not recognized", "check the command name, or run it as `python -m <name>`, or use another tool"),
    (("run_shell",), "command not found", "check the command name, or run it as `python -m <name>`, or use another tool"),
    ((), "Error: unknown tool", "call one of the available tools above, by its exact name"),
    ((), "Error: invalid arguments", "call it again with every required argument, shaped as Expected shows"),
)


USAGE = re.compile(r"^\s*usage:|invalid choice", re.I | re.M)      # a program that printed its usage text didn't understand the command line


def next_hint(name: str, result: str) -> str:
    """The result, with ' Next: ...' added when it is a known error that doesn't say what to do (deterministic: same result, same hint)."""
    if name == "run_shell" and result.startswith("exit code") and "(failure)" in result and USAGE.search(result):
        return f"{result}\nNext: the program printed its usage text: check how main reads the arguments for the command you ran."
    for tools, text, hint in HINTS:
        if (not tools or name in tools) and text in result:
            return f"{result}\nNext: {hint}."
    return result


class Agent:
    def __init__(self, provider: Provider, tools: list[Tool] | ToolRegistry, system_prompt: str,
                 max_steps: int = 10, on_event: EventHandler | None = None,
                 approve: Approver | None = None, stream: bool = True,
                 permissions: Permissions | None = None, fence_untrusted: bool = False,
                 hooks: Hooks | None = None, redact_results: bool = False,
                 limit_check: Callable[[], str | None] | None = None, context: ContextBudget | None = None,
                 microcompact: bool = False, keep_recent: int = 2, auto_compact: bool = False,
                 call_notes: Callable[[ToolCall], str] | None = None,
                 finish_check: Callable[[], str | None] | None = None, carry: Callable[[], str] | None = None,
                 notices: Callable[[], list[str]] | None = None,
                 on_request: Callable[[str], str | None] | None = None, clear_old_requests: bool = False):
        self.provider = provider
        self.tools = tools if isinstance(tools, ToolRegistry) else ToolRegistry(tools)
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.on_event = on_event or (lambda kind, data: None)
        self.approve = approve      # None = deny everything that isn't read-only (fail-closed)
        self.permissions = permissions or AskForChanges()   # decides allow / ask / deny (Lesson 29)
        self._approve_takes_decision = approve is not None and _accepts(approve, "decision")
        self.stream = stream        # use the provider's stream() when it has one (Lesson 16)
        self.redact_results = redact_results     # hide secrets in tool results (Lesson 34)
        self.limit_check = limit_check           # returns why the session must stop, or None (Lesson 34)
        self.context = context      # measures the conversation against the model's window (Lesson 36)
        self.microcompact = microcompact   # clear old results when the window fills (Lesson 38) ...
        self.keep_recent = max(1, keep_recent)   # ... but not the newest this many (at least the newest one)
        self.clear_old_requests = clear_old_requests   # at each new request, clear the results of requests before the previous one
        self.auto_compact = auto_compact   # summarise the older conversation when clearing isn't enough (Lesson 39)
        self.call_notes = call_notes       # text to show beside a result: a folder's own notes (Lesson 41)
        self.summarise_thinking: Callable[[str], str] | None = None       # the session's summary of a cut-off reply's reasoning (stage G-e)
        self.help_hint: Callable[[], str] | None = None       # the playbook, added to a result when the same failure comes back (stage H)
        self.save_code: Callable[[str], list[ToolCall]] | None = None   # the write_file calls for code a reply shows but doesn't save (follow-up F4)
        self.refusal, self.shares_refusal = {"no": False}, False      # a plain "no" ends the asking for this request; sub-agents share their parent's
        self.together: Callable[[list], list] | None = None      # runs several sub-agents at the same time (the session's), and ...
        self.can_together: Callable[[], bool] = lambda: False    # ... whether it may now: a local model takes one at a time (ADR 0084)
        self.finish_check = finish_check   # says what is still open when the model tries to finish; the agent asks it to carry on (Lesson 44)
        self.on_request = on_request       # looks at a new request and may add a note to it (the todo list from numbered items, Lesson 44)
        self.notices = notices             # things that happened while the model was busy (a background task ended), said between steps (Lesson 48)
        self.carry = carry                 # state to repeat in a summary, so compaction doesn't lose it: the todo list (Lesson 44)
        self.rolling = None        # the rolling summary: digests written in the background, a rollover when they are ready (scale S4)
        self.hooks = hooks          # the user's scripts at fixed points (Lesson 33)
        self.fence_untrusted = fence_untrusted   # wrap outside content in <untrusted> tags (Lesson 31)
        self.usage = Usage()
        # Why the last run() ended: "completed", "max_steps", "max_tokens", "cancelled", "error"
        self.stop_reason: str | None = None
        self.reset()

    def reset(self):
        """Forget the conversation (the model itself never remembered anything)."""
        self.messages = [Message.system(self.system_prompt)]
        self.cleared_results = 0     # results replaced by notes in this conversation, and the tokens that gave back
        self.cleared_tokens = 0
        self.compactions = 0         # times the older conversation was replaced by a summary (Lesson 39)
        self.archive: list[Message] = []     # the messages those summaries replaced, oldest first
        self.calls_since_compact = MIN_GAP
        self.compact_failures = 0    # failures in a row; automatic compaction stops trying at MAX_FAILURES
        self.compact_error: str | None = None     # why the last compact() did nothing, when the model was the problem
        self.turn_start = 1          # where this turn's messages begin, for rolling it back after an error
        self.pending_notes: list[str] = []      # told to the model with the next request, then forgotten
        self.continues = 0           # times this request's reply was cut off by the output limit and continued (at most MAX_CONTINUES, upgrade U3)
        self.nudges = 0              # times this request was sent back to work because finish_check found something open (at most MAX_NUDGES)
        self.changes_started = False # see run()
        self.denied = False          # the user said no to a call in this request: nobody pushes the model to carry on after that
        self.searches = 0            # web_search calls in this request (upgrade U17)
        self.no_continue = False     # the session sets it during a plan step's retry: a cut-off reply with no tool call gets CALL_NOW once, then ends the request

    def run(self, user_input: str) -> str:
        """Handle one user message. May call the model and tools many times."""
        try:
            answer = self._run(user_input)
        finally:
            self.on_event("turn_end", None)      # however it ended (answer, stop, limit, error, Esc): the saved chat notes the request is over
        last = self.messages[-1] if self.messages[-1].role == "assistant" and len(self.messages) - 1 >= self.turn_start else None   # this request's reply only
        names = self.typed_calls(answer + "\n" + (last.content if last else ""))
        if names:         # the answer stays as it was (a UI compares it with what it streamed); the harness says what is false about it (follow-up F2)
            wrote = any(m.role == "tool" and m.tool_name in EDIT_TOOLS and not (m.content or "").startswith("Error")
                        for m in self.messages[self.turn_start:])
            line = (NOT_WRITTEN if {*EDIT_TOOLS, "run_shell"} & set(names) and not wrote else NOT_CHECKED
                    ).format(names=", ".join(f"{n}(...)" for n in names), verb="was" if len(names) == 1 else "were")
        else:
            files = self.unwritten(answer)
            line = NOT_SAVED.format(names=", ".join(files)) if files else None
        if line:
            self.on_event("not_run", line)
            if last:
                last.content = (last.content or "") + "\n\n" + line     # so the model sees it next turn too
        return answer

    def _run(self, user_input: str) -> str:
        if self.hooks:
            blocked, user_input = self.prompt_hooks(user_input)
            if blocked:
                self.stop_reason = "blocked"
                return blocked
        if self.pending_notes:                 # something the user did between turns that the model can't know (Lesson 43)
            notes = " ".join(self.pending_notes)
            user_input = f"[Note from the harness: {notes}]\n\n{user_input}"
            self.pending_notes.clear()
        extra = self.on_request(user_input) if self.on_request else None
        if extra:
            user_input = f"{user_input}\n\n[Note from the harness: {extra}]"
        if self.rolling:
            for roll in self.rolling.drain():
                self.on_event("rolling", roll)     # what the background job did while you were away
            self.roll_over()                   # long conversation, digests ready: start from them, not the whole history (scale S4)
        self.turn_start = len(self.messages)
        if not self.shares_refusal:
            self.refusal["no"] = False
        self.nudges, self.continues, self.denied, self.searches, self.loops = 0, 0, False, 0, 0
        parts: list[str] = []                    # the text of replies that were cut off, in order (upgrade U3)
        self.changes_started = False     # a call that changes things has begun in this request: an interruption must not forget it (upgrade B2)
        self.add(Message.user(user_input, checkpoint=secrets.token_hex(4)))
        if self.clear_old_requests:
            cleared = clear_old_requests(self.messages, self.tools.clearable_names())
            if cleared:
                self.cleared_results += len(cleared.cleared)
                self.cleared_tokens += cleared.saved
                self.on_event("microcompact", cleared)
        self.stop_reason = None
        seen: dict[str, tuple[str, int]] = {}   # call → (result, times seen), for note_repeats
        failing, in_a_row = None, 0             # the last failure's signature and how many times in a row it came (stuck.py)

        try:
            steps = 0
            while steps < self.max_steps:  # stop condition #2: never loop forever (read each time: a plan's build request raises it, stage H)
                steps += 1
                # built every step: a tool tool_search loaded, or one switched on (plan mode), is callable on the very next call (Lesson 50)
                schemas = self.tools.schemas()
                for note in (self.notices() if self.notices else []):
                    self.add(Message.user(f"[Note from the harness: {note}]"))
                    if not note.startswith(ADVISOR_PREFIX):     # the "advisor" event already showed this one
                        self.on_event("notice", note)
                why = self.limit_check() if self.limit_check else None
                if why:                       # stop condition #3: a session-wide limit (Lesson 34)
                    self.stop_reason = "limit"
                    self.on_event("limit", why)
                    return (f"(stopped: {why}. /limits shows the limits; raise one in your settings, "
                            "or /reset to start a new chat)")
                status = self.context.check(self.messages, schemas) if self.context else None
                if status and self.microcompact and status.level != "ok":
                    status = self.free_space(status, schemas)      # clear results the model has used (Lesson 38)
                # a summary answers "this doesn't fit", not "this is getting full": in a small window one big result is already 90%
                if (status and self.auto_compact and status.level == "full"
                        and self.calls_since_compact >= MIN_GAP and self.compact_failures < MAX_FAILURES and self.compact()):
                    status = self.context.check(self.messages, schemas)      # summarised: measure again (Lesson 39)
                if status and self.microcompact and status.level == "full":
                    status = self.free_space(status, schemas, last_resort=True)   # nothing else worked: clear unused results too
                if status:
                    self.on_event("context", status)
                    if status.level == "full":      # stop condition #4: never send what won't fit (Lesson 36)
                        self.stop_reason = "context_full"
                        return (f"(stopped: the conversation is about {status.estimated:,} tokens and the model's window "
                                f"leaves room for {status.limit:,}. /context shows where they go; /reset starts a new chat)")
                try:
                    reply = self.call_model(schemas)
                except ProviderError as e:        # the prompt was longer than we estimated: make room, ask once more (upgrade U2)
                    status = self.make_room(e, schemas)
                    reply = self.call_model(schemas)      # a second overflow is not caught: it ends the request
                self.calls_since_compact += 1
                if status:
                    self.context.observe(status, reply.usage.input_tokens)
                self.usage += reply.usage
                if reply.stop_reason == "loop":
                    reply.message.content = unloop(reply.message.content)      # a marker, not the loop: later turns copy what is in the history
                self.recover_call(reply.message)
                saving = self.save_shown(reply, "".join(parts))
                self.add(reply.message)
                self.on_event("model_reply", reply)

                if not reply.message.tool_calls:  # stop condition #1: no tools wanted = final answer
                    # ponytail: only a text cut-off is continued; a tool call cut off mid-JSON arrives with `_unparsed`
                    # arguments (no provider raises), the tool fails with a clear error and the model tries again
                    if reply.stop_reason == "loop":
                        self.loops += 1
                        if self.loops <= MAX_LOOPS:
                            parts.clear()
                            self.add(Message.user(LOOP_NOTE))
                            self.on_event("nudge", LOOP_NOTE)
                            continue
                        self.stop_reason = "loop"
                        return "(stopped: the model kept repeating itself. Ask for a smaller step, or /reset to start a new chat)"
                    if reply.stop_reason == "max_tokens" and self.continues < (1 if self.no_continue else MAX_CONTINUES):
                        parts.append(reply.message.content)       # carry on exactly where it stopped (upgrade U3)
                        self.continues += 1
                        if self.summarise_thinking and len(reply.thinking.strip()) >= MIN_THOUGHT:     # the reasoning is gone from the chat: say what it was
                            note = THOUGHT_NOTE.format(summary=self.summarise_thinking(reply.thinking))
                            self.add(Message.user(note + (" Call one tool now." if self.no_continue else "")))
                        else:
                            self.add(Message.user(CALL_NOW if self.no_continue else CUT_NOTE))
                        self.on_event("continue", self.continues)
                        continue
                    if reply.stop_reason == "max_tokens":
                        self.stop_reason = "max_tokens"
                        return "".join(parts) + reply.message.content + "\n\n(reply cut off: output token limit reached)"
                    note = self.open_work()
                    if note:                      # it wants to finish with items still open: say so, once or twice (Lesson 44)
                        self.nudges += 1
                        self.add(Message.user(note))
                        self.on_event("nudge", note)
                        parts.clear()                 # that answer was finished; the one after the nudge is the answer (upgrade U3)
                        continue
                    self.stop_reason = "completed"
                    return "".join(parts) + reply.message.content

                parts.clear()                         # a continued reply that ends in tool calls was a preamble, not the answer (upgrade U3)
                calls, skipped = reply.message.tool_calls, []
                run_calls, first = [], set()
                for i, c in enumerate(calls):         # every call still gets a result, so the provider's pairing stays valid
                    key = c.name + json.dumps(c.arguments, sort_keys=True, default=str)
                    if i >= MAX_CALLS_PER_REPLY:
                        skipped.append((c, TOO_MANY.format(n=len(calls), max=MAX_CALLS_PER_REPLY)))
                    elif key in first:
                        skipped.append((c, SAME_CALL))
                    else:
                        first.add(key)
                        run_calls.append(c)
                for batch in self.batches(run_calls):
                    for call in batch:
                        self.on_event("tool_call", call)
                    outcomes = self.execute_outcomes(batch)
                    for call, (result, ran) in zip(batch, outcomes, strict=True):  # in the order the model asked
                        result = next_hint(call.name, self.hide_secrets(call, result))
                        sig = failure_signature(call.name, result, lines=False) if ran and call.name != "web_search" else None   # a rewrite moves the error a line or two; a refusal or a search service that is down isn't the code failing
                        if sig:
                            failing, in_a_row = sig, in_a_row + 1 if sig == failing else 1
                        elif ran and call.name in (*EDIT_TOOLS, "run_shell"):        # only a write or a command that worked ends the run; a read between tries doesn't
                            failing, in_a_row = None, 0
                        noted = self.note_repeats(seen, call, result)
                        # note_repeats says much the same: when it spoke, ours stays quiet
                        result = f"{result}\n\n{SAME_ERROR_NOTE}" if sig and in_a_row >= 2 and noted == result else noted
                        if sig and in_a_row >= 2 and self.help_hint:
                            result += self.help_hint()
                        from_hooks = self.post_hooks(call, result) if ran else ""     # the user's own words: not fenced
                        self.on_event("tool_result", (call, result + from_hooks))
                        note = self.call_notes(call) if self.call_notes and ran and not result.startswith("Error") else ""
                        if call.name == "web_search" and ran:
                            self.searches += 1
                            if self.searches == MAX_SEARCHES:        # once per request
                                note += "\n\n" + SEARCH_NOTE
                        self.add(Message.tool_result(call, self.mark_untrusted(call, result, ran) + from_hooks + note))
                for call, text in skipped:
                    self.add(Message.tool_result(call, text))
                if any(times >= MAX_SAME_CALL for _, times in seen.values()):
                    self.stop_reason = "stuck"
                    return f"(stopped: the model made the same call {MAX_SAME_CALL} times and got the same result each time)"
                if in_a_row >= MAX_SAME_ERROR:
                    self.stop_reason = "stuck"
                    return f"(stopped: the model got the same error {MAX_SAME_ERROR} times in a row, whatever it changed)"
                if saving:                            # the harness wrote the files: nothing is left for the model to say, unless it was to run them
                    note = self.open_work()
                    if note:
                        self.nudges += 1
                        self.add(Message.user(note))
                        self.on_event("nudge", note)
                        continue
                    results = [(c.arguments["path"], next(m.content for m in reversed(self.messages) if m.tool_call_id == c.id).split("\n")[0]) for c in calls]
                    answer = "\n".join(r if r.startswith(("Created", "Overwrote")) else f"`{path}` was not saved: {r}" for path, r in results)
                    self.add(Message("assistant", answer))
                    self.stop_reason = "completed"
                    return answer

            self.stop_reason = "max_steps"
            return f"(stopped: reached the limit of {self.max_steps} steps without a final answer)"
        except BaseException as e:
            # Error or Ctrl+C mid-turn. Nothing changed: roll the turn back so the history stays consistent
            # (no assistant tool_calls left without their results). Something may have: keep what happened,
            # answer the open calls, and say so (upgrade B2).
            self.stop_reason = "cancelled" if isinstance(e, KeyboardInterrupt) else "error"
            if self.changes_started:
                why = "interrupted by the user" if isinstance(e, KeyboardInterrupt) else f"the request failed ({type(e).__name__})"
                n = self.close_open_calls(why)
                self.add(Message.user("[Note from the harness: the last request was stopped part-way. Some tool calls had already run, "
                                      "so files may be changed: the results above say which calls finished.]"))
                self.on_event("interrupted", n)
            else:
                del self.messages[self.turn_start:]
                self.on_event("rolled_back", len(self.messages) - 1)    # a saved chat undoes the same messages (Lesson 40)
            raise

    def recover_call(self, message: Message) -> None:
        """A small model sometimes types its call as text: as JSON, as Python, or like a shell command (follow-up F3). Make the first one that
        reads as a valid call to a visible tool a real one: it goes through prepare/permissions like any other. What the reply said after it
        was a guess about the result, so it leaves the conversation: left in, the model copies it in its next reply."""
        if message.tool_calls:
            return
        text = message.content or ""
        for start, body in [(0, text.strip()), *((m.start(), m[1] or m[2] or m[3] or "") for m in TYPED.finditer(text))]:
            call = self.read_call(body)
            if call and (call.name != "run_shell" or body == text.strip()):      # a command inside a reply may be a quote from a page: never run
                message.tool_calls, message.content = [call], text[:start].rstrip()
                self.on_event("recovered_call", call)
                return

    def save_shown(self, reply: Reply, before: str) -> bool:
        """The reply shows the code of a file that was asked for, and no call: make the write_file calls it should have made (follow-up F4).
        Asking a small model to do it doesn't work: it pastes the file again and says "saved". `before`: the earlier parts of a cut-off reply."""
        if self.save_code is None or reply.message.tool_calls or self.denied or reply.stop_reason in ("max_tokens", "loop"):
            return False
        calls = self.save_code(before + (reply.message.content or ""))
        if calls:
            reply.message.tool_calls = calls
            reply.message.content = "" if before else reply.message.content.split("```")[0].rstrip()      # the code is in the call: once is enough
            for call in calls:
                self.on_event("saving_code", call)
        return bool(calls)

    def read_call(self, body: str) -> ToolCall | None:
        """The tool call this text spells, or None: {"name": ..., "arguments": {...}}, name("a", key="b"), or name a "b"."""
        body = body.strip()
        name, args, values = None, {}, []
        try:
            if body.startswith("{"):
                data = json.loads(body)
                names, keys = [k for k in NAME_KEYS if k in data], [k for k in ARG_KEYS if k in data]
                if len(names) == 1 and len(keys) <= 1 and not data.keys() - {*NAME_KEYS, *ARG_KEYS}:
                    name, args = data[names[0]], data[keys[0]] if keys else {}
            elif re.match(r"\w+\(", body):
                node = ast.parse(body).body[0]
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name):
                    name, values = node.value.func.id, [ast.literal_eval(v) for v in node.value.args]
                    args = {k.arg: ast.literal_eval(k.value) for k in node.value.keywords}
            else:
                line = SHELL_STYLE.match(body)
                if line and line[1] not in SHELL_COMMANDS:     # json.loads decodes \n and \" without touching other characters
                    name, values = line[1], [json.loads(w, strict=False) if w[0] == '"' else w.strip("'") for w in SHELL_WORD.findall(line[2])]
        except (ValueError, SyntaxError, IndexError):
            return None
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None or not self.tools.shown(tool) or not isinstance(args, dict) or len(values) > len(tool.parameters["properties"]):
            return None
        args = dict(zip(tool.parameters["properties"], values, strict=False)) | args          # the arguments without a name, in the tool's order
        # a JSON call says which tool it means, so a wrong argument comes back as an error the model can read; the other two may just be code
        if not body.startswith("{") and validate_arguments(args, tool.parameters):
            return None
        return ToolCall("call_" + secrets.token_hex(4), tool.name, args)

    def typed_calls(self, text: str) -> list[str]:
        """Visible tools this text calls as typed code: `name("...")` or `name(path=...)` at a line start (follow-up F2), or `name something` in a
        code fence (F3). A `def name(` line or a `.name(` method call doesn't match, so a reply that explains code isn't taken for a call."""
        shown = [t.name for t in self.tools if self.tools.shown(t)]
        if not shown:
            return []
        names, text = "|".join(map(re.escape, shown)), text or ""
        found = [m[1] for m in re.finditer(rf"^[ \t]*({names})\([ \t]*([\"']|\w+=)", text, re.M)]
        for fence_ in FENCED.finditer(text):
            found += [n for n in re.findall(rf"^[ \t]*({names})[ \t]+[\w.\"'/~-]", fence_[1], re.M) if n not in SHELL_COMMANDS]
        return list(dict.fromkeys(found))

    def unwritten(self, text: str) -> list[str]:
        """Files this text says were saved although nothing was changed in this request (follow-up F3). Believed: a file written earlier in this chat.
        ponytail: only names in backticks count, and "I updated `a.py`" passes if a.py was written earlier; compare file stamps if that bites."""
        readers = {t.name for t in self.tools if t.read_only is True and t.name != "delegate"}
        done = {m.tool_call_id: m.tool_name for m in self.messages if m.role == "tool" and not (m.content or "").startswith(("Error", "The user denied", "The main agent denied"))}
        now = {m.tool_call_id for m in self.messages[self.turn_start:] if m.role == "tool"}
        if any(i in now and name not in readers for i, name in done.items()):
            return []
        wrote = {str(c.arguments.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1] for m in self.messages for c in m.tool_calls
                 if c.id in done and c.name in EDIT_TOOLS}
        return [n for n in dict.fromkeys(CLAIM.findall(text or "")) if n.replace("\\", "/").rsplit("/", 1)[-1] not in wrote]

    def close_open_calls(self, why: str) -> int:
        """Answer every call of this turn's last tool-calling message that has no result yet, so the history stays valid. Returns how many."""
        last = max((i for i in range(self.turn_start, len(self.messages)) if self.messages[i].role == "assistant" and self.messages[i].tool_calls),
                   default=None)
        if last is None:
            return 0
        answered = {m.tool_call_id for m in self.messages[last + 1:] if m.role == "tool"}
        open_calls = [c for c in self.messages[last].tool_calls if c.id not in answered]
        for c in open_calls:
            self.add(Message.tool_result(c, f"Error: {why} before this call's result came back. "
                                            "It may or may not have run: check the files before you assume either way."))
        return len(open_calls)

    def add(self, message: Message) -> None:
        """Add to the conversation, and tell whoever is saving it (Lesson 40)."""
        self.messages.append(message)
        self.on_event("message", message)

    def open_work(self) -> str | None:
        """What to tell a model that is about to finish, or None: nothing is open, it was told twice already, or the user refused something."""
        if self.finish_check is None or self.denied or self.nudges >= MAX_NUDGES:
            return None
        return self.finish_check()

    def acts(self, call: ToolCall) -> bool:
        """Does this call change something? A model that has made one has used what it read before (Lesson 39)."""
        tool = self.tools.get(call.name)
        return tool is not None and not tool.is_read_only(call.arguments)

    def free_space(self, status: ContextStatus, schemas: list[dict], last_resort: bool = False) -> ContextStatus:
        """The window is filling: replace old results of clearable tools with notes, oldest first, down to half
        the limit (so this doesn't run again on the very next call). If the conversation still doesn't fit, go on
        keeping only the newest result: in a small window "keep the last two" can be the whole window.

        Only results the model has *used* are cleared (it wrote something, or made a call that changes things, after
        reading them): what a model has only read, and gone on reading, exists nowhere else, and a summary can keep it.
        `last_resort` clears the unused ones too, when nothing else made room. Returns the status afterwards."""
        total = MicroResult()
        for keep in sorted({self.keep_recent, 1}, reverse=True):
            total.cleared += clear_old_results(self.messages, self.tools.clearable_names(), keep,
                                               need=self.context.to_free(status, TARGET_SHARE),
                                               is_action=None if last_resort else self.acts).cleared
            status = self.context.check(self.messages, schemas)
            if status.level != "full":
                break
        if total:
            self.cleared_results += len(total.cleared)
            self.cleared_tokens += total.saved
            self.on_event("microcompact", total)
        return status

    def make_room(self, error: ProviderError, schemas: list[dict]) -> ContextStatus:
        """The provider said the prompt is too long (upgrade U2): our estimate was low. Estimate higher from now on, clear
        and/or summarise, and return the new status. Raises `error` when this can't help: not an overflow, nothing allowed
        to free space, or nothing got smaller."""
        if not (error.overflow and self.context and (self.auto_compact or self.microcompact)):
            raise error
        before = sum(message_tokens(m) for m in self.messages)
        self.context.observe_overflow()
        self.on_event("overflow_retry", str(error))
        status = self.context.check(self.messages, schemas)
        if self.microcompact:
            status = self.free_space(status, schemas, last_resort=True)
        if self.auto_compact and self.compact_failures < MAX_FAILURES:
            self.compact()
        if sum(message_tokens(m) for m in self.messages) >= before:
            raise error
        return self.context.check(self.messages, schemas)

    def compact(self, focus: str | None = None) -> Compaction | None:
        """Replace all but the newest messages with a model-written summary (Lesson 39). Returns what was done, or None
        when there was nothing worth summarising or the model couldn't write a summary: the conversation is then unchanged."""
        self.compact_error = None
        limit = self.context.limit if self.context else FALLBACK_BUDGET
        head, tail = split(self.messages, int(limit * KEEP_SHARE))
        if sum(message_tokens(m) for m in head) < MIN_HEAD_TOKENS:
            return None
        self.on_event("compacting", len(head))
        try:
            summary, reply, why = summarise(self.provider, head, limit, focus, self.context.reserve if self.context else 0)
        except ProviderError as e:
            self.compact_failures += 1
            self.compact_error = str(e)
            self.on_event("compact_failed", self.compact_error)
            return None
        self.usage += reply.usage
        self.on_event("model_reply", reply)          # it was a model call: costs and limits count it
        if not summary:
            self.compact_failures += 1
            self.compact_error = "the model wrote an empty summary"
            self.on_event("compact_failed", self.compact_error)
            return None
        self.compact_failures = 0
        return self.replace_head(head, tail, summary, current_request(head, tail), reply.stop_reason == "max_tokens", why)

    def roll_over(self) -> Compaction | None:
        """The rolling summary is ready (scale S4): replace everything before the last exchange by the digests, without a model call.
        Returns what was done, or None when the conversation isn't long enough or the digests don't reach the last exchange yet."""
        cut = self.rolling.ready()
        if cut is None:
            return None
        done = self.replace_head(self.messages[1:cut], self.messages[cut:], self.rolling.text(), None)
        self.on_event("rolling", Roll("rolled", done.after, self.rolling.tokens(), self.rolling.cap()))
        return done

    def replace_head(self, head: list[Message], tail: list[Message], summary: str, request: str | None, cut: bool = False, why: str = "") -> Compaction:
        """Put `summary` in place of `head` (what compact() and roll_over() share): rebuild, bookkeeping, and the `compact` event."""
        taint = getattr(self.permissions, "taint", None)
        untrusted = bool(self.fence_untrusted and taint is not None and taint.active)
        before = sum(message_tokens(m) for m in self.messages)
        start = len(self.messages) - len(tail)
        rebuilt = rebuild(self.messages[0], summary, request, tail, untrusted, self.carry() if self.carry else "", files_line(head))
        # the kept messages now start at index 2 (after the system prompt and the summary); a turn that began in the
        # summarised part is rolled back to just after the summary
        self.turn_start = 2 + self.turn_start - start if self.turn_start >= start else 2
        self.messages[:] = rebuilt
        self.archive.extend(head)
        self.compactions += 1
        self.calls_since_compact = 0
        if self.rolling:
            self.rolling.reset(rebuilt[1], summary)      # the digests are used up; what they said lives on in the summary
        done = Compaction(summary, len(head), before, sum(message_tokens(m) for m in rebuilt), head, untrusted, cut, bool(why), why)
        self.on_event("compact", done)
        return done

    def call_model(self, schemas: list[dict]) -> Reply:
        """One model call. Streams text out as events when the provider can (Lesson 16)."""
        self.on_event("model_call", len(self.messages))
        if not (self.stream and isinstance(self.provider, StreamingProvider)):
            return self.provider.chat(self.messages, schemas)
        reply, thought = None, []
        for item in self.provider.stream(self.messages, schemas):
            if isinstance(item, TextDelta):
                self.on_event("text_delta", item.text)
            elif isinstance(item, ThinkingDelta):
                self.on_event("thinking_delta", item.text)
                thought.append(item.text)
            else:
                reply = item
        if reply is None:
            raise ProviderError("the model's stream ended without a complete reply", retryable=True)
        reply.thinking = "".join(thought)       # ponytail: only this path keeps it (subagents and side calls don't); the summary is for the main chat
        return reply

    @staticmethod
    def note_repeats(seen: dict, call: ToolCall, result: str) -> str:
        """Small models can loop on a failing call. Tell them when a call repeats exactly (Lesson 15)."""
        key = call.name + json.dumps(call.arguments, sort_keys=True, default=str)
        previous, times = seen.get(key, (None, 0))
        if previous == result:
            seen[key] = (result, times + 1)
            if times + 1 >= 3:                   # one more and the request ends: say so (ADR 0068)
                return (f"{result}\n\n[note: you have made exactly this call {times + 1} times with the same result: the next identical call ends this request. "
                        "Do something different: other arguments, read the file again, a different tool, or a different approach.]")
            return (f"{result}\n\n[note: you have made exactly this call {times + 1} times in this task "
                    "and got the same result each time. Repeating it will not help: change the "
                    "arguments, check paths and folders, or try a different approach.]")
        seen[key] = (result, 1)
        return result

    def batches(self, calls: list[ToolCall]) -> list[list[ToolCall]]:
        """Group calls: consecutive concurrency-safe calls share a batch; any other call runs alone.

        Order is kept, so a write between two reads still happens after the first read and
        before the second (the model may depend on that).
        """
        groups: list[tuple[bool | str, list[ToolCall]]] = []   # (all safe?, calls); "agents": sub-agents that may work side by side
        for call in calls:
            tool = self.tools.get(call.name)
            safe = tool is not None and tool.is_concurrency_safe(call.arguments)
            if call.name == "delegate" and tool is not None and self.can_together():
                safe = "agents"
            if safe and groups and groups[-1][0] == safe:
                groups[-1][1].append(call)       # join the running batch of safe calls
            else:
                groups.append((safe, [call]))    # start a new batch (an unsafe call is always alone)
        return [batch for _, batch in groups]

    def hide_secrets(self, call: ToolCall, result: str) -> str:
        """Replace secrets in a tool result before anyone, the model included, reads it (Lesson 34)."""
        if not self.redact_results:
            return result
        found = redact(result, call.name in FILE_TOOLS and is_code(call.arguments.get("path")))
        if found.count:
            self.on_event("redacted", (call, found.found))
        return found.text

    def mark_untrusted(self, call: ToolCall, result: str, ran: bool) -> str:
        """What the model reads for this result (Lesson 31). Text that carries content someone else
        may have written is remembered as a taint source and, when fencing is on, wrapped in
        <untrusted> tags. Refusals and errors are the harness's own words and stay as they are."""
        tool = self.tools.get(call.name)
        if not (ran and tool and tool.content_kind) or result.startswith("Error"):
            return result
        source = f"{call.name} {_subject_text(call, tool)}".strip()
        taint = getattr(self.permissions, "taint", None)
        if taint is not None:
            taint.add(tool.content_kind, source)
        return fence(result, source) if self.fence_untrusted else result

    def execute_batch(self, batch: list[ToolCall]) -> list[str]:
        """Run one batch; the results are texts, in the order of `batch`."""
        return [text for text, _ in self.execute_outcomes(batch)]

    def execute_outcomes(self, batch: list[ToolCall]) -> list[tuple[str, bool]]:
        """(text, whether the tool actually ran) for each call. Every call is checked and decided on
        this thread first, so events and questions to the user never come from a worker thread; then
        the allowed calls run: one directly, several safe ones on threads."""
        prepared = [self.prepare(call) for call in batch]
        results = [text for _, text in prepared]
        runnable = [(i, tool, call) for i, ((tool, _), call) in enumerate(zip(prepared, batch, strict=True)) if tool]
        if any(self.acts(call) for _, _, call in runnable):
            self.changes_started = True      # before they run: an interruption mid-call may already have left its effects (upgrade B2)
        if len(runnable) == 1:
            i, tool, call = runnable[0]
            results[i] = self.tools.invoke(tool, call.arguments)
        elif runnable and runnable[0][1].name == "delegate":
            for (i, _, _), text in zip(runnable, self.together([partial(self.tools.invoke, tool, call.arguments) for _, tool, call in runnable]), strict=True):
                results[i] = text
        elif runnable:
            with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(runnable))) as pool:
                done = pool.map(lambda r: self.tools.invoke(r[1], r[2].arguments), runnable)
                for (i, _, _), text in zip(runnable, done, strict=True):
                    results[i] = text
        ran = {i for i, _, _ in runnable}
        return [(text, i in ran) for i, text in enumerate(results)]

    def execute(self, call: ToolCall) -> str:
        """Run one tool call. Every failure becomes text for the model, never a crash."""
        return self.execute_batch([call])[0]

    def prepare(self, call: ToolCall) -> tuple[Tool | None, str | None]:
        """(tool, None) when the call may run, or (None, text for the model) when it may not:
        unknown tool, bad arguments, the tool's own check, the permissions, the user's answer."""
        tool, error = self.tools.resolve(call)
        if error:
            return None, error
        if tool.check:
            try:
                error = tool.check(**call.arguments)
            except Exception as e:
                error = f"Error: {type(e).__name__}: {e}"
            if error:
                return None, error
        decision = self.permissions.decide(call, tool)
        if self.hooks and decision.action != "deny":
            decision = self.apply_hooks(call, tool, decision)
        self.on_event("permission", (call, decision))
        if decision.action == "deny":
            self.on_event("tool_refused", (call, decision.reason))
            if decision.reason.startswith(HOOK_REFUSAL):    # the user's own script explained itself: follow it
                return None, (f"Error: {decision.reason}. Do what that says; if it offers no alternative, "
                              "don't try another way: tell the user.")
            return None, (f"Error: not allowed: {decision.reason}. Don't try this again another way; "
                          "if it's needed, ask the user.")
        if decision.action == "ask" and self.refusal["no"]:
            self.on_event("tool_refused", (call, "you said no earlier in this request"))
            return None, SAID_NO
        if decision.action == "ask":
            answer = self.ask_user(call, tool, decision)
            if answer is None:
                taint = getattr(self.permissions, "taint", None)       # a test's stand-in permissions may have none
                tainted = taint is not None and not taint.trusted and decision.reason == taint.reason()
                return None, NO_APPROVER + (NOT_TRUSTED if tainted else "")
            if isinstance(answer, tuple) and answer[0] == "no":     # a tuple is truthy: unpack before `not answer` (upgrade U11)
                reason = str(answer[1]).strip()[:REASON_CHARS] if len(answer) > 1 else ""
                self.denied = True
                self.on_event("tool_denied", call)
                who = answer[2] if len(answer) > 2 else "user"     # a parent's review says "main agent" (`subagent_approval`)
                return None, (DENIED if who == "user" else PARENT_DENIED) + (f" The {who} said: {reason}" if reason else "")
            if not answer:
                self.denied = self.refusal["no"] = True
                self.on_event("tool_denied", call)
                return None, DENIED
            self.on_event("tool_approved", (call, answer))
            if answer == "always" and decision.remember:
                self.permissions.remember(decision.remember)
        return tool, None

    # --- hooks (Lesson 33): they may tighten a decision, and loosen only a routine question ---------
    def apply_hooks(self, call: ToolCall, tool: Tool, decision: Decision) -> Decision:
        result = self.hooks.pre_tool(call, tool)
        if not (result.decision or result.failed or result.context):
            return decision
        self.on_event("hook", ("pre_tool_use", call, result))
        if result.context:
            decision.notes = [*decision.notes, f"hook: {result.context}"]
        if result.failed:
            decision.notes = [*decision.notes, f"a hook failed: {result.failed}"]
        tainted = getattr(getattr(self.permissions, "taint", None), "active", False)
        said = result.reason or "no reason given"
        if result.decision == "deny":
            return Decision("deny", f"{HOOK_REFUSAL} {said}")
        if decision.action == "allow" and (result.decision == "ask" or result.failed):
            why = f"a hook asks first: {said}" if result.decision == "ask" else "a hook failed, so it can't confirm this call"
            return Decision("ask", why, None, decision.notes)
        if result.decision == "ask" and decision.reason == CHANGES:
            decision.reason = f"a hook asks first: {said}"
        if result.decision == "allow" and decision.action == "ask" and decision.reason == CHANGES and not tainted:
            return Decision("allow", "allowed by a hook")
        return decision

    def post_hooks(self, call: ToolCall, result: str) -> str:
        """Text the post_tool_use hooks want the model to see, to append to the result ("" for none)."""
        tool = self.tools.get(call.name)
        if tool is None:
            return ""
        outcome = self.hooks.post_tool(call, tool, result) if self.hooks else None
        if outcome is None or not (outcome.context or outcome.failed):
            return ""
        self.on_event("hook", ("post_tool_use", call, outcome))
        return f"\n\n[hook] {outcome.context}" if outcome.context else ""

    def prompt_hooks(self, text: str) -> tuple[str | None, str]:
        """(a reason to stop, the message to send): user_prompt_submit hooks may block it or add context."""
        outcome = self.hooks.user_prompt(text)
        if outcome.decision or outcome.failed or outcome.context:
            self.on_event("hook", ("user_prompt_submit", None, outcome))
        if outcome.decision == "deny":
            return f"(blocked by a hook: {outcome.reason or 'no reason given'})", text
        return None, text + (f"\n\n[from a hook]\n{outcome.context}" if outcome.context else "")

    def ask_user(self, call: ToolCall, tool: Tool, decision: Decision) -> bool | str | None:
        """The approver's answer, or None when there is no one to ask."""
        if self.approve is None:
            return None
        if self._approve_takes_decision:
            return self.approve(call, tool, decision=decision)
        return self.approve(call, tool)


def _subject_text(call: ToolCall, tool: Tool) -> str:
    """A short label for what a call touched: its path, command or url."""
    value = call.arguments.get(tool.subject) if tool.subject else None
    text = " ".join(str(value).split()) if value is not None else ""
    return text if len(text) <= 60 else text[:57] + "..."


def _accepts(fn: Callable, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
