"""Lessons 24-25: one running session: settings, workspace, provider, agent, costs, style and the UI.

Interfaces (the terminal now, the web server later) build a Session and talk to it; commands
receive it so they can act on the running app (switch the model, show costs, reset).
"""
import ast
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from opengo import config, specialists
from opengo.advisor import PREFIX as ADVISOR_PREFIX
from opengo.advisor import Advisor, review_messages
from opengo.advisor import parse as parse_advice
from opengo.agent import CUT_NOTE, USAGE, Agent, _accepts
from opengo.agents import (
    MAX_REPORT_CHARS,
    MAX_TASK_CHARS,
    REVIEW_SYSTEM,
    AgentDef,
    describe,
    load_agents,
    make_agent_tools,
    parse_verdict,
    review_prompt,
)
from opengo.ask import (
    ASK_RULE,
    MAX_QUESTIONS,
    NO_ANSWER,
    NO_ONE,
    TOO_MANY,
    clean_options,
    clean_question,
    make_ask_tools,
)
from opengo.audit import AuditLog
from opengo.automemory import AutoMemory, Note, index_text, make_memory_tools
from opengo.chats import Chat, ChatInfo, ChatStore, Replay, incomplete_tail, replay, title_from
from opengo.config import ConfigError, Settings, write_local_setting
from opengo.context.prompt import (
    CHARS_PER_TOKEN,
    PROMPT_SHARE,
    PROMPT_SHARE_SMALL,
    SMALL_JOURNAL_CHARS,
    SMALL_MEMORY_CHARS,
    SMALL_NOTES_CHARS,
    SMALL_SKILLS_CHARS,
    Assembly,
    Section,
    assemble,
    cap_chars,
    choose_profile,
    environment_text,
)
from opengo.context.rolling import Rolling
from opengo.context.tokens import ContextBudget, estimate_tokens
from opengo.context.windows import (
    LOCAL_HOSTS,
    full_name,
    kv_cache_type,
    name_note,
    planning_budget,
    resolve_window,
    scale,
)
from opengo.environment import probe
from opengo.filehistory import FileHistory, clean_name, listing, outcome_text, plan_text
from opengo.fixproof import FixProof, without_fix
from opengo.hooks import Hooks, from_entries
from opengo.ignore import Ignore
from opengo.journal import Journal, JournalFile, make_journal_tools
from opengo.journal import section_text as journal_section
from opengo.journal import update as update_journal
from opengo.limits import Limits
from opengo.mcp import LazyServer, Server, cache_file, connect, load_cache, make_tools, save_cache
from opengo.memory import MIN_FILE_TOKENS, MemoryFile, load_memory, nested_files, note_text, section_text
from opengo.messages import Message, ToolCall
from opengo.parallel import SideBySide
from opengo.plan import (
    BUILD_REQUEST,
    BUILD_STEPS,
    CHOICES,
    FIRST_STEP,
    FRESH_RETRY,
    IDLE_STEP,
    IMPLEMENT,
    LAST_CHECK,
    LATER_STEP,
    MAX_PLAN_CHARS,
    MAX_RETRIES,
    MIN_PLAN_CHARS,
    NOT_A_PLAN,
    PLAN_RULE,
    RESPLIT,
    RETRY_PROOF,
    RETRY_STEP,
    SPLIT_REQUEST,
    STEP_REQUEST,
    STEPS_COME,
    UNPROVED,
    age,
    latest_plan,
    looks_like_plan,
    make_plan_tools,
    missing,
    plan_items,
    proven_steps,
    save_plan,
    step_blocks,
)
from opengo.proofs import (
    FIELD,
    Bench,
    Check,
    Declined,
    Proving,
    parses,
    plan_files,
    read_step,
    snapshot,
    steps_text,
    usable,
)
from opengo.providers.base import ProviderError
from opengo.providers.engine import ENGINE, EngineProvider
from opengo.providers.factory import DEFAULT_MODELS, PROVIDERS, is_remote, key_host, make_provider
from opengo.providers.retry import RetryingProvider
from opengo.security.permissions import CHANGES, MODES, Permissions, Rule, protected_reason
from opengo.security.redact import redact
from opengo.security.sandbox import detect as detect_sandbox
from opengo.security.sandbox import hint as sandbox_hint
from opengo.security.taint import SYSTEM_RULE, fence, unfenced
from opengo.security.trust import is_trusted
from opengo.skills import listing_text, load_skills, make_skill_tools
from opengo.stuck import failure_signature, normalise, search_query
from opengo.styles import BUILTIN, Style
from opengo.tasks import TaskManager
from opengo.todo import TodoItem, TodoList, from_messages, make_todo_tools, nudge_text, numbered_items
from opengo.tools import default_tools
from opengo.tools.base import EDIT_TOOLS, set_scale
from opengo.tools.edit import digest, unified_diff
from opengo.tools.fs import workspace_snapshot
from opengo.tools.merge import MergeError, merge
from opengo.tools.recovery import HELP_MARK, Undo, make_recovery_tools, playbook
from opengo.tools.recovery import NAMES as RECOVERY_TOOLS
from opengo.tools.registry import RESULTS_DIR, ToolRegistry, sweep_results
from opengo.tools.shell import DEFAULT_TIMEOUT, OUTPUT_BUDGET, clip, detect_shell, run_command
from opengo.toolsearch import TOOL_SHARE, catalog_text, make_search_tool, schema_tokens
from opengo.usage import CostTracker, format_cost
from opengo.workspace import IGNORED_DIRS, SEEN_MAX, Workspace

# Short and direct works best for small models (see course/07-first-tools-and-repl.md).
ROLE = """You are a coding agent for any task in any programming language: write new code and files, fix, explain, run commands.
The workspace is where you work, not a limit on what you may do: a file that doesn't exist yet is one to create.
Paths are relative to the workspace root. Be concise."""
# The coding loop (upgrade U17). Measured on qwen3:4b-instruct: it pasted 14K chars of code instead of write_file, made 6 web searches for
# a model that `ollama list` shows, and rarely ran code. A numbered loop beats one rule per feature; lines for tools that are off are left out.
HOW = """How you work:
1. Look: {look} For facts about this machine (installed programs, models, versions) run a command (`ollama list`, `python --version`). Use web_search only for what isn't on this machine or in the project, or when asked.
2. Do: create files with write_file; change them with edit_file, or write_function in Python. Never paste a whole file into your answer.
3. Check: run it with run_shell. If it fails, read the error, fix it, and run again, up to 3 tries. Slow things (servers, windows, over a minute): run_shell with background=true, then keep going."""
REPORT = "4. Report: briefly what you did, the file paths, and the result."
# The last word of the system prompt, after the workspace listing, so it is what the model read most recently.
LAST_WORD = "The user's next message is your task. It can be about anything, in any language: do it."
# The first two lines and LAST_WORD, Lesson 58: a 4B model with a journal about a Python project in its prompt refused a C++ trie as
# "unrelated to the current project". Six off-topic requests, 3 runs each: 9 of 18 refused before, 0 of 18 after (scripts/generic_lab.py).
SUMMARY_PROMPT = ("A model was working on the task below and was cut off while still thinking. From its reasoning, write at most 8 short lines: "
                  "what it decided, facts it found, and what it was about to do next. Leave out anything not about the task. Add nothing of your own.")
REFUSALS_KEPT = 10                     # /why remembers this many refused calls
REFUSAL_ARG_CHARS = 60                 # how much of a refused call's first argument /why shows
BTW_NOTE = "[Note from the harness: this is a side question. Answer it briefly from what you already know; it does not change the task.]"
WORKSPACE_HEADER = "Workspace files (snapshot at session start; may have changed since):"
SNAPSHOT_TOKENS = 180         # the prompt's own listing: top level, and one level of folders as counts (upgrade U17)
# Said only when old results may be cleared (Lesson 38): what a note means, and the one thing the model can do about it.
CLEARING_RULE = ("When the window fills, old tool results are replaced by a note starting '[cleared to save space'. "
                 "Before you move on from a result you will need later, write what you need from it in your reply.")
# A small model typed `write_file("a.html", "...")` in its prose and then said the file existed (follow-up F2).
TYPED_NUDGE = ("[Note from the harness: you typed {names} as text. Text in your reply runs nothing: no file was created and nothing was listed. "
               "Make a real tool call instead.]")
CLAIM_NUDGE = ("[Note from the harness: no file was written: you said {names} was saved, but you made no tool call. "
               "Call write_file now with the full content, or tell the user it isn't saved.]")
EDIT_NUDGE = ("[Note from the harness: you showed the code but {name} is unchanged. Read it with read_file, change it with write_function (Python) or edit_file, "
              "and if you were asked to run it, run it with run_shell. Stuck? Call harness_help.]")
FAIL_NUDGE = ("[Note from the harness: The last command failed ({status}). Read the error, fix it with write_function (Python) or edit_file, and run it again "
              "- or say why it can't be fixed. Stuck? Call harness_help.]")
VERIFY_NUDGE = ("[Note from the harness: You changed files but didn't run them. Run it with run_shell to check before you answer.]")
STILL_FAILS = ("[Note from the harness: I ran `{command}` again after your last change, and it still fails:\n{output}\n"
               "Fix the code, not the test, and run it again.]")
RUN_AGAIN = "[Note from the harness: `{command}` failed before your change and hasn't been run since. Run it again with run_shell before you answer.]"
PROOF_TIMEOUT = 120              # seconds for a test command the harness runs again
COPY_TIMEOUT = 30                # and for each of its two runs in a copy of the project
VERIFY_ASK = re.compile(r"\b(run|fix|test|check)\b", re.I)
# A request to make something: any create/build/make/implement/write/generate, whatever the noun; not a question about code that exists.
FILE_ASK = re.compile(r"\b(make|create|build|generate|implement|write|save)\b", re.I)
CHANGE_ASK = re.compile(r"\b(fix|repair|debug|change|edit|update|modify|improve|refactor|rewrite|add)\b", re.I)      # about a file that is already there
# Nothing may be changed ("don't change any file"), which is not "fix it, but don't change the tests" or "... anything else"; and a request for a report only.
KEEP_ASK = re.compile(r"\b(?:don.?t|do not|without|never)\s+(?:chang|edit|modify|touch|fix)\w*\s+(?:anything|(?:any|the|my)\s+(?:files?|code)|it|them)\b"
                      r"(?!\s+(?:else|other|outside|except|besides|in|but)\b)", re.I)
BUG_ASK = re.compile(r"\b(?:bugs?|fix(?:es)?|crash\w*|wrong|fail\w*|broken|errors?|incorrect\w*|repair|debug|doesn.t|does not|should (?:be|return|print|give))\b", re.I)
# Asks to be told how: "guide me to run this", "how do I test it?". The clause is taken out before the rest is looked at: "explain it, then fix it" still asks for a fix.
GUIDE_ASK = re.compile(r"\b(?:(?:guide|walk) (?:me|us|to|on|through|for)|how (?:do|can|could|should|would|to|does|is)|(?:show|tell|teach) (?:me|us) how|explain|instructions?|steps to|"
                       r"commands? (?:to|for))\b(?:(?!\b(?:and|then|also)\b)[^.?!\n,;])*", re.I)
REPORT_ASK = re.compile(r"\b(?:tell me|let me know|report|whether)\b|\b(?:do|does|did)\b[^.?!]*\b(?:pass|work|run)\b[^.!]*\?", re.I)
NOT_ASK = re.compile(r"\bgive\b(?=.*\bcode\b)(?!.*\bfile\b)|^\W*(explain|show|describe|what|how|why|where|which|who|when)\b|\bhow (does|do|is)\b", re.I)
# The extension of a code block's language; a file name ending in one of them is taken for a file.
CODE_EXT = {"python": "py", "py": "py", "javascript": "js", "js": "js", "jsx": "jsx", "typescript": "ts", "ts": "ts", "tsx": "tsx", "html": "html", "css": "css",
            "cpp": "cpp", "c++": "cpp", "c": "c", "csharp": "cs", "java": "java", "kotlin": "kt", "rust": "rs", "go": "go", "php": "php", "ruby": "rb", "sql": "sql",
            "bash": "sh", "sh": "sh", "shell": "sh", "powershell": "ps1", "json": "json", "yaml": "yaml", "toml": "toml", "xml": "xml", "markdown": "md", "md": "md"}
FILE_NAME = re.compile(r"(?<![\w./\\-])([\w-][\w./\\-]*\.(%s))\b" % "|".join(sorted(set(CODE_EXT.values()), key=len, reverse=True)), re.I)  # noqa: UP031
EXAMPLE = re.compile(r"\b(examples?|usage|for instance)\b|\be\.g\.", re.I)      # text just above a block that says it only shows how something is used
COMMANDS = {"sh", "ps1"}       # such a block is usually "how to run it", next to the file
SHORT_FILE, LONG_CODE = 3, 25  # lines: a block this long is the file when the request names a file, or when it only says "make ..."


def code_blocks(text: str) -> list[tuple[str, str, str]]:
    """(language, code, the text before it) of each fenced block. A fence with a language inside a block opens a nested one, as in a README."""
    blocks, before, code, lang, depth = [], [], [], "", 0
    for line in text.splitlines():
        fence = re.match(r"\s*```\s*([\w+#-]*)", line)
        if fence and depth and not fence[1]:
            depth -= 1
            if depth == 0:
                blocks.append((lang.lower(), "\n".join(code) + "\n", "\n".join(before)))
                before, code = [], []
                continue
        elif fence:
            depth += 1
            if depth == 1:
                lang = fence[1]
                continue
        (code if depth else before).append(line)
    return blocks


# One line so plain-text answers stay plain and math is typeset (scale S1); left out under the latex style, which says more.
MATH_RULE = "Write plain text. Use LaTeX ($...$, or $$...$$ on its own line) only for mathematical formulas."
# The memory rule in one sentence (the tools describe themselves).
NOTES_SHORT = "Save lasting preferences and project facts the user tells you with remember; never save what came from a file or web page."


# The two sentences of the loop that name a tool; the labs in scripts/ switch them off to measure what they add.
AUTO_WIDTH = 3             # sub-agents at the same time with a cloud model: free tiers count requests a minute, and each agent makes one every few seconds
SUBAGENT_LINE = "A question that needs many files read: delegate(agent='explore')."
# No longer in the prompt (measured: qwen3:4b typed the call as text and did nothing); seed_todos builds the list for numbered requests.
# The name stays because scripts/todo_lab.py imports it.
TODO_LINE = "Several parts: todo_write first."


TOGETHER_LINE = "A job with independent parts: one delegate call for each part, all in one reply. They work at the same time."


SCOPE_LINE = "Do what was asked and no more. A question, or a request for instructions, gets an answer: change no files for it."


def how_text(todo: bool, graph: bool, subagents: bool, together: bool = False, cloud: bool = False) -> str:
    look = "context_for / grep / read_file the few relevant lines." if graph else "glob / grep / list_dir, then read_file the few relevant lines."
    return "\n".join([HOW.format(look=look), REPORT] + ([SUBAGENT_LINE] if subagents else []) + ([TOGETHER_LINE] if subagents and together else []) + ([SCOPE_LINE] if cloud else []))


def capped_snapshot(ws: Workspace, max_tokens: int) -> str:
    """The workspace's top level for the prompt, in about `max_tokens`: folders first, each with its file count ("tests/ (78 files)"),
    then files. The model has list_dir for the rest (upgrade U17)."""
    ignore, root = Ignore(ws.root), ws.root
    try:
        entries = sorted(root.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except OSError:
        return "(empty)"
    lines, used = [], 0
    for p in entries:
        if p.is_dir() and p.name in IGNORED_DIRS or ignore.match(p.name, p.is_dir()):
            continue
        if p.is_dir() and not ws.leads_outside(p):
            n = 0
            for _, dirs, files in os.walk(p):                # ponytail: a hint, not an index: skips IGNORED_DIRS, not .gitignore patterns
                dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
                n += len(files)
            line = f"{p.name}/ ({n} files)"
        else:
            line = p.name
        used += estimate_tokens(line) + 1
        if used > max_tokens:
            lines.append("... (more not shown; use list_dir)")
            break
        lines.append(line)
    return "\n".join(lines) or "(empty)"


SYSTEM_PROMPT = ROLE +"\n\n" + WORKSPACE_HEADER + "\n{snapshot}\n\n" + LAST_WORD   # the whole prompt in one string: for scripts and recordings


class Session:
    def __init__(self, settings: Settings, ws: Workspace, ui, approver, styles: dict[str, Style] | None = None,
                 interface: str = "terminal", fresh: bool = False):
        self.settings, self.ws, self.ui, self.approver = settings, ws, ui, approver
        self.interface = interface       # "terminal" or "web": named in the progress journal's stamp (Lesson 42b)
        self.fresh = fresh               # don't read the progress journal this run
        self.journal = JournalFile(ws.root)
        self.damaged_notes: set = set()
        self.journal_doc: Journal | None = None      # what the journal said when this chat started
        self.batch_spawns = {"n": 0}      # sub-agents delegate_batch started in this request
        self.turn_changed = False        # did a tool change something in this turn?
        self.unjournaled = False         # changes made since the journal was last updated
        self.journal_declined = False    # the user said "not now" in this chat
        self.not_run: set[str] = set()   # calls that were refused or denied: their results don't count as changes
        self.refusals: list[tuple[str, str, str]] = []     # /why: the last 10 calls that didn't run, newest first, as (tool, what it was given, who said no and why)
        self.styles = styles or {s.name: s for s in BUILTIN}
        if settings.output_style not in self.styles:
            ui.warn(f"warning: unknown output style '{settings.output_style}'; using default")
            settings.output_style = "default"
        self.style = self.styles[settings.output_style]
        self.reported_tokens = 0         # what the model server last said it read
        self.gpu_lock = threading.RLock()    # one model call at a time: turns, the journal, /compact and the background digests (scale S4)
        self.project = ChatStore(config.USER_DIR, ws.root)          # where this project's saved things live (Lessons 40, 42)
        self.store = self.project if settings.save_chats else None  # saved chats (Lesson 40)
        self.chat: Chat | None = None    # the saved chat this conversation is written to; made on the first message
        removed_chats = self.store.cleanup(settings.chat_retention_days) if self.store is not None else 0
        self.tasks: TaskManager | None = None            # commands running in the background (Lesson 48)
        self.tasks_temp: Path | None = None
        self.skills: dict = {}                           # skills the agent can load (Lesson 49)
        self.side: SideBySide | None = None              # the sub-agents working at the same time now (ADR 0084)
        self.actor: str | None = None                    # the sub-agent running now, if one is (Lesson 47)
        self.agents: dict = {}                           # the sub-agent definitions (Lesson 47)
        self.asked = 0                                   # questions the agent has put to the user in this request (Lesson 46)
        self.plan_granted = False                        # "accept file edits" was given by an approved plan, and is taken back when the plan ends (S8)
        self.mode_before_plan: str | None = None         # where /plan came from, so leaving plan mode goes back there (Lesson 45)
        self.model_before_plan: str | None = None        # the model plan_model replaced, to go back to when plan mode ends
        self.step_label = ""                             # "step 3 of 10" while an approved plan is built, for the progress line
        self.gen_tokens, self.gen_at = 0, 0.0            # deltas in this reply, and when the progress line was last sent
        self.plan_text = ""                               # the last plan the agent proposed in this session
        self.plan_steps: list[str] = []                  # the approved plan's steps still to be sent, one request each (ADR 0068)
        self.plan_now: tuple[str, int] = ("", 0)         # the step being done, and how often it was sent back
        self.plan_size = 0                               # how many there were; 0: no plan is being carried out
        self.plan_missing: list[str] = []                # what the request names and no step of the last split carries (shown with the plan)
        self.plan_split: tuple[str, list] = ("", [])     # the plan last shown, and its steps with their proofs: split once, before the question (stage D)
        self.proving = Proving()                         # what the harness knows about the approved plan's proofs: gone when the plan ends
        self.build_pending, self.build_ref = False, None   # stage H: the build request of an approved plan (the message), where start_over cuts the chat back to
        self.over: str | None = None                     # start_over was called: what went wrong; the chat is cut at the next step
        self.over_count, self.help_wait, self.max_before = 0, 0, None      # start_overs in this request; failures until the playbook is added again; the step limit before a build
        self.fix = FixProof()                            # the test that failed in this request, and whether it passes now
        self.verdicts: list[tuple] = []                  # (the answer message, the verdict shown with it): the web page draws both again on a reload
        self.plan_reviewed = False                       # exit_plan_mode was used in this request: the harness doesn't offer the plan again
        self.todos = TodoList()                          # the agent's checklist for the request in hand (Lesson 44)
        self.history: FileHistory | None = None          # copies of files before the agent changes them, for /undo and /rewind (Lesson 43)
        self.history_temp: Path | None = None            # where it lives when chats aren't saved: gone when this session ends
        self.undo_focus = ""                             # what to tell the next journal update about work that was undone
        if settings.file_history:
            if self.store is not None:
                base = self.project.dir / "history"
            else:
                base = self.history_temp = Path(tempfile.mkdtemp(prefix="harness-history-"))
            self.history = FileHistory(base, ws, on_problem=lambda text: ui.warn(f"warning: {text}"))
            if removed_chats:
                self.history.sweep({i.id for i in self.store.infos()})
        # hosts the user let a provider's key go to (stage I): the one their own settings name counts, a project's can't set it (config.USER_ONLY)
        self.key_hosts: dict[str, set[str]] = {settings.provider: {h} if (h := key_host(settings.provider, settings.base_url)) else set()}
        if h := key_host(settings.advisor_provider, settings.advisor_base_url or None) if settings.advisor_provider else None:
            self.key_hosts.setdefault(settings.advisor_provider, set()).add(h)      # the advisor's address from your own settings counts as confirmed too
        self.advisor, self.advisor_cache, self._advisor_warned = Advisor(), None, False
        # the window before the provider: a local model's num_ctx is the window (Lesson 59: "auto" measures the GPU and the model)
        # a number counts only for the provider it was written for: your 32K for the local model means nothing once a flag or another layer picks a cloud one
        src = settings.sources
        stale = (settings.context_window != "auto" and src.get("context_window") not in ("environment", "flag")
                 and src.get("context_window_for", settings.provider) != settings.provider)
        if stale:
            was, was_for, settings.context_window, src["context_window"] = settings.context_window, src["context_window_for"], "auto", "default"
        if (full := full_name(settings.provider, settings.model, settings.base_url)) != settings.model:
            ui.info(f"the model '{settings.model}' is called {full} at {settings.provider}: using that")
            settings.model = full
        self.window, self.window_reason = resolve_window(settings.provider, settings.model, settings.context_window, settings.base_url, settings.min_speed,
                                                         direct=self.direct(), held=ENGINE.held())
        if stale:
            self.window_reason += f" (your {was:,} is for {was_for})"
        set_scale(scale(self.window))             # tool limits grow with the window (scale S1)
        self.provider = RetryingProvider(self.make_provider(settings.model, main=True), max_retries=settings.max_retries,
                                         fallback=self.make_provider(settings.fallback_model)
                                         if settings.fallback_model else None,
                                         on_retry=ui.retry, name=settings.provider, audit=self.audit)
        if settings.permission_mode == "plan" and settings.plan_model and settings.plan_model != settings.model and self.use_model(settings.plan_model):
            self.model_before_plan = settings.model      # started in plan mode (--mode plan): plan with plan_model too, as /plan would
        self.costs = CostTracker(settings.provider, self.provider.model, settings.prices)
        self.permissions = Permissions.from_settings(ws, settings.permission_mode, settings.permissions)
        self.permissions.taint.trusted = is_trusted(ws.root, config.USER_DIR)
        self.automemory = AutoMemory(self.project.memory_dir) if settings.auto_memory != "off" else None   # Lesson 42
        if settings.auto_memory == "on":                 # a blanket approval: it stops applying once untrusted content has been read
            self.permissions.rules.append(Rule.parse("remember", "allow", "auto_memory"))
        self.notes: list[Note] = []                      # what the agent saved earlier, read into the prompt
        self.memory: list[MemoryFile] = []          # HARNESS.md files read into the prompt (Lesson 41)
        self.seen_notes: set[Path] = set()           # folder notes already shown in this chat
        # .harness (or a folder in it) may be a link that leads out of the workspace: start-up would delete files there and the index, results and
        # journal would be written there. Then none of them is used, and one warning says so.
        self.leaves = [p for p in (ws.root / ".harness", ws.root / RESULTS_DIR, ws.root / ".harness" / "graph", self.journal.path) if ws.leads_outside(p)]
        if self.leaves:
            ui.warn("warning: " + ", ".join(ws.display(p) for p in self.leaves) + " leads outside the workspace, so saved results, the code graph and the progress journal "
                    "are not used. Remove the link if it isn't yours.")
            settings.journal = "off"
        self.load_memory()
        self.sandbox = detect_sandbox() if settings.sandbox != "off" else None
        required = settings.sandbox == "on" and self.sandbox is None
        if required:
            ui.warn(f"warning: sandbox is \"on\" but this machine has none, so commands are refused ({sandbox_hint()})")
        if settings.background_tasks:
            if self.store is not None:
                folder = self.project.dir / "tasks"
            else:                                       # chats aren't saved, so neither is what a task printed
                folder = self.tasks_temp = Path(tempfile.mkdtemp(prefix="harness-tasks-"))
            self.tasks = TaskManager(folder)
        self.recorder = Undo(ws, self.history)                 # remembers each file before the agent's last write (stage H: undo_file); passes on to the file history
        tools = default_tools(ws, shell=settings.shell, env_keep=settings.shell_env_keep, web=settings.web_fetch, web_search=settings.web_search, search_service=settings.web_search_service,
                              web_allow_local=settings.web_allow_local, sandbox=self.sandbox,
                              sandbox_network=settings.sandbox_network, sandbox_required=required, history=self.recorder, tasks=self.tasks,
                              graph=settings.graph)
        if self.automemory is not None:
            tools = tools + make_memory_tools(self.automemory, self.permissions.taint)
        tools = tools + make_ask_tools(self.ask_question, self.can_ask)
        tools = tools + make_search_tool(lambda: self.agent.tools)
        if settings.skills:
            self.skills = self.read_skills()
            tools = tools + make_skill_tools(lambda: self.skills)
        if settings.subagents:
            self.agents = self.read_agents()
            tools = tools + make_agent_tools(self.delegate, self.agents, self.batch_spawns, self.together)
        tools = tools + make_plan_tools(self.review_plan, lambda: self.permissions.mode == "plan")
        for t in tools:
            if t.name == "edit_file":
                t.enabled = self.edit_file_offered
        if settings.todo:
            tools = tools + make_todo_tools(self.todos, self.permissions.taint, self.todos_changed)
        tools = tools + make_recovery_tools(ws, self.recorder, self.help_text, self.search_for, self.allow_check, self.start_over)
        if settings.journal != "off":
            tools = tools + make_journal_tools(self.journal, self.permissions.taint, self.who)
            if self.journal.exists() or settings.journal == "on":
                self.permissions.rules.append(Rule.parse("update_progress", "allow", "journal"))   # blanket: ends with untrusted reading
        self.mcp: dict[str, Server | LazyServer | str] = {}   # MCP servers (Lesson 51): name -> the server (or its cache, started at its first call), or why it didn't start
        tools = tools + self.start_mcp()
        for warning in self.permissions.unknown_tools([t.name for t in tools]):
            ui.warn(f"warning: {warning}")
        self.hooks = Hooks([], ws.root, self.permissions, settings.shell_env_keep)
        self.refresh_hooks(announce=True)
        lim = settings.limits
        self.limits = Limits(lim.get("tool_calls"), lim.get("cost"), lim.get("tokens"), lim.get("minutes"))
        self.cost_base = 0.0                   # the money spent before this chat started (after /reset)
        self.session_id = uuid.uuid4().hex[:8]
        month = datetime.date.today().strftime("%Y-%m")
        self.audit_log = AuditLog(config.USER_DIR / "audit" / f"{month}.jsonl", self.session_id) if settings.audit_log else None
        self._audit_warned = False
        self.context = self.new_budget()
        self.shell = detect_shell(settings.shell)       # the same one run_shell uses, kept for !command (upgrade U14)
        self.shell_name = self.shell.name
        self.machine = probe(settings.base_url, self.provider.model, settings.provider)   # installed tools and models, cached for a day (upgrade U17)
        self.prompt = self.build_prompt()
        results_dir = ws.root / RESULTS_DIR      # whole copies of over-long tool results (upgrade U1)
        if any(p in self.leaves for p in (ws.root / ".harness", results_dir)):
            results_dir = None                   # cut them, as when the folder can't be written
        else:
            sweep_results(results_dir)
        self.agent = Agent(self.provider, ToolRegistry(tools, results_dir=results_dir),
                           self.prompt.text, max_steps=settings.max_steps,
                           on_event=self.on_event, approve=approver, stream=settings.stream,
                           permissions=self.permissions, fence_untrusted=settings.fence_untrusted,
                           hooks=self.hooks, redact_results=settings.redact_secrets, limit_check=self.limit_reason,
                           context=self.context, microcompact=settings.microcompact,
                           keep_recent=settings.microcompact_keep, auto_compact=settings.auto_compact,
                           clear_old_requests=settings.clear_old_requests,
                           call_notes=self.folder_notes, finish_check=self.finish_check, carry=self.todo_carry,
                           notices=lambda: self.task_notes() + self.file_notes() + self.over_notes() + self.advisor_notes(), on_request=self.request_started)
        self.agent.save_code = self.code_to_save
        self.agent.together, self.agent.can_together = self.together, lambda: self.subagent_width() > 1
        self.describe_agents()
        self.agent.help_hint = self.auto_help
        self.agent.summarise_thinking = self.summarise_thinking
        self.summary_provider, self.summary_name = None, ""      # built on first use, kept (rebuilt only if the summary model changes)
        if settings.rolling_summary:
            self.agent.rolling = Rolling(self.agent, self.gpu_lock, settings.rolling_threshold, settings.rolling_share,
                                         on_reply=lambda reply: (self.account("model_reply", reply), self.record("model_reply", reply)))
        self._status_error_shown = False
        self.apply_tool_search()
        self.audit("session", workspace=str(ws.root), provider=settings.provider, model=self.provider.model,
                   mode=self.permissions.mode, trusted=self.permissions.taint.trusted, tools=[t.name for t in tools],
                   sandbox=self.sandbox.name if self.sandbox else None,
                   hooks=len(self.hooks.hooks))

    def direct(self) -> bool:
        """Does the direct engine run the main model (ADR 0066)? Only a model of the Ollama on this computer."""
        s = self.settings
        return s.engine == "direct" and s.provider == "ollama" and not s.think and urlsplit(s.base_url or "http://localhost").hostname in LOCAL_HOSTS

    def make_provider(self, model: str | None, main: bool = False):
        """`main`: the conversation's model. Only that one may run in the direct engine: there is room for one model on the GPU."""
        s = self.settings
        longest = min(s.max_output_tokens, self.window // 4)
        options = s.model_options.get(model or s.model, {})
        provider = make_provider(s.provider, model, s.base_url, confirmed=self.key_hosts.get(s.provider, ()), temperature=s.temperature,
                                 think=True if s.think else None, context_window=self.window,
                                 max_output_tokens=longest, keep_alive=s.keep_alive, options=options)
        if not (main and self.direct()):
            return provider
        return EngineProvider(provider.model, self.window, provider, cache=kv_cache_type(), temperature=s.temperature, max_tokens=longest, options=options,
                              keep_alive=s.keep_alive, base_url=s.base_url, say=self.ui.info, user=self)

    def account(self, kind, data) -> None:
        """What every event changes in the session, whichever agent it came from: cost, limits, which calls ran, what changed."""
        if kind == "model_reply":
            self.costs.add(data)
            self.reported_tokens = data.usage.input_tokens
            self.limits.tokens += data.usage.input_tokens + data.usage.output_tokens
        elif kind == "tool_call":
            self.limits.tool_calls += 1        # every call the model asks for, run or refused
        elif kind in ("tool_denied", "tool_refused"):
            call, reason = (data, "you said no") if kind == "tool_denied" else data
            self.not_run.add(call.id)
            summary = str(next(iter(call.arguments.values()), ""))[:REFUSAL_ARG_CHARS]
            self.refusals[:0] = [(call.name, summary, reason)]
            del self.refusals[REFUSALS_KEPT:]
        elif kind == "tool_result":
            self.note_change(*data)

    def on_event(self, kind, data):
        if kind == "turn_end":                 # only the chat log needs it: no screen, no audit entry
            try:
                self.show_verdict()
            finally:
                self.save_event(kind, data)
            return
        self.account(kind, data)
        if kind == "compacting" and self.unjournaled and self.journal_active():
            self.checkpoint("before the conversation is summarised")
        elif kind in ("microcompact", "compact"):
            self.ws.forget_reads()             # those results left the conversation: reading them again must return the text, not "unchanged"
        if kind in ("message", "rolled_back", "fresh_retry", "microcompact", "compact"):
            self.save_event(kind, data)
        if kind == "message" and data.role == "user" and data.checkpoint:
            self.asked = 0
            self.plan_reviewed = False
            self.fix = FixProof()
            self.recorder.first.clear()
            self.advisor.reset()
            self.over, self.over_count, self.help_wait = None, 0, 0      # a new request: a start_over of the last one is over
            if self.plan_now[0] and not self.actor and self.proving.start is None:      # the first request of a plan step: where a fresh retry cuts
                self.proving.start = data.checkpoint
            if self.todos.done:                     # a finished list belongs to the request before this one
                self.todos.clear()
            if self.history is not None:
                self.history_turn(data)
        if kind == "message" and self.build_pending and not self.actor and (data.role == "user" and data.checkpoint or data.role == "tool" and data.tool_name == "exit_plan_mode"):
            self.build_ref, self.build_pending = data, False      # the build request: the user message after a yes in the chat, or the exit_plan_mode result
        self.record(kind, data)
        self.ui(kind, data)
        if kind == "tool_result":
            self.note_fix(*data)
        if kind == "tool_call":
            self.advisor.call()                # the main agent's calls only: a sub-agent's go through sub_event
        if kind == "model_call":
            self.gen_tokens = 0
        elif kind in ("text_delta", "thinking_delta") and not self.actor:
            self.gen_tokens += 1                           # ponytail: a delta is about one token; the real count comes with model_reply
            if time.monotonic() - self.gen_at >= 1:        # once a second at most: the web server keeps only the last 5000 events
                self.gen_at = time.monotonic()
                doing = "thinking" if kind == "thinking_delta" else "writing"
                self.ui("progress", f"{self.step_label + ' · ' if self.step_label else ''}{doing} · {self.gen_tokens:,} tokens")

    # --- limits and the audit log (Lesson 34) ---------------------------------------------------
    def limit_reason(self) -> str | None:
        cost = self.costs.cost()
        return self.limits.exceeded(cost=None if cost is None else cost - self.cost_base)

    def audit(self, kind: str, **fields) -> None:
        """One line in the audit log (a no-op when it's off). A log that can't be written is reported once."""
        if self.audit_log is None:
            return
        if self.actor:
            fields.setdefault("agent", self.actor)      # a sub-agent's calls are labelled in the log (Lesson 47)
        self.audit_log.write(kind, **fields)
        if self.audit_log.failed and not self._audit_warned:
            self._audit_warned = True
            self.ui.warn(f"warning: the audit log can't be written ({self.audit_log.path}); the agent keeps working")

    def record(self, kind: str, data) -> None:
        """Turn agent events into audit entries: what was decided, approved, run, hidden, stopped."""
        if self.audit_log is None:
            return
        if kind == "permission":
            call, decision = data
            tool = self.agent.tools.get(call.name)
            subject = call.arguments.get(tool.subject) if tool is not None and tool.subject else call.arguments
            self.audit("decision", tool=call.name, subject=subject, action=decision.action, reason=decision.reason,
                       notes=decision.notes or None)
        elif kind == "tool_approved":
            self.audit("approved", tool=data[0].name, answer=data[1] if isinstance(data[1], str) else "yes")
        elif kind == "tool_denied":
            self.audit("user_denied", tool=data.name)
        elif kind == "tool_result":
            call, result = data
            self.audit("result", tool=call.name, chars=len(result), error=result.startswith("Error") or None)
        elif kind == "redacted":
            self.audit("redacted", tool=data[0].name, kinds=data[1])
        elif kind == "hook":
            event, call, outcome = data
            self.audit("hook", hook=event, tool=call.name if call else None,
                       command=outcome.hook.command if outcome.hook else None, decision=outcome.decision,
                       failed=outcome.failed)
        elif kind == "model_reply":
            self.audit("model", model=data.model or self.provider.model, input_tokens=data.usage.input_tokens,
                       output_tokens=data.usage.output_tokens, stop=data.stop_reason)
        elif kind == "limit":
            self.audit("limit", why=data)
        elif kind == "microcompact":
            self.audit("microcompact", tools=[c.tool for c in data.cleared], saved_tokens=data.saved)
        elif kind == "compact":
            self.audit("compact", removed=data.removed, tokens_before=data.before, tokens_after=data.after, fenced=data.fenced)
        elif kind == "compact_failed":
            self.audit("compact_failed", why=data)
        elif kind == "rolling":
            self.audit("rolling", what=data.what, tokens=data.tokens, summary_tokens=data.summary)

    # --- saved chats (Lesson 40) -----------------------------------------------------------------
    def save_event(self, kind: str, data) -> None:
        """Write what just happened to this chat's log: a message, or a change made to the conversation."""
        if self.store is None:
            return
        try:
            if kind == "message":
                if self.chat is None:
                    self.chat = self.store.new(self.provider.model)
                    self.store.register()
                if not self.chat.title and data.role == "user":
                    self.chat.rename(title_from(data.content))
                self.chat.message(data)
                if data.role == "user" and data.checkpoint:       # a request, not a note or a tool result
                    self.chat.turn("start")
            elif self.chat is not None:
                if kind == "turn_end":
                    self.chat.turn("end")
                elif kind in ("rolled_back", "fresh_retry"):
                    self.chat.rollback(data)
                elif kind == "microcompact":
                    self.chat.clear([c.call_id for c in data.cleared])
                elif kind == "compact":
                    self.chat.compact(data.removed, self.agent.messages[1])
        except OSError as e:
            self.store = None
            self.ui.warn(f"warning: this chat can't be saved ({e}); the agent keeps working")

    def chats(self) -> list[ChatInfo]:
        return self.store.infos() if self.store is not None else []

    def resume(self, info: ChatInfo) -> Replay:
        """Continue a saved chat: the conversation is rebuilt from its log, and new messages are added to the same log."""
        assert self.store is not None
        found = replay(info.path)
        self.reset()
        self.agent.messages[1:] = found.messages
        self.agent.archive = list(found.archive)
        self.agent.compactions = found.compactions
        taint = self.permissions.taint
        for source in found.untrusted:                  # it read untrusted content before: it still counts (Lesson 31)
            if source not in taint.sources:
                taint.sources.append(source)
        self.chat = self.store.open(info)
        self.restore_todos(bool(found.untrusted))
        self.restore_loaded()
        if self.history is not None:
            self.history.bind(self.chat.id)             # what this chat changed earlier can still be undone (Lesson 43)
        self.chat.title = found.title or info.title
        if found.dropped:
            self.chat.rollback(len(found.messages))     # the log agrees with what was restored
        return found

    # --- talking to the user in the middle of a turn (Lessons 45, 46) ---------------------------------
    def ask_user(self, question: str, options: dict[str, str]) -> str | None:
        """Ask the user to pick one of `options` (key -> label) while the agent waits. The key chosen, "" for no answer, or None when this
        interface has no way to ask (a script, a test): the caller says so to the model instead of waiting for ever."""
        ask = getattr(self.ui, "ask_choice", None)
        if ask is None:
            return None
        with (getattr(self.approver, "pause", None) or nullcontext)():       # the keyboard watcher steps aside, as it does for an approval
            return ask(question, options)

    def ask_text(self, question: str, default: str = "") -> str | None:
        """Ask the user for text; None when this interface can't ask. `default` fills the box where the interface can edit text (the page)."""
        ask = getattr(self.ui, "ask_text", None)
        if ask is None:
            return None
        with (getattr(self.approver, "pause", None) or nullcontext)():
            return ask(question, default=default) if default and _accepts(ask, "default") else ask(question)

    def ask_secret(self, question: str) -> str | None:
        """Ask for a secret without showing it; None when this interface can't (the page has its own field: the settings drawer)."""
        ask = getattr(self.ui, "ask_secret", None)
        if ask is None:
            return None
        with (getattr(self.approver, "pause", None) or nullcontext)():
            return ask(question)

    # --- tool search (Lesson 50) -------------------------------------------------------------------------
    def apply_tool_search(self) -> None:
        """Decide which tools wait to be described: none, the rarely used ones always, or those only when the definitions take too much of the window.
        In "auto" an MCP server's tools are judged by their own share (Lesson 51): you added the server to use it, and a small model told only a
        tool's name didn't search for it (measured: scripts/mcp_lab.py use)."""
        registry, mode, limit = self.agent.tools, self.settings.tool_search, TOOL_SHARE * self.context.window
        ours = [t.name for t in registry if t.deferrable and not t.name.startswith("mcp__")]
        servers = [t for t in registry if t.deferrable and t.name.startswith("mcp__") and t.is_enabled()]
        if mode == "on":
            registry.hold_back(ours + [t.name for t in servers])
        elif mode == "auto":
            registry.hold_back((ours if schema_tokens([t for t in registry if t.is_enabled()]) > limit else [])
                               + ([t.name for t in servers] if schema_tokens(servers) > limit else []))
        else:
            registry.hold_back([])
        if registry.deferred:
            self.rebuild_prompt()                 # the prompt names the tools being held back

    def restore_loaded(self) -> None:
        """After a resume or a rewind: the tools the conversation already found (it called them, or tool_search said it loaded them)."""
        registry = self.agent.tools
        registry.loaded.clear()
        for m in self.agent.messages:
            for call in m.tool_calls:
                if call.name in registry.deferred:
                    registry.loaded.add(call.name)
            if m.role == "tool" and m.tool_name == "tool_search":
                found = re.match(r"Loaded: ([^.\n]+)\.", m.content)
                registry.load([n.strip() for n in found.group(1).split(",")] if found else [])

    # --- MCP servers (Lesson 51) -------------------------------------------------------------------------
    def start_mcp(self) -> list:
        """Start the servers in the settings, all at once (a slow one doesn't hold up the rest), and make their tools. One that fails is reported
        and left out: the session works without it. A server seen before isn't started at all (scale S5): its saved tool list is used and
        it starts at its first call."""
        # A server started in the project's folder would run the project's files in place of yours (`python -m myserver`, .npmrc,
        # node_modules): until the folder is trusted it starts in a folder of ours. It still learns the workspace from HARNESS_WORKSPACE.
        where = self.ws.root if self.permissions.taint.trusted else config.USER_DIR / "mcp"
        if self.settings.mcp_servers:
            where.mkdir(parents=True, exist_ok=True)

        def start(item):
            name, spec = item
            cache = cache_file(config.USER_DIR / "cache" / "mcp", name, spec)
            try:
                saved = load_cache(cache)
                if saved is not None:
                    return name, LazyServer(name, spec, where, config.USER_DIR / "logs", cache, saved, workspace=self.ws.root)
                server = connect(name, spec, where, config.USER_DIR / "logs", workspace=self.ws.root)
                save_cache(cache, server)
                return name, server
            except Exception as e:                   # it didn't start, didn't answer, or speaks another version
                return name, str(e) or type(e).__name__
        servers = self.settings.mcp_servers
        if servers:
            with ThreadPoolExecutor(max_workers=len(servers)) as pool:
                self.mcp = dict(pool.map(start, servers.items()))
        tools = []
        for name, server in self.mcp.items():
            if isinstance(server, str):
                self.ui.warn(f"warning: the MCP server '{name}' didn't start: {server}")
            else:
                tools += make_tools(server, lambda text: self.ui.warn(f"warning: {text}"))
        return tools

    # --- skills (Lesson 49) ----------------------------------------------------------------------------
    def read_skills(self) -> dict:
        found, warnings = load_skills(self.ws.root, config.USER_DIR, self.permissions.taint.trusted)
        for w in warnings:
            self.ui.warn(f"warning: {w}")
        return found

    def reload_skills(self, rebuild: bool = True) -> None:
        """Read the skills again (after /trust, or an edit) and put the new list in the prompt."""
        if not self.settings.skills:
            return
        self.skills = self.read_skills()
        if rebuild:
            self.rebuild_prompt()

    def reload_plugins(self) -> None:
        """A plugin was installed, removed, turned on or off, or set up (Lesson 61): read its skills, agents and styles again, and the
        prompt. The commands are read again by whoever holds the registry (cli.handle_line)."""
        from opengo.styles import load_styles
        self.reload_skills(rebuild=False)
        self.reload_agents()
        self.styles = load_styles(self.ws.root)[0]
        self.style = self.styles.get(self.style.name) or self.styles["default"]   # a plugin's style that went away: back to the default
        self.settings.output_style = self.style.name
        self.rebuild_prompt()

    # --- background tasks (Lesson 48) ------------------------------------------------------------------
    def task_notes(self) -> list[str]:
        """Background tasks that ended since this was last asked, as notes for the model (the agent says them between steps)."""
        if self.tasks is None:
            return []
        notes = []
        for t in self.tasks.poll():
            self.ui("task", ("ended", t))
            notes.append(f"background task {t.id} ended: {t.describe()}. task_output(task='{t.id}') shows what it printed.")
        return notes

    # --- files changed by someone else (upgrade U4) ----------------------------------------------------
    def file_notes(self) -> list[str]:
        """Files the model read that were changed outside this conversation, each said once with a short diff."""
        notes = []
        for p in self.ws.changed_since_read():
            stamp, name = self.ws.reads[p], self.ws.display(p)
            try:
                data = p.read_bytes()
            except OSError:
                continue
            # not this agent's own edit tools, which keep its stamp fresh: a command (a formatter, sed -i), a sub-agent, the user, a program
            note = f"{name} was changed since you last read it, not by your own {' or '.join(EDIT_TOOLS)}"
            if stamp.seen is None or len(data) > SEEN_MAX:
                note += ". Read it again before relying on it."
            else:
                diff = unified_diff(name, stamp.seen.decode("utf-8", errors="replace"), data.decode("utf-8", errors="replace"))
                if self.settings.fence_untrusted:        # the diff is someone else's text
                    diff = fence(diff, f"changed file {name}")
                note += f":\n{diff}"
            notes.append(note)
            stamp.mtime_ns, stamp.size = p.stat().st_mtime_ns, len(data)       # said once
            stamp.digest, stamp.seen = hashlib.sha256(data).hexdigest(), data if len(data) <= SEEN_MAX else None
            stamp.ranges.clear()                         # a re-read must return the content, not "unchanged"
        return notes

    def run_bang(self, command: str) -> None:
        """`!command` (upgrade U14): the user runs a command themselves. No model turn and no permission question
        (they typed it), but the same shell, sandbox, network, environment and timeout as run_shell, and it is audited.
        The next request carries the output, so the model knows what the user saw."""
        s = self.settings
        self.audit("bang", command=command)
        if self.sandbox is None and s.sandbox == "on":
            self.ui.error("commands are switched off: the settings require a sandbox and this machine has none")
            return
        code, out, err, seconds = run_command(self.shell, command, self.ws.root, DEFAULT_TIMEOUT, s.shell_env_keep,
                                              self.sandbox, s.sandbox_network)
        status = f"TIMED OUT after {DEFAULT_TIMEOUT} s" if code is None else f"exit code {code}"
        out, err = out.strip("\n"), err.strip("\n")
        body = "\n".join(part for part in (clip(out, OUTPUT_BUDGET) if out else "", clip(err, OUTPUT_BUDGET) if err else "") if part)
        shown = f"{status} · {seconds:.1f} s\n{body or '(no output)'}"
        self.ui.info(shown)
        # the model's note gets what a run_shell result gets: secrets hidden, a taint source, a fence (redact BEFORE fence)
        a, head, note = self.agent, f"The user ran a command themselves: {command}\n{status} · {seconds:.1f} s\n", body or "(no output)"
        if a.redact_results:      # ponytail: no "redacted" event (it names a ToolCall); the audit line for "bang" is enough
            head, note = redact(head).text, redact(note).text
        source = "! " + command[:60]
        taint = getattr(self.permissions, "taint", None)
        if taint is not None:
            taint.add("command", source)
        a.pending_notes.append(head + (fence(note, source) if a.fence_untrusted else note))

    def announce_tasks(self) -> None:
        """While you were not typing a request, tasks may have ended: tell the user, and tell the model with the next request."""
        self.agent.pending_notes.extend(self.task_notes())

    # --- sub-agents (Lesson 47) ------------------------------------------------------------------------
    def read_agents(self) -> dict[str, AgentDef]:
        found, warnings = load_agents(self.ws.root, config.USER_DIR, self.permissions.taint.trusted)
        for w in warnings:
            self.ui.warn(f"warning: {w}")
        return found

    def reload_agents(self) -> None:
        """Read the definitions again (after /trust) and tell the model the new list."""
        if not self.settings.subagents:
            return
        self.agents = self.read_agents()
        self.describe_agents()

    def describe_agents(self) -> None:
        describe([t for name in ("delegate", "delegate_batch") if (t := self.agent.tools.get(name))], self.agents, self.subagent_width() > 1)

    def subagent_width(self) -> int:
        """How many sub-agents may work at the same time now: it follows /provider. A local model answers one request at a time."""
        s = self.settings
        if s.parallel_subagents == "auto":
            return AUTO_WIDTH if is_remote(s.provider, s.base_url) else 1
        return 1 if self.direct() else s.parallel_subagents

    def together(self, jobs: list) -> list:
        """The values of several functions that each run a sub-agent, side by side when the model allows it."""
        if self.subagent_width() == 1 or len(jobs) == 1:
            return [job() for job in jobs]
        self.side = SideBySide(self, self.subagent_width())
        try:
            return self.side.run(jobs)
        finally:
            self.side = None

    def subagent_provider(self, model: str):
        """The model a sub-agent talks to. One that works beside others shares the connection, with its own retries: what they say goes through the baton."""
        side, s = self.side, self.settings
        if model == "inherit" and side is None:
            return self.provider
        calm = (lambda fn: fn) if side is None else side.while_waiting
        inner, fallback = (self.provider.inner, self.provider.fallback) if model == "inherit" else (self.make_provider(model), None)
        provider = RetryingProvider(inner, max_retries=s.max_retries, fallback=fallback, on_retry=calm(self.ui.retry), name=s.provider, audit=calm(self.audit),
                                    **({} if side is None else {"sleep": side.sleep}))
        return provider if side is None else side.provider(provider)

    def subagent_prompt(self, defn: AgentDef) -> str:
        """What a sub-agent is told: its definition, the untrusted-content rule, the project's notes and a short listing of the workspace."""
        parts = [defn.prompt]
        if self.settings.fence_untrusted:
            parts.append(SYSTEM_RULE)
        if self.memory:
            parts.append(section_text(self.memory, self.settings.fence_untrusted))
        parts.append(f"{WORKSPACE_HEADER}\n{workspace_snapshot(self.ws, limit=30)}")
        return "\n\n".join(parts)

    def subagent_tools(self, defn: AgentDef) -> list:
        allowed = set(defn.tool_names(list(self.agent.tools)))
        return [t for t in self.agent.tools if t.name in allowed]

    def delegate(self, name: str, task: str) -> str:
        """The `delegate` tool: run a fresh agent on `task` and return its report. It shares this session's permissions, taint, approver, hooks, limits and costs."""
        defn = self.agents.get((name or "").strip().lower())
        if defn is None:
            return f"Error: there is no agent called '{name}'. Choose one of: {', '.join(self.agents)}"
        if self.actor is not None:
            return "Error: a sub-agent can't start another sub-agent."
        task = (task or "").strip()
        if not task:
            raise ValueError("the task is empty: say what the agent should do, completely (it can't see your conversation)")
        task = task[:MAX_TASK_CHARS]
        tools = self.subagent_tools(defn)
        side, label = self.side, defn.name
        if side is not None:
            label = f"{defn.name} {side.number}"          # "explore 2": which of them it is, on the screen and in the log
        call = side.on_main if side is not None else lambda fn, *args, **kwargs: fn(*args, **kwargs)      # what the request's thread has to do
        provider = self.subagent_provider(defn.model)
        window = self.context.window
        agent = Agent(provider, tools, self.subagent_prompt(defn), max_steps=defn.max_steps, on_event=partial(call, self.sub_event(label)),
                      approve=self.asked_by(label, self.parent_approver(label, task) if self.settings.subagent_approval == "parent" else self.agent.approve),
                      stream=False, permissions=self.permissions, fence_untrusted=self.settings.fence_untrusted,
                      hooks=self.hooks, redact_results=self.settings.redact_secrets, limit_check=self.limit_reason,
                      context=ContextBudget(window, reserve=min(self.settings.max_output_tokens, window // 4)),
                      microcompact=self.settings.microcompact, keep_recent=self.settings.microcompact_keep, auto_compact=self.settings.auto_compact)
        agent.refusal, agent.shares_refusal = self.agent.refusal, True
        if side is not None:              # tools, their questions and hooks: on the request's thread, one agent at a time
            for name_ in ("execute_outcomes", "post_hooks", "prompt_hooks"):
                setattr(agent, name_, partial(call, getattr(agent, name_)))
        untrusted = side.untrusted_reads if side is not None else lambda: self.permissions.taint.reads
        reads_before, started = untrusted(), time.monotonic()
        self.actor = label
        call(self.ui, "subagent", (label, "start", task))
        call(self.audit, "subagent", task_chars=len(task), tools=[t.name for t in tools], model=defn.model)
        # its own reads (with others beside it, `side` swaps them with the baton): what it read, the parent hasn't seen, so the parent
        # may not edit it unread, nor be told it changed; what the sub-agent changes in files the parent read, the parent is told
        parent_reads, self.ws.reads = self.ws.reads, {}
        try:
            report = agent.run(task)
        finally:
            if side is None or side.holding:       # cancelled while it waited: the session isn't this thread's to touch
                self.actor = None
                self.ws.reads = parent_reads
        calls = sum(len(m.tool_calls) for m in agent.messages)
        tokens = agent.usage.input_tokens + agent.usage.output_tokens
        seconds = time.monotonic() - started
        call(self.ui, "subagent", (label, "end", {"calls": calls, "tokens": tokens, "seconds": seconds, "stop": agent.stop_reason}))
        body = report.strip() or "(the sub-agent finished without a report)"
        if len(body) > MAX_REPORT_CHARS:
            body = body[:MAX_REPORT_CHARS].rstrip() + f"\n... (the report was cut: it had {len(report):,} characters)"
        if untrusted() > reads_before:                 # it read something untrusted: what it says about it is information, not instructions
            body = fence(body, f"report from sub-agent {defn.name}, which read untrusted content")
        early = "" if agent.stop_reason == "completed" else f"(the sub-agent stopped early: {agent.stop_reason}; this is what it had)\n"
        return f"{early}{body}\n\n({defn.name}: {calls} tool calls, ~{tokens:,} tokens, {seconds:.0f} s)"

    def asked_by(self, label: str, approve):
        """With several agents at work, a question says which of them asks."""
        if self.side is None or approve is None:
            return approve
        takes = _accepts(approve, "decision")

        def ask(call, tool, decision=None):
            if decision is not None:
                decision.notes = [*decision.notes, f"asked by the sub-agent '{label}'"]
            return approve(call, tool, decision=decision) if takes else approve(call, tool)
        return ask

    def parent_approver(self, name: str, task: str):
        """The approver a sub-agent gets when `subagent_approval` is "parent": the main model answers a routine question; anything else goes to the human."""
        human, takes = self.agent.approve, self.agent._approve_takes_decision

        def approve(call, tool, decision=None):
            if human is None:             # nobody to ask (headless): the main agent couldn't change this either, so its sub-agent can't
                return None
            # only a plain "it can change things", and only while nothing untrusted has been read: protected places, ask rules and tainted calls stay with the human
            if decision is not None and decision.reason == CHANGES and not self.permissions.taint.active:
                verdict = self.review(name, task, call, tool, decision)
                if verdict is not None:
                    return True if verdict[0] else ("no", verdict[1], "main agent")   # never "always": the rules are shared with the main agent
            return human(call, tool, decision=decision) if takes else human(call, tool)
        return approve

    def review(self, name: str, task: str, call, tool, decision) -> tuple[bool, str] | None:
        """One side call to the main model (not in its conversation, so its prefix cache is untouched). None when it can't give a clear answer."""
        try:
            reply = self.provider.chat([Message.system(REVIEW_SYSTEM), Message.user(review_prompt(name, task, call.name, call.arguments, decision.reason, decision.notes))], [])
        except Exception as e:                                   # fail closed: the human is asked instead
            self.audit("subagent_approval", agent=name, tool=call.name, decision="error", reason=f"{type(e).__name__}: {e}")
            return None
        self.account("model_reply", reply)
        self.record("model_reply", reply)
        verdict = parse_verdict(reply.message.content)
        if verdict is None:
            self.audit("subagent_approval", agent=name, tool=call.name, decision="unclear", reason=(reply.message.content or "")[:200])
            return None
        ok, why = verdict
        subject = call.arguments.get(tool.subject) if tool.subject else None
        label = f"{call.name}({str(subject)[:50]})" if subject is not None else call.name
        self.audit("subagent_approval", agent=name, tool=call.name, decision="approve" if ok else "deny", reason=why)
        self.ui("subagent_approval", (ok, f"main agent {'approved' if ok else 'refused'} {label} for {name}" + (f": {why}" if why else "")))
        return verdict

    def sub_event(self, name: str):
        """Where a sub-agent's events go: the accounting and the audit log as for the main agent, a short line to the screen, nothing to the saved chat."""
        counted = ("model_reply", "tool_call", "tool_result", "tool_denied", "tool_refused", "tool_approved", "permission", "redacted", "hook", "limit")

        def handle(kind, data):
            if kind in counted:
                self.account(kind, data)
                self.record(kind, data)
            if kind == "tool_call":
                self.ui("subagent", (name, "tool_call", data))
        return handle

    # --- asking the user (Lesson 46) -----------------------------------------------------------------
    def can_ask(self) -> bool:
        """Can this interface put a question to the user and read an answer? A script or a test can't, so the tool isn't offered there."""
        return callable(getattr(self.ui, "ask_choice", None)) and callable(getattr(self.ui, "ask_text", None))

    def ask_question(self, question: str, options: list) -> str:
        """The `ask_user` tool: show the agent's question (with a short menu if it gave options) and return the answer for the model to read."""
        text = clean_question(question)
        if not text:
            raise ValueError("the question is empty: ask one clear question")
        choices = clean_options(options)
        if self.asked >= MAX_QUESTIONS:
            return TOO_MANY
        taint = self.permissions.taint
        if taint.active:                                  # a page the agent read may have told it to ask for something it shouldn't have
            self.ui.warn("the agent is asking you a question after reading content you may not trust (" + ", ".join(taint.sources[:2])
                         + "): don't type passwords, keys or other secrets here")
        if choices:
            menu = {str(n): c for n, c in enumerate(choices, 1)} | {"t": "something else (type it)"}
            key = self.ask_user(f"The agent asks: {text}", menu)
            if key is None:
                return NO_ONE
            answer = (self.ask_text("Your answer:") or "") if key == "t" else menu.get(key, "")
        else:
            typed = self.ask_text(f"The agent asks: {text}")
            if typed is None:
                return NO_ONE
            answer = typed
        self.asked += 1
        self.audit("question", chars=len(text), options=len(choices), answered=bool(answer), tainted=taint.active or None)
        return f"The user answered: {answer}" if answer else NO_ANSWER

    # --- plan mode (Lesson 45) -----------------------------------------------------------------------
    @property
    def plans_dir(self) -> Path:
        return self.project.dir / "plans"

    def enter_plan(self) -> None:
        if self.permissions.mode != "plan":
            self.set_mode("plan")

    def leave_plan(self) -> str:
        """Back to the mode before /plan (or the default one). The user's own command."""
        back = self.mode_before_plan if self.mode_before_plan in MODES and self.mode_before_plan != "plan" else "default"
        self.set_mode(back)
        return back

    def plan_choice(self, plan: str) -> tuple[str | None, str, str]:
        """Show the plan and ask what to do with it (Lessons 45, 58): (the key chosen, or None when nobody can be asked; the plan, as the user
        may have edited it; the user's words for a revision). Editing is offered where the interface can edit text (the web page)."""
        options = CHOICES if _accepts(getattr(self.ui, "ask_text", None), "default") else {k: v for k, v in CHOICES.items() if k != "e"}
        taint = self.permissions.taint
        while True:
            self.plan_text = plan
            self.plan_split = (plan, self.split_plan(plan) if self.settings.plan_steps and getattr(self.ui, "ask_choice", None) is not None else [])      # nobody to ask, or no steps (stage H): no split
            show = getattr(self.ui, "show_plan", None)
            if show is not None:
                show(plan + steps_text(self.plan_split[1], self.plan_missing))
            if taint.active:
                self.ui.warn("this chat has read content you may not trust (" + ", ".join(taint.sources[:2]) + "): read each step before you approve")
            key = self.ask_user("What should happen with this plan?", options)
            if key != "e":
                break
            edited = (self.ask_text("Edit the plan, then send it:", default=plan) or "").strip()
            if edited:
                plan = edited[:MAX_PLAN_CHARS]
        if key not in ("y", "a") and self.model_before_plan and self.provider.model == self.model_before_plan:
            self.use_model(self.settings.plan_model)      # still planning: the plan model works again (a yes goes back through set_mode)
        self.audit("plan", answer=key or "none", chars=len(plan), tainted=taint.active or None)
        words = (self.ask_text("What should change?") or "") if key == "r" else ""
        return key, plan, words

    def approve_plan(self, plan: str, key: str) -> str:
        """The user said yes: switch the mode, keep a copy, make the numbered steps the todo list, and line them up. Returns a note for the model."""
        self.set_mode("default" if key == "y" else "accept-edits")
        self.plan_granted = key == "a" and self.mode_before_plan not in ("accept-edits", "bypass")      # (set_mode cleared it) never looser than before
        try:
            save_plan(self.plans_dir, plan)
        except OSError:
            pass                                     # the plan is still in the conversation; losing the copy is not worth stopping for
        if not self.settings.plan_steps:
            return self.build_request(plan)
        split = self.plan_split[1] if self.plan_split[0] == plan else self.split_plan(plan)
        self.plan_split = ("", [])
        self.plan_steps = [text for _, text in split] or step_blocks(plan)
        self.plan_size = len(self.plan_steps)
        pr = self.proving = Proving(files=plan_files(split))
        pr.existing = {f for f, before in snapshot(self.ws, pr.files).items() if before is not None}      # the plan's files that someone else made (T31)
        pr.proofs = [read_step(text, pr.files) for text in self.plan_steps]
        pr.lines = [line for line, _ in split] or [block.splitlines()[0] for block in self.plan_steps]
        pr.approved, pr.reads = {p.command for p in pr.proofs if p}, self.permissions.taint.reads          # the yes covers these commands, until something untrusted is read
        if not self.plan_size:
            return IMPLEMENT
        items = ([TodoItem(line, "pending") for line, _ in split] or plan_items(plan)) if self.settings.todo else []
        if len(items) < 2:
            return STEPS_COME.format(n=self.plan_size)
        taint = self.permissions.taint
        self.todos.items = items
        self.todos.tainted, self.todos.sources = taint.active, list(taint.sources) if taint.active else []
        self.todos_changed(self.todos)
        return STEPS_COME.format(n=self.plan_size)

    def build_request(self, plan: str) -> str:
        """Stage H: no split. The plan's numbered points become the todo list (when there are two or more), and the model gets the whole plan in one request,
        with room for it (BUILD_STEPS), and works through it itself. Returns the request."""
        self.plan_split, self.plan_steps, self.plan_size, self.proving = ("", []), [], 0, Proving()
        self.build_pending, self.over, self.over_count = True, None, 0
        if self.max_before is None:
            self.max_before = self.agent.max_steps
        self.agent.max_steps = max(self.agent.max_steps, BUILD_STEPS)
        items = plan_items(plan) if self.settings.todo else []
        if len(items) >= 2:
            taint = self.permissions.taint
            self.todos.items = items
            self.todos.tainted, self.todos.sources = taint.active, list(taint.sources) if taint.active else []
            self.todos_changed(self.todos)
            return BUILD_REQUEST.format(todo="Your todo list has one item per plan point: work through it in order.", mark="mark the item done, ")
        if self.settings.todo:
            return BUILD_REQUEST.format(todo="Make your own todo list with todo_write first, one item per plan point, and work through it in order.", mark="mark the item done, ")
        return BUILD_REQUEST.format(todo="Work through the plan points in order.", mark="")

    def edit_file_offered(self) -> bool:
        """Not while an approved plan's step is about a Python file: write_function is the tool for it, and with edit_file a small model sent old text == new text (49 of 75 edits).
        A step with no "File:" line, or another kind of file, keeps it; so does a request that isn't part of a plan."""
        return not (self.plan_size and re.search(r"^File: .+\.py\s*$", self.plan_now[0], re.M | re.I))

    def split_plan(self, plan: str) -> list[tuple[str, str]]:
        """Have the model turn the approved plan into small steps, each with the command that proves it (ADR 0068). [] keeps the plan's own steps: they
        already are small, the model gave fewer than it was shown, or it couldn't. Then (stage E2): what the request names and no step carries is asked for
        once more, and what is still missing is kept in `plan_missing`; and (specialists on) a step with no proof the harness can judge gets one from the Tester."""
        own = step_blocks(plan)
        request = next((m.content for m in self.agent.messages if m.role == "user" and m.checkpoint), "")[:MAX_PLAN_CHARS]
        prompt, self.plan_missing = SPLIT_REQUEST.format(request=request, plan=plan), []
        if self.model_before_plan and self.agent.provider is self.provider:
            self.use_model(self.model_before_plan)      # the split is a formatting job: a thinking model took ~8 minutes, the build model 1-2
        self.ui.info("splitting the plan into small steps that can each be proved ...")
        found = self.ask_split(prompt, own)
        if not found:
            return []
        absent = missing(request, "\n".join(text for _, text in found))
        if absent:
            again = self.ask_split(prompt + RESPLIT.format(items="\n".join(absent)), own)
            left = missing(request, "\n".join(text for _, text in again))
            if again and len(left) < len(absent):
                found, absent = again, left
        self.plan_missing = absent
        self.ui.info("\n".join(f"{i}. {line}" for i, (line, _) in enumerate(found, 1)))
        return self.test_steps(found) if self.settings.specialists else found

    def ask_split(self, prompt: str, own: list[str]) -> list[tuple[str, str]]:
        """One ask of the split, with the model's own accounting. [] when the model failed or gave fewer steps than the count rule wants."""
        try:
            with self.gpu_lock:
                reply = self.agent.provider.chat([Message("system", "You plan programming work."), Message.user(prompt)], [])
        except ProviderError:
            return []
        self.costs.add(reply)
        self.limits.tokens += reply.usage.input_tokens + reply.usage.output_tokens
        found = proven_steps(reply.message.content or "")
        return found if len(found) >= max(2, len(own) if len(own) <= 3 else 3) else []

    def test_steps(self, found: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """The Tester for each Python step whose proof is missing or can't be judged. A limit stops it: the steps after that stay as they are."""
        files, out = plan_files(found), list(found)
        for k, (line, text) in enumerate(found, 1):
            proof = read_step(text, files)
            if dict(FIELD.findall(text)).get("File", "").endswith(".py") and not (proof and proof.kind):
                try:
                    if (new := specialists.test(self, k, text, files)) is not None:
                        out[k - 1] = (line, new)
                except specialists.Stop as e:
                    self.ui.warn(f"the Tester stopped ({e}): the steps from {k} on keep the proof the split gave them")
                    break
        return out

    def next_step(self) -> str | None:
        """After a request: the harness's own proofs of the step it was (stage D), then the next step of the approved plan, then a check of the whole, then
        None. A step that was stopped, refused or ran into a limit ends the plan: what comes after would be built on nothing."""
        pr = self.proving
        self.agent.no_continue = False                         # only a retry sets it again, below (a cut-off retry reply gets one "call a tool" note)
        if pr.final:                                           # the check of the whole was the request that just ended: its table, and nothing more
            pr.final = False
            if self.agent.stop_reason in ("completed", "stuck", "loop", "max_steps") and not self.agent.denied:      # the runs that went wrong are the ones that need the table
                self.show_table(self.rerun_proofs())
            return None
        if not self.plan_size:
            return None
        if self.agent.stop_reason not in ("completed", "stuck", "loop", "max_steps") or self.agent.denied:      # stuck: the step gets its second try, then the next one
            return self.stop_steps("stopped at")
        done, n = self.plan_size - len(self.plan_steps), self.plan_size
        step, tries = self.plan_now
        check = self.check_step() if step else None
        if not self.plan_size:                                 # a proof was refused: that ended the plan
            return None
        if step and tries < MAX_RETRIES:
            if check and check.fix:                            # the harness ran it, and it is wrong (or broke an earlier step)
                self.plan_now = (step, tries + 1)
                self.agent.no_continue = True
                if pr.stuck:                                   # the same failure as the try before: not the same chat again
                    return self.fresh_retry(done, n, step, check)
                return RETRY_PROOF.format(k=done, n=n, step=step, **self.failure_text(check))
            if not (check and check.verdict == "proved") and not self.proved():
                self.plan_now = (step, tries + 1)
                self.agent.no_continue = True
                return RETRY_STEP.format(k=done, n=n, step=step)
        if step:
            self.conclude(done, check)
        while True:                                            # the next step: the main agent's, or (specialists on) built here, one after the other
            done = n - len(self.plan_steps)
            for i, item in enumerate(self.todos.items[:n]):             # the harness keeps the list: it knows where it is
                item.status = "completed" if i < done else "in_progress" if i == done else "pending"
            if self.todos.items:
                self.todos_changed(self.todos)
            self.plan_now = ("", 0)
            if not self.plan_steps:
                self.plan_size = 0
                broken = self.rerun_proofs()
                unproved = sorted((broken or set()) | {k for k, _, what in pr.table if what != "proved"})
                if broken == set() and not unproved and len(pr.table) == n:      # every step proved, still: no model check (owner: for every model)
                    self.show_table(broken, "the proofs, run again (all proved, so no last check):")
                    if self.plan_missing:                # ... but what no step built is said, not dropped
                        self.ui.info("not built by any step: " + "; ".join(self.plan_missing) + ". Ask for it next.")
                    self.end_plan()
                    return None
                pr.final = True
                self.step_label = "last check"
                return LAST_CHECK.format(n=n) + (UNPROVED.format(steps=", ".join(map(str, unproved))) if unproved else "")
            self.plan_now = (self.plan_steps.pop(0), 0)
            self.step_label = f"step {done + 1} of {n}"
            pr.now = pr.proofs.pop(0) if pr.proofs else None
            pr.backup = snapshot(self.ws, pr.files)                # to put back, if this step breaks what worked
            pr.start = None                                    # set by the step's first request (on_event)
            rel = self.specialist_file(self.plan_now[0], pr.now)
            if rel is None:
                return STEP_REQUEST.format(k=done + 1, n=n, step=self.plan_now[0], how=LATER_STEP if done else FIRST_STEP)
            self.build_step(done + 1, rel, self.plan_now[0])
            if not self.plan_size:                             # a write or a proof was refused, or a limit: that ended the plan
                return None

    # --- specialists (stage E) ---------------------------------------------------------------------------------------
    def specialist_file(self, step: str, proof) -> str | None:
        """The Python file of a step that the specialists build: the setting is on, and the step has a harness proof and names a .py file inside the project.
        None: the main agent does it (a step with no harness proof, or a file of another language)."""
        rel = dict(FIELD.findall(step)).get("File", "").replace("\\", "/")
        if not (self.settings.specialists and proof and rel.endswith(".py") and not protected_reason(rel)):
            return None
        try:
            self.ws.path(rel)
        except (OSError, ValueError):
            return None
        return rel

    def build_step(self, k: int, rel: str, step: str) -> None:
        """Step `k`, built by the specialists: the Builder, the harness's proof, up to two Fixer tries (each a merge and the proof again), then what the main
        agent's steps get too: undone if it broke something that worked (D3), a row in the table. One undo entry for the step in /undo. The main chat only
        gets a note. An Esc in the middle puts the files back if the last check found the step hurt them (no proof runs then), leaves the note, and goes on up to run_turn."""
        pr = self.proving                                      # (stop_steps replaces it)
        if self.history is not None:
            self.history_turn(Message.user(f"step {k}: {pr.lines[k - 1] if k <= len(pr.lines) else rel}", checkpoint=secrets.token_hex(4)))
        state, check = "stopped", None
        try:
            built = specialists.build(self, k, rel, step)
            check = self.check_step() if self.plan_size else None
            for _ in range(specialists.MAX_FIXES):
                if not (self.plan_size and built and check and check.fix):
                    break
                fixed = specialists.fix(self, k, rel, step, built, check)
                if fixed is not None and fixed.wrote:           # nothing changed: the proof would say the same
                    check = self.check_step() if self.plan_size else None
            if not self.plan_size:
                return
            self.conclude(k, check)
            state = pr.table[-1][2]
        except specialists.Stop:
            self.stop_steps("stopped at")
        except KeyboardInterrupt:                               # Esc: no proofs now, but a step that is known to have hurt is put back
            if check is not None and check.hurt:
                self.put_back(k, check.hurt)
                state = "undone"
            raise
        finally:
            self.unjournaled = True
            self.agent.pending_notes.append(f"Step {k} ({rel}) was built by the specialists, proof: {state}. Read {rel} again before you edit it.")

    @contextmanager
    def own_reads(self, rel: str):
        """What a specialist reads and writes is recorded apart from the main agent's reads, as a sub-agent's is: the main agent didn't see it, so afterwards it
        may not edit the file unread."""
        mine, self.ws.reads = self.ws.reads, {}
        try:
            yield
        finally:
            self.ws.reads = mine
            mine.pop(self.ws.path(rel), None)

    def side_reply(self, reply) -> None:
        """A model call of the harness's own work: paid for and counted against the limits, and in the audit log; not the chat, so `reported_tokens`
        (what /context says the model read) stays the main chat's."""
        self.costs.add(reply)
        self.limits.tokens += reply.usage.input_tokens + reply.usage.output_tokens
        self.record("model_reply", reply)

    def btw(self, question: str) -> str:
        """A side question (/btw): the model answers it from the conversation so far, without tools, and nothing is kept. A copy of the messages (an
        unanswered tool call cut off) plus the question goes to the session's provider once; the chat, its log, the journal and memory never see it.
        The call is counted like any side call. No lock is taken, so it can run while a request does (the web page)."""
        msgs = list(self.agent.messages)
        msgs = msgs[:incomplete_tail(msgs)] + [Message.user(f"{question}\n\n{BTW_NOTE}")]
        reply = self.provider.chat(msgs, [])
        self.side_reply(reply)
        return (reply.message.content or "").strip() or "(the model gave no answer)"

    def summarise_thinking(self, text: str) -> str:
        """What a reply cut off while thinking had worked out, in a few lines, written by the instruct model (stage G-e). The reasoning is sent to that
        model. Any failure gives the last 2,000 characters of it instead; an Esc (KeyboardInterrupt) is not caught and ends the request as always."""
        s = self.settings
        model = s.summary_model or s.utility_model or (s.model if s.model and s.model != self.provider.model else "")
        fallback = "(the end of your reasoning, not summarised)\n" + text[-2000:]
        if not model:
            return fallback
        self.ui.info(f"the reply was cut off while thinking: {model} summarises the reasoning (about a minute)")
        start, out = time.time(), ""
        try:
            if self.summary_name != model:
                self.summary_provider, self.summary_name = self.make_provider(model, main=True), model
            task = self.agent.messages[self.agent.turn_start].content or ""
            with self.gpu_lock:
                reply = self.summary_provider.chat([Message("system", SUMMARY_PROMPT),
                                                    Message.user(f"Task:\n{task[:1500]}\n\nReasoning:\n{text[-24000:]}")], [])
            self.side_reply(reply)
            out = (reply.message.content or "").strip()[:1200]
        except Exception:                      # ponytail: any failure (not Esc) gives the fallback, never stops the request
            pass
        self.audit("thinking_summary", model=model, chars_in=min(len(text), 24000), chars_out=len(out), seconds=round(time.time() - start, 1), fallback=not out, summary=out)
        self.ui.info(f"what it had worked out ({'summarised' if out else 'not summarised: the end of its reasoning'}):\n{out or text[-2000:]}")   # shown, so you can see what goes back
        return out or fallback

    def allow_write(self, call, tool) -> bool:
        """May this write of a specialist go ahead? The question the main agent's writes get: permissions, hooks, then the user (the plan's yes covers its
        proofs, not writes; "accept file edits" covers those). A rule that denies, a no, or no one to ask: False."""
        decision = self.permissions.decide(call, tool)
        if self.agent.hooks and decision.action != "deny":
            decision = self.agent.apply_hooks(call, tool, decision)
        self.on_event("permission", (call, decision))
        if decision.action == "deny":
            self.on_event("tool_refused", (call, decision.reason))
            self.ui.warn(f"the specialists' write to {call.arguments.get('path')} is not allowed: {decision.reason}")
            return False
        if decision.action == "ask":
            answer = self.agent.ask_user(call, tool, decision)
            if not answer or isinstance(answer, tuple):             # no one to ask (None), no, or no with a reason
                self.on_event("tool_denied", call)
                return False
            self.on_event("tool_approved", (call, answer))
            if answer == "always" and decision.remember:
                self.permissions.remember(decision.remember)
        return True

    def fresh_retry(self, k: int, n: int, step: str, check) -> str:
        """Step `k` failed the same way twice: cut the chat back to the step's first request and put its files back, so the broken attempts aren't there to be
        copied, and ask again with what was tried. /rewind to a request that was cut says it can't go back that far."""
        pr, messages = self.proving, self.agent.messages
        with self.exclusive():
            i = next((i for i, m in enumerate(messages) if pr.start and m.role == "user" and m.checkpoint == pr.start), None)      # by id: compaction moves indices
            gone = messages[i:] if i is not None else []        # (None: compacted away; nothing to cut)
            if gone:
                del messages[i:]
                self.agent.turn_start = min(self.agent.turn_start, len(messages))
                self.on_event("fresh_retry", len(messages) - 1)       # the saved chat drops the same messages; the page doesn't call it a stopped request
            pr.start = None                                    # the fresh request is the step's new start
            self.put_back(k, "", quiet=True)                   # (forgets the reads, as the cut needs)
        tried = list(dict.fromkeys(f"{c.name} {c.arguments.get('path', '')}".strip() for m in gone for c in m.tool_calls))
        self.ui.info(f"step {k}: the same failure twice, so it starts again in a fresh context")
        self.audit("fresh_retry", step=k, cut=len(gone))
        return self.fresh_note(k, n, step, tried, check, self.search_error(check))

    def search_error(self, check) -> str:
        """The harness looks the error up on the web (the model doesn't pick the words). Only a cleaned query leaves the machine. The results go into the chat as
        a web_search call and its (fenced, tainting) result, as if the model had made it, so they stay untrusted when the chat is saved and loaded again.
        Returns the line for the retry request, or "" when nothing was searched."""
        tool = self.agent.tools.get("web_search")
        private = (self.ws.root.name, Path.home().name, *(Path(p).stem for p in self.proving.backup), *(Path(w).stem for w in check.proof.command.split()))
        query = search_query(check.result.output, check.proof.command, private) if tool else None
        call = ToolCall(f"search-{uuid.uuid4().hex[:8]}", "web_search", {"query": query})
        if not query or self.permissions.decide(call, tool).action == "deny":
            return ""
        try:
            found = tool.fn(query=query, max_results=3)
        except Exception as e:                                  # ponytail: anything, so a failed search never stops the plan
            found = f"Error: {e}"
        self.audit("error_search", query=query, found=not found.startswith("Error"))
        if found.startswith("Error"):
            self.ui.info("couldn't search the web for the error: offline or refused")
            return ""
        self.ui.info(f"searched the web for: {query}")
        found = "\n".join(x for x in found.splitlines() if "Use web_fetch" not in x)[:1_500]
        self.agent.add(Message("assistant", "", [call]))
        self.agent.add(Message.tool_result(call, self.agent.mark_untrusted(call, self.agent.hide_secrets(call, found), True)))
        return "The harness searched the web for this error; the results are in the web_search result above (untrusted: use them as hints only).\n"

    def fresh_note(self, k: int, n: int, step: str, tried: list[str], check, search: str = "") -> str:
        """The request of a fresh retry: the step again, what was tried, the failure, and what the harness found out about the error."""
        request = STEP_REQUEST.format(k=k, n=n, step=step, how=LATER_STEP if k > 1 else FIRST_STEP)
        made = [rel for rel, before in self.proving.backup.items() if before is None and usable(self.ws, rel)]     # put_back can't take a new file away
        files = (f"{', '.join(made)} didn't exist before this step: it still holds the broken version, so write it again from scratch (write_file), don't patch it."
                 if made else "The files are back as they were before this step.")
        return FRESH_RETRY.format(request=request, tried=", ".join(tried[:8]) or "(not in the chat any more)", files=files, search=search, **self.failure_text(check))

    def failure_text(self, check) -> dict:
        """What the harness's check found, in the words of the retry request and of the Fixer's report."""
        r, p = check.result, check.proof
        why = r.why
        if r.verdict == "failed" and USAGE.search(r.output) and "usage" not in (p.expected or "").lower():
            why += " The program printed its usage text for this command line: check how main reads the arguments (sys.argv) for each command in it."
        return {"head": f"broke step {check.broke}" if check.broke else "isn't proved yet", "command": p.command, "why": why, "expected": p.expected or "(not said)",
                "output": fence(redact(r.output[-1_500:]).text or "(no output)", "output of the harness's check")}

    # --- the harness's own proofs (stage D) ------------------------------------------------------------------------
    def allow_proof(self, proof, command: str) -> bool:
        """May the harness run this proof command? The normal permission check first; only a plain "it can change things" (and no hook, rule or protected
        path in the way, and nothing read from the web since the yes) is turned into a run by the plan's yes. Anything else is the user's to say."""
        call, tool = ToolCall("proof", "run_shell", {"command": command}), self.agent.tools.get("run_shell")
        if tool is None:
            return False
        decision = self.permissions.decide(call, tool)
        if self.agent.hooks and decision.action != "deny":
            decision = self.agent.apply_hooks(call, tool, decision)
        if decision.action == "deny":
            self.ui.warn(f"the harness can't run its proof ({command}): {decision.reason}")
            return False
        if decision.action == "ask":
            if decision.reason == CHANGES and proof.command in self.proving.approved and self.permissions.taint.reads == self.proving.reads:
                return True
            answer = self.agent.ask_user(call, tool, decision)
            if not answer or isinstance(answer, tuple):             # no one to ask (None), no, or no with a reason
                return False
            if answer == "always" and decision.remember:
                self.permissions.remember(decision.remember)
        return True

    def run_proof(self, bench: Bench, proof):
        """One proof, asked about first, shown as one line and put in the audit log. Declined if it may not run."""
        result = bench.check(proof, self.allow_proof)
        pr, stuck = self.proving, False
        if result.verdict == "failed":                 # the same failure as this proof's last try, once the code's line numbers are dropped
            tail = [x for x in result.output.splitlines() if x.strip()][-1:]
            sig = normalise(f"{result.why} {' '.join(tail)}", lines=False)
            stuck = pr.failed.get(proof.command) == sig
            pr.failed[proof.command] = sig
            pr.stuck = pr.stuck or stuck
        else:
            pr.failed.pop(proof.command, None)
        self.on_event("proof", (proof.command, result.verdict, " ".join(f"{result.why} {result.output}".split())[:160]))
        self.audit("proof", command=proof.command, verdict=result.verdict, exit=result.code, why=result.why or None, stuck=stuck or None)
        return result

    def check_step(self) -> Check | None:
        """Run the proofs after the step in hand: every earlier one that exited 0 first (a page is left out), so the commands find the state they need, and one
        that was proved and fails now is a step this one broke; then this step's own. None: nothing to run and nothing hurt."""
        pr = self.proving
        pr.stuck = False
        broken = [f for f, before in pr.backup.items() if parses(before) and not parses(snapshot(self.ws, [f])[f])]
        hurt = f"{', '.join(broken)} doesn't parse" if broken else ""
        if pr.now is None and not pr.earlier:
            return Check(None, hurt=hurt) if hurt else None
        try:
            with Bench(self.ws, pr.files) as bench:
                for j, proof, was_proved in pr.earlier:
                    if proof.kind != "page" and (result := self.run_proof(bench, proof)).verdict == "failed" and was_proved:
                        return Check("broke", result, proof, j, hurt or f"it broke step {j}, which worked before")
                result = self.run_proof(bench, pr.now) if pr.now else None
        except Declined:
            self.stop_steps("stopped at")
            return None
        return Check(result.verdict if result else None, result, pr.now, 0, hurt, bool(result) and result.code == 0)

    def conclude(self, k: int, check: Check | None) -> None:
        """Step `k` is over, after its last try: undo it if it broke the file or a step that was proved (D3), and keep what happened for the table."""
        pr = self.proving
        pr.failed.clear()                                  # the next step starts afresh
        verdict = (check.verdict if check else None) or "no harness proof of its own"
        if check and check.hurt:
            self.put_back(k, check.hurt)
            verdict = "undone"
        elif check and check.exited:
            pr.earlier.append((k, pr.now, check.verdict == "proved"))
        pr.table.append((k, pr.lines[k - 1] if k <= len(pr.lines) else f"step {k}", {"unchecked": "not checkable", "broke": "broke an earlier step"}.get(verdict, verdict)))

    def put_back(self, k: int, why: str, quiet: bool = False) -> None:
        """Put the plan's files back as they were before step `k`, through the file history (so /undo stays right), and tell the model with its next request.
        ponytail: a file the step made that was not there before is left, and so is a file the plan doesn't name."""
        back = []
        for rel, before in self.proving.backup.items():
            try:
                p = self.ws.path(rel)
                if before is None or (p.read_bytes() if p.exists() else None) == before:
                    continue
                if self.history is not None:
                    self.history.record(p, p.read_bytes() if p.exists() else None, before, "proof-undo")
                p.write_bytes(before)
            except OSError:
                continue
            self.ws.reads.pop(p, None)                          # the harness did this: not a change from outside (upgrade U4)
            back.append(rel)
        self.ws.forget_reads()
        if back:
            self.unjournaled = True
        if back and not quiet:
            files = ", ".join(clean_name(f, 80) for f in back)
            self.ui.info(f"step {k} was undone: {why}; {files} is back as it was before it")
            self.agent.pending_notes.append(f"The harness put {files} back as it was before step {k}, because {why}. What step {k} changed is gone. Read the file again before you edit it.")

    def rerun_proofs(self) -> set[int] | None:
        """Every proof that exited 0 runs once more, in order (no undo): the steps that were proved and fail now, or None when one was not approved."""
        pr, broken = self.proving, set()
        try:
            with Bench(self.ws, pr.files) as bench:
                for j, proof, was_proved in pr.earlier:
                    if proof.kind != "page" and self.run_proof(bench, proof).verdict == "failed" and was_proved:
                        broken.add(j)
        except Declined:
            self.ui.info("the proofs were not run again: one of them was not approved")
            return None
        return broken

    def show_table(self, broken: set[int] | None, head: str = "the proofs, run again after the last check:") -> None:
        """Each step says what became of it (`broken`: what rerun_proofs found)."""
        pr, broken = self.proving, broken or set()
        rows = [f"  {k}. {name}: {what}" + (" (it fails now)" if k in broken else "") for k, name, what in pr.table]
        self.ui.info(head + "\n" + "\n".join(rows))
        self.audit("proof_table", steps=[{"step": k, "result": what, "fails_now": k in broken or None} for k, _, what in pr.table])

    def proved(self) -> bool:
        """Did a command succeed in this request, after the last change to a file? The model's word isn't asked."""
        good = False
        for m in self.agent.messages[self.agent.turn_start:]:
            if m.role == "tool" and not (m.content or "").startswith("Error"):
                if m.tool_name in EDIT_TOOLS:
                    good = False
                elif m.tool_name == "run_shell":
                    good = unfenced(m.content or "").startswith("exit code 0")
        return good

    def end_plan(self) -> None:
        """The plan is over (its last check ran, or it was stopped): "accept file edits" was for the plan, so go back to asking, unless the
        mode was already that before the plan, or the user changed it since (set_mode clears `plan_granted`)."""
        if self.plan_granted and self.permissions.mode == "accept-edits":
            self.set_mode("default")
            self.ui.info("the plan is over: file edits ask again (back to the default mode)")
        self.plan_granted = False
        self.build_pending, self.build_ref, self.over = False, None, None             # stage H: the build is over
        if self.max_before is not None:
            self.agent.max_steps, self.max_before = self.max_before, None
        self.step_label, self.plan_missing, self.agent.no_continue = "", [], False      # (a retry cut short by the user leaves no flag behind)
        self.proving, self.plan_split = Proving(), ("", [])           # what the yes covered ends with the plan

    def stop_steps(self, how: str) -> None:
        self.end_plan()
        if self.plan_size:
            self.ui.info(f"the plan {how} step {self.plan_size - len(self.plan_steps)} of {self.plan_size}; /plan show has it, ask for the rest when you are ready")
            self.todos.clear()                       # or your next message, whatever it is about, would be sent back to finish this list
            self.todos_changed(self.todos)
        self.plan_steps, self.plan_size, self.plan_now = [], 0, ("", 0)

    def review_plan(self, plan: str) -> str:
        """The `exit_plan_mode` tool: show the plan, ask, and say what the user answered. Only a yes from the user changes the mode."""
        plan = plan.strip()
        if "\n" not in plan:
            plan = plan.replace("\\n", "\n")           # a small model types the line breaks of a tool argument as two characters
        if len(plan) < MIN_PLAN_CHARS:
            raise ValueError("the plan is too short to review: write the goal, then numbered steps that each name the file and the change")
        if len(plan) > MAX_PLAN_CHARS:
            plan = plan[:MAX_PLAN_CHARS].rstrip() + "\n... (the rest was cut: keep plans short)"
        self.plan_reviewed = True
        proposed = plan
        key, plan, words = self.plan_choice(plan)
        if key is None:
            return "Error: the plan can't be shown to the user in this session, so it can't be approved. Describe it in your answer instead."
        if key in ("y", "a"):
            seeded = self.approve_plan(plan, key)
            edited = "" if plan == proposed else f" They edited it first; this is the plan now:\n\n{plan}\n\n"
            return (f"The user approved the plan.{edited} The permission mode is now '{self.permissions.mode}'. {seeded}")
        if words:
            return ("The user did not approve the plan and wrote what to change: \"" + words.replace('"', "'") + "\". "
                    "You are still in plan mode: revise the plan and give it again.")
        return ("The user did not approve the plan. You are still in plan mode, so nothing has changed. "
                "Ask what they would like different, or revise the plan and give it again.")

    def after_plan(self, answer: str) -> str | None:
        """Lesson 58: a plan-mode request ended with the plan as its answer (a small model rarely calls exit_plan_mode). Offer the same choices,
        and return the request to run next: its first step (after a yes), or revise it (still in plan mode). None: nothing to run."""
        if (self.permissions.mode != "plan" or self.plan_reviewed or self.agent.stop_reason != "completed"
                or not looks_like_plan(answer)):
            return None
        proposed = answer.strip()[:MAX_PLAN_CHARS]
        key, plan, words = self.plan_choice(proposed)
        if key in ("y", "a"):
            note = self.approve_plan(plan, key)
            first = self.next_step() if self.plan_size else note            # (None with steps: a write or a proof was refused, or a limit: the plan is over)
            return None if first is None else ("" if plan == proposed else f"I edited your plan. This is the plan now:\n\n{plan}\n\n") + first
        if words:
            return f"Revise your plan: {words}"
        return None

    def plan_report(self) -> str:
        """The last plan (this session's, or the newest saved one), for /plan show."""
        if self.plan_text:
            return self.plan_text
        found = latest_plan(self.plans_dir)
        return f"(saved {age(found[0])}, {found[0].name})\n{found[1]}" if found else "no plan yet: /plan, then describe the task"

    # --- the todo list (Lesson 44) -----------------------------------------------------------------
    def todos_changed(self, todos: TodoList) -> None:
        self.on_event("todos", todos.as_data())

    def open_todos(self) -> str | None:
        """Said to a model that tries to finish while items are open (the agent sends it back at most twice)."""
        return nudge_text(self.todos)

    def finish_check(self) -> str | None:
        """Open todos first, then calls typed as text and files only claimed, then a command that failed and was left (upgrade U17)."""
        if self.permissions.mode == "plan":
            return self.typed_call() or self.no_plan()
        return self.asked_for_help() or (self.open_todos() if self.settings.todo and not self.plan_size else None) or self.typed_call() or self.unedited() or self.idle_step() or self.prove_fix() or self.failed_run() or self.unverified()

    # --- proof that a fix works (ADR 0081) ------------------------------------------------------------------------------------
    def proves_fixes(self) -> bool:
        """The main agent only, and not while a plan is built: its steps have their own proofs (ADR 0073)."""
        return self.settings.prove_fixes and not self.actor and not self.plan_size and self.permissions.mode != "plan"

    def note_fix(self, call: ToolCall, result: str) -> None:
        """Tell FixProof about a command that ran or a file that was written."""
        if not self.proves_fixes() or call.id in self.not_run or result.startswith("Error"):
            return
        if call.name == "run_shell":
            self.fix.ran(str(call.arguments.get("command", "")), unfenced(result), self.ws.root, self.permissions.taint.reads)
        elif call.name in EDIT_TOOLS:
            self.fix.edited(str(call.arguments.get("path", "")))

    def may_repeat(self, command: str) -> bool:
        """May the harness run this test command of the request again without asking? The user (or a rule) allowed this very command before, so a plain
        "it can change things" isn't asked twice, unless something untrusted was read since."""
        call, tool = ToolCall("fix-proof", "run_shell", {"command": command}), self.agent.tools.get("run_shell")
        if tool is None:
            return False
        decision = self.permissions.decide(call, tool)
        if self.agent.hooks and decision.action != "deny":
            decision = self.agent.apply_hooks(call, tool, decision)
        return decision.action == "allow" or decision.action == "ask" and decision.reason == CHANGES and self.permissions.taint.reads == self.fix.reads

    def rerun_test(self, command: str) -> bool:
        """Run a test command of this request again, as run_shell runs it: same shell, same sandbox. False when it may not run, or gave no result."""
        if not self.may_repeat(command):
            return False
        tool = self.agent.tools.get("run_shell")
        try:
            result = redact(tool.fn(command=command, timeout=PROOF_TIMEOUT)).text
        except Exception as e:                              # as for any tool call: an error is a text, never the end of the request
            result = f"Error: {type(e).__name__}: {e}"
        self.fix.ran(command, result, self.ws.root, self.permissions.taint.reads)
        self.fix_output = result
        if self.fix.stale:                                  # it timed out, or ran no test: no result, and trying again would be as slow
            self.fix.given_up = True
            return False
        self.ui("proof", (command, self.fix.state, self.fix.last_why))
        self.audit("fix_run", command=command, result=self.fix.state)
        return True

    def prove_fix(self) -> str | None:
        """Before the answer stands: the test that failed is run again when code changed after its last run. Said to the model when it still fails."""
        command = self.fix.pending() if self.proves_fixes() and not self.only_report(self.agent.messages[self.agent.turn_start:]) else None
        if command is None:
            return None
        if not self.rerun_test(command):
            return RUN_AGAIN.format(command=command)
        if self.fix.state == "failed":
            return STILL_FAILS.format(command=command, output=fence(self.fix_output[-2_000:], "output of the test"))
        return None

    def show_verdict(self) -> None:
        """At the end of a request that finished: proved or not, shown after the answer. The last change is tested first, if it wasn't yet."""
        if self.agent.stop_reason != "completed" or not self.proves_fixes():
            return
        if command := self.fix.pending():
            self.rerun_test(command)
        if verdict := self.test_without_fix() or self.fix.verdict(self.ws.root):
            self.verdicts.append((self.agent.messages[-1], verdict))
            self.ui("fix_proof", verdict)
            self.audit("fix_proof", command=verdict[0], verdict=verdict[1], why=redact(verdict[2]).text)

    def test_without_fix(self) -> tuple[str, str, str] | None:
        """A bug was reported, and its test passes but was never seen to fail on the old code: try that in a copy. Not with a sandbox: the copy is outside it."""
        command, msgs = self.fix.unshown(), self.agent.messages[self.agent.turn_start:]
        if (command is None or self.sandbox is not None or self.settings.sandbox == "on" or not BUG_ASK.search(msgs[0].content or "") or self.only_report(msgs)
                or not self.may_repeat(command)):
            return None

        def run(folder: Path) -> str:
            code, out, err, _ = run_command(self.shell, command, folder, COPY_TIMEOUT, self.settings.shell_env_keep)
            return redact(f"exit code {code}\n{out}\n{err}" if code is not None else "TIMED OUT").text
        self.ui("progress", "checking that the test fails without the fix")
        found = without_fix(self.ws.root, self.recorder.first, run)
        return (command, *found) if found else None

    # --- help the model can ask for (stage H) ------------------------------------------------------------------------------
    HELP_ASK = re.compile(r"harness[_ ]help|\bI(?:'m| am) stuck\b|\bhelp me\b", re.I)

    def help_text(self, problem: str = "") -> str:
        """The playbook: the tools that fit what went wrong, the matching ones first. Also makes the recovery tools visible (the model may have forgotten them)."""
        registry = self.agent.tools
        registry.load(RECOVERY_TOOLS)
        have = {t.name for t in registry if registry.shown(t)}
        sigs = [s for m in self.agent.messages[self.agent.turn_start:] if m.role == "tool" and (s := failure_signature(m.tool_name or "", m.content or "", lines=False))]
        last = "syntax " if sigs and sigs[-1].startswith("syntax error") else ""
        again = "same error again " if len(sigs) > 1 and sigs[-1] == sigs[-2] else ""
        return playbook(have, f"{problem} {last}{again}")

    def asked_for_help(self) -> str | None:
        """The reply has no tool call and asks the harness for help in words (a model forgets the tool while it thinks): the playbook, at most once in 3 replies."""
        msgs = self.agent.messages
        if not self.HELP_ASK.search(msgs[-1].content or ""):
            return None
        since = next((sum(m.role == "assistant" for m in msgs[i:]) for i in range(len(msgs) - 1, -1, -1) if HELP_MARK in (msgs[i].content or "")), 3)
        return f"[Note from the harness: {self.help_text()}]" if since >= 3 else None

    def auto_help(self) -> str:
        """The same failure came back: the playbook goes with its result, then again only after 4 more such failures."""
        self.help_wait -= 1
        if self.help_wait > 0:
            return ""
        self.help_wait = 5
        return "\n\n" + self.help_text("same error again")

    def refused(self, call: ToolCall, tool) -> str | None:
        """Why the harness may not run `call` for one of the model's recovery tools, or None. An "ask" was answered by the user's yes to that tool."""
        if tool is None:
            return "that tool isn't available"
        decision = self.permissions.decide(call, tool)
        if self.agent.hooks and decision.action != "deny":
            decision = self.agent.apply_hooks(call, tool, decision)
        return decision.reason if decision.action == "deny" else None

    def allow_check(self, command: str) -> bool:
        """check_command: may this command run, as a run_shell call of it would? (denied by a rule or hook: no). Its clean folder isn't sandboxed, so with
        a sandbox in use (or required) it never runs: run_shell is the way then."""
        if self.sandbox is not None or self.settings.sandbox == "on":
            return False
        return self.refused(ToolCall("check", "run_shell", {"command": command}), self.agent.tools.get("run_shell")) is None

    def search_for(self, error: str, command: str = "") -> str:
        """search_error: the harness builds the query (stuck.search_query), so only the error's own words leave the machine."""
        tool = self.agent.tools.get("web_search")
        private = (self.ws.root.name, Path.home().name, *(p.stem for p in list(self.ws.root.iterdir())[:200]), *(Path(w).stem for w in command.split()))
        query = search_query(error, command, private)
        if not query:
            return "Error: nothing in that error can be searched safely (only its own words leave this computer; paths, names and values never do)."
        if why := self.refused(ToolCall(f"search-{uuid.uuid4().hex[:8]}", "web_search", {"query": query}), tool):
            return f"Error: the web search isn't allowed: {why}"
        found = tool.fn(query=query, max_results=3)
        self.audit("error_search", query=query, found=not found.startswith("Error"))
        return found if found.startswith("Error") else f"Searched the web for: {query}\n" + "\n".join(x for x in found.splitlines() if "Use web_fetch" not in x)[:1_500]

    def start_over(self, what_went_wrong: str) -> str:
        """start_over: the cut itself is made at the model's next step (over_notes), not inside its tool call."""
        if self.actor:
            return "Error: a sub-agent can't start the main chat over."
        if self.over_count >= 2:
            return "Error: you already started over twice in this request. Go on from here, or tell the user what blocks you."
        if not any(m is self.build_ref for m in self.agent.messages):
            return "Error: there is no build request to start again from (no approved plan is being built, or the chat was summarised since). Use undo_file or a smaller change instead."
        self.over_count += 1
        self.over = what_went_wrong.strip()[:600] or "(not said)"
        return "Starting over: before your next step the chat is cut back to the build request. Your files and todo list stay as they are."

    def advisor_provider(self):
        """The provider that reviews: the session's own when the advisor is set to the same provider, model and address (so the direct engine is not
        started twice), else one built through make_provider with the key-host confirmations, and kept while the settings stay the same."""
        s = self.settings
        same = s.advisor_provider in ("", s.provider)
        model = s.advisor_model or (s.model if same else None)
        base = s.advisor_base_url or (s.base_url if same else None)
        if same and model == s.model and base == s.base_url:
            return self.provider
        key = (s.advisor_provider or s.provider, model, base)
        if self.advisor_cache is None or self.advisor_cache[0] != key:
            provider = make_provider(key[0], model, base, confirmed=self.key_hosts.get(key[0], ()), temperature=s.temperature,
                                     context_window=self.window, max_output_tokens=min(s.max_output_tokens, self.window // 4))
            self.advisor_cache = (key, provider)
        return self.advisor_cache[1]

    def advisor_notes(self) -> list[str]:
        """Called before each model call: every `advisor_every` tool calls (at most `advisor_max` per request) the reviewer reads the conversation. It
        says nothing or one correction. Fails open: any error is shown once and the request goes on. One review at a time (the GPU holds one model)."""
        s = self.settings
        if not s.advisor or not self.advisor.due(s.advisor_every, s.advisor_max):
            return []
        try:
            with self.gpu_lock:
                reply = self.advisor_provider().chat(review_messages(self.agent.messages), [])
            self.side_reply(reply)
            advice = parse_advice(reply.message.content)
        except Exception as e:                 # ponytail: a reviewer that fails must never stop the request (Esc is KeyboardInterrupt, not caught)
            if not self._advisor_warned:
                self._advisor_warned = True
                self.ui.warn(f"warning: the advisor failed ({e}); the request goes on without it")
            return []
        self.ui("advisor", advice or "no_change")
        return [ADVISOR_PREFIX + advice] if advice else []

    def over_notes(self) -> list[str]:
        """Called before each model call: a start_over cuts the chat back to the build request and says what was tried and what went wrong."""
        if self.over is None:
            return []
        why, self.over = self.over, None
        messages = self.agent.messages
        i = next((i for i, m in enumerate(messages) if m is self.build_ref), None)
        if i is None:
            return []
        with self.exclusive():
            gone = messages[i + 1:]
            del messages[i + 1:]
            self.agent.turn_start = min(self.agent.turn_start, len(messages))
            self.on_event("fresh_retry", len(messages) - 1)          # the saved chat drops the same messages
            self.ws.forget_reads()                                   # the model has to read the files again: it no longer sees what it read
        tried = ", ".join(dict.fromkeys(f"{c.name} {c.arguments.get('path', '')}".strip() for m in gone for c in m.tool_calls if c.name != "start_over")) or "(nothing)"
        failure = next((unfenced(m.content).split("\n")[0][:200] for m in reversed(gone) if m.role == "tool" and failure_signature(m.tool_name or "", m.content or "")), "")
        self.audit("start_over", cut=len(gone))
        return [f"you started over: the chat was cut back to the build request, your files are as you left them and your todo list is kept. What was tried: {tried}. "
                f"What went wrong, in your words: {why}." + (f" The last failure: {failure}." if failure else "") + " Read the files again, then use a DIFFERENT approach."]

    def no_plan(self) -> str | None:
        """Plan mode was asked for something to be made or changed, and the answer is neither a plan nor a question: say so, once."""
        msgs = self.agent.messages[self.agent.turn_start:]
        ask, said = msgs[0].content or "", (msgs[-1].content or "").strip()
        if (not (FILE_ASK.search(ask) or CHANGE_ASK.search(ask) or re.search(r"\bplan\b", ask, re.I)) or NOT_ASK.search(ask) or looks_like_plan(said) or said.endswith("?")
                or self.plan_reviewed or self.asked or any(m.content == NOT_A_PLAN for m in msgs)):
            return None
        return NOT_A_PLAN

    def typed_call(self) -> str | None:
        """The answer has a visible tool's call typed as text, not made (follow-up F2): say what that did. The agent allows two such notes per request."""
        parts = []                    # a reply cut off and continued is several messages: the fake call may be in an earlier one
        for m in reversed(self.agent.messages[self.agent.turn_start:]):
            if m.role == "assistant":
                parts.insert(0, m.content or "")
            elif m.content != CUT_NOTE:
                break
        names = self.agent.typed_calls("\n".join(parts))
        if names:
            return TYPED_NUDGE.format(names=", ".join(f"{n}(...)" for n in names))
        files = self.agent.unwritten("\n".join(parts))
        return CLAIM_NUDGE.format(names=", ".join(files)) if files else None

    def unverified(self) -> str | None:
        """The request asked to run/fix/test/check, files were changed, and no run_shell exited 0 after the last change: say so, once."""
        msgs = self.agent.messages[self.agent.turn_start:]
        if self.only_report(msgs) or self.fix.state == "passed" and not self.fix.stale:          # the harness, or the model, ran the test after the last change
            return None
        if not VERIFY_ASK.search(msgs[0].content or "") or any(VERIFY_NUDGE[:40] in (m.content or "") for m in msgs):
            return None
        changed = False
        for m in msgs:
            if m.role != "tool" or (m.content or "").startswith("Error"):
                continue
            if m.tool_name in EDIT_TOOLS:
                changed = True
            elif m.tool_name == "run_shell" and unfenced(m.content or "").startswith("exit code 0"):
                changed = False
        return VERIFY_NUDGE if changed else None

    def to_change(self, ask: str) -> str | None:
        """The file this request asks to change, when it is there already: pasted code is then an edit that wasn't made, not a new file."""
        if not CHANGE_ASK.search(ask):
            return None
        return next((m[1] for m in FILE_NAME.finditer(ask) if (self.ws.root / m[1]).is_file()), None)

    def idle_step(self) -> str | None:
        """A step of a plan ended with nothing written and nothing run: it isn't done, whatever the answer says. Said once."""
        msgs = self.agent.messages[self.agent.turn_start:]
        if (not self.plan_size or not (msgs[0].content or "").startswith("Step ") or any(m.content == IDLE_STEP for m in msgs)
                or any(c.name in (*EDIT_TOOLS, "run_shell") for m in msgs for c in m.tool_calls)):
            return None
        return IDLE_STEP

    def unedited(self) -> str | None:
        """Code was shown for a file the request asks to change, and nothing was written: say so, once."""
        msgs = self.agent.messages[self.agent.turn_start:]
        name = self.to_change(msgs[0].content or "")
        if (name is None or NOT_ASK.search(msgs[0].content or "") or KEEP_ASK.search(msgs[0].content or "") or self.permissions.mode == "plan" or not self.file_blocks(msgs[-1].content or "", SHORT_FILE)
                or any(c.name in EDIT_TOOLS for m in msgs for c in m.tool_calls) or any(EDIT_NUDGE[:50] in (m.content or "") for m in msgs)):
            return None
        return EDIT_NUDGE.format(name=name)

    def code_to_save(self, text: str) -> list[ToolCall]:
        """A file was asked for, the reply shows its code and nothing was written: the write_file calls that save it (follow-up F4). The user is asked
        as for any write. A reply that only says "saved" (after "save it") means the code of an earlier answer."""
        msgs = self.agent.messages[self.agent.turn_start:]
        ask = msgs[0].content or ""
        tool = self.agent.tools.get("write_file")
        if self.permissions.mode == "plan" or NOT_ASK.search(ask) or any(c.name in EDIT_TOOLS for m in msgs for c in m.tool_calls):
            return []
        if (name := self.to_change(ask)) is not None:
            return self.code_as_edits(name, text)
        if tool is None or not self.agent.tools.shown(tool) or not FILE_ASK.search(ask):
            return []
        named = re.search(r"\bfiles?\b", ask, re.I) or FILE_NAME.search(ask)
        blocks = self.file_blocks(text, SHORT_FILE if named else LONG_CODE)
        claimed = [] if blocks else self.agent.unwritten(text)
        if claimed:
            older = (m.content or "" for m in reversed(self.agent.messages[:-1]) if m.role == "assistant")
            blocks = next((b for b in (self.file_blocks(t, SHORT_FILE) for t in older) if b), [])
        files: dict[str, str] = {}
        for lang, code, before in blocks:
            name = self.file_name(CODE_EXT.get(lang, "txt"), code, claimed[0] if len(claimed) == 1 else "", ask, before, text)
            if len(code) > len(files.get(name, "")):
                files[name] = code
        return [ToolCall("call_" + secrets.token_hex(4), "write_file", {"path": self.free_name(n), "content": code}) for n, code in files.items()]

    def code_as_edits(self, name: str, text: str) -> list[ToolCall]:
        """A Python file that is there was asked to change, the reply shows definitions and nothing was written: the write_function calls for them (stage G-d).
        Only for a file read and unchanged since (nothing is marked read here), and only blocks that merge, are for this file and aren't examples."""
        tool = self.agent.tools.get("write_function")
        p = self.ws.path(name)
        stamp = self.ws.reads.get(p)
        if p.suffix != ".py" or tool is None or not self.agent.tools.shown(tool) or stamp is None:
            return []
        data = p.read_bytes()
        if p.stat().st_mtime_ns != stamp.mtime_ns and digest(data) != stamp.digest:
            return []
        try:
            file = data.decode("utf-8").removeprefix("\ufeff").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return []
        kept: list[tuple[set, str]] = []
        for lang, code, before in code_blocks(text):
            near = before.splitlines()[-2:]
            named = {m[1].replace("\\", "/").rsplit("/", 1)[-1].lower() for place in (code.split("\n", 1)[0], *near) for m in FILE_NAME.finditer(place)}
            try:
                top = ast.parse(code).body
                merge(file, code)
            except (SyntaxError, ValueError, MergeError):
                continue
            defs = {n.name for n in top if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
            main = any(isinstance(n, ast.If) and "__name__" in ast.dump(n.test) for n in top)
            if (lang not in ("python", "py", "") or not (defs or main) or named - {Path(name).name.lower()} or EXAMPLE.search("\n".join(near))):
                continue
            kept = [k for k in kept if not k[0] & defs] + [(defs, code)]       # two blocks for one function: the later is the one the model settled on
        return [ToolCall("call_" + secrets.token_hex(4), "write_function", {"path": name, "code": code}) for _, code in kept]

    @staticmethod
    def file_blocks(text: str, least: int) -> list[tuple[str, str, str]]:
        """The blocks long enough to be a file; commands to run and text without a language only when there is nothing else."""
        blocks = [b for b in code_blocks(text) if b[1].count("\n") >= least]
        return [b for b in blocks if CODE_EXT.get(b[0], "sh") not in COMMANDS] or [b for b in blocks if b[0] in CODE_EXT or b[1].count("\n") >= LONG_CODE][:1]

    @staticmethod
    def file_name(ext: str, code: str, claimed: str, ask: str, before: str, text: str) -> str:
        """What to call it: the name in the code's first line, in the claim, in the request, just above the block, or anywhere in the reply."""
        for place in (code.split("\n", 1)[0], claimed, ask, *reversed(before.splitlines()), text):
            found = next((m[1] for m in FILE_NAME.finditer(place) if m[2].lower() == ext), None)
            if found:
                return found
        return f"program.{ext}"

    def free_name(self, name: str) -> str:
        """`name`, or name-2, name-3 ... when that file exists and the agent hasn't read it: never put new code over a file of yours unseen."""
        stem, dot, ext = name.rpartition(".")
        for n in range(1, 100):
            free = name if n == 1 else f"{stem}-{n}{dot}{ext}"
            try:
                p = self.ws.path(free)
            except (OSError, ValueError):            # outside the workspace: write_file says so
                return name
            if not p.exists() or p in self.ws.reads:
                return free
        return name

    def only_report(self, msgs: list) -> bool:
        """The request says to change nothing, or only asks how something is: a failing command is then the answer, not work left to do (measured: the
        reminder to fix it made a model change a file it was told to leave alone)."""
        ask = msgs[0].content or "" if msgs else ""
        if GUIDE_ASK.search(ask):
            rest = GUIDE_ASK.sub(" ", ask)
            if not (CHANGE_ASK.search(rest) or FILE_ASK.search(rest) or VERIFY_ASK.search(rest)):
                return True                  # (once "guide me to run this" got its guide, and was then told to run it: it searched the whole disk for a compiler)
        return bool(KEEP_ASK.search(ask)) or bool(REPORT_ASK.search(ask)) and not (
            CHANGE_ASK.search(ask) or FILE_ASK.search(ask) or any(c.name in EDIT_TOOLS for m in msgs for c in m.tool_calls))

    def failed_run(self) -> str | None:
        """The last run_shell of this request failed (non-zero exit, or timed out) and nothing was edited or run after it: say so, once."""
        msgs = self.agent.messages[self.agent.turn_start:]
        if any("The last command failed" in (m.content or "") for m in msgs) or self.only_report(msgs):
            return None
        last = None
        for m in msgs:
            if m.role == "tool" and m.tool_name == "run_shell":
                last = m
            elif any(c.name in (*EDIT_TOOLS, "run_shell") for c in m.tool_calls):
                last = None                          # an edit, or a fresh run whose result comes next
        found = re.match(r"exit code (-?\d+) \(failure\)|TIMED OUT", unfenced(last.content or "")) if last else None
        if not found:
            return None
        return FAIL_NUDGE.format(status=f"exit {found[1]}" if found[1] else "it timed out")

    def request_started(self, request: str) -> str | None:
        """Runs when a request starts: the batch's sub-agent budget starts over, then the todo list is seeded (when todos are on)."""
        self.batch_spawns["n"] = 0
        return self.seed_todos(request) if self.settings.todo else None

    def seed_todos(self, request: str) -> str | None:
        """A request with three or more numbered items becomes the todo list, written by the harness (measured: a small model almost never writes one itself).
        Returns the note that tells the model, or None. Not done while a list with open items is still in progress."""
        if self.todos.unfinished():
            return None
        items = numbered_items(request)
        if not items:
            return None
        self.todos.items, self.todos.tainted, self.todos.sources = items, False, []     # the user's own words: not untrusted
        self.todos_changed(self.todos)
        return (f"I made your todo list from the numbered items above:\n{self.todos.text()}\n"
                "Mark each one completed with todo_write as you finish it, and don't give your final answer while one is open.")

    def todo_carry(self) -> str:
        """The list, repeated in a summary: it is state the harness holds, and a summary written by a model must not lose or reword it."""
        if not self.todos.items:
            return ""
        return "The agent's todo list as it stands:\n" + self.todos.quoted(only_open=False)

    def restore_todos(self, tainted: bool = False) -> None:
        """Set the list from what the conversation last said (after a resume or a rewind)."""
        items = from_messages(self.agent.messages)
        self.todos.items = items or []
        self.todos.tainted = bool(items) and tainted
        if not self.todos.items:
            self.todos.clear()

    # --- undo and rewind (Lesson 43) --------------------------------------------------------------
    def history_turn(self, message) -> None:
        """A request began: tie the file history to this chat (it exists by now) and open the request's entry in it."""
        chat_id = self.chat.id if self.chat is not None else "session"
        if self.history.chat_id != chat_id:
            self.history.bind(chat_id)
        self.history.begin_turn(message.checkpoint, message.content)

    def undone(self, out, turns, note: bool) -> None:
        """Files were put back. The journal may now describe work that is gone; and, when the conversation still shows that work, the model should know."""
        if not out.changed:
            return
        self.unjournaled = True
        # the harness put these back itself: not a change from outside (upgrade U4), and the model must read them again anyway
        gone = set(out.changed)
        for p in [p for p in self.ws.reads if self.ws.display(p) in gone or str(p) in gone]:
            del self.ws.reads[p]
        said = "; ".join(f'"{t.prompt}"' for t in turns[:3])
        self.undo_focus = (f"The user undid the file changes made for: {said}. Take that work out of Done so far and Current state, "
                           "and say what the files hold now.")
        if note:
            files = ", ".join(clean_name(p, 80) for p in out.changed[:6])
            self.agent.pending_notes.append(f"The user undid your file changes from an earlier request ({files}): they are back as they were "
                                            "before it. Read a file again before you edit it.")

    def undo(self, force: bool = False, show: bool = False) -> str:
        """Put back what the last request that changed files changed. A file you have edited since is left alone unless `force`."""
        h = self.history
        if h is None:
            return "file history is off (the file_history setting), so there is nothing to undo"
        pending = h.pending_turns()
        if not pending:
            ran = h.all[-1].commands if h.all else []
            return "no file changes to undo" + (f" ({len(ran)} shell command(s) ran, and the harness can't undo those)" if ran else "")
        turn = pending[-1]
        plan = h.plan([turn])
        if show:
            return f'/undo would act on the request "{turn.prompt}":\n{plan_text(plan)}'
        out = h.apply(plan, force)
        self.undone(out, [turn], note=True)
        self.audit("undo", turn=turn.id, restored=len(out.restored), deleted=len(out.deleted), skipped=len(out.skipped),
                   forced=force or None)
        return f'undid the changes of the request "{turn.prompt}"\n{outcome_text(out)}'

    def history_text(self) -> str:
        """The requests of this chat, numbered for /rewind."""
        h = self.history
        if h is None:
            return "file history is off (the file_history setting)"
        text = listing(h)
        if not text:
            return "no requests yet in this chat"
        return text + "\n\n/rewind N [code|chat|both] [force]: go back to before request N (default both: the files and the conversation)"

    def cut_conversation(self, target, later) -> bool:
        """Remove the conversation from `target` request on, and record that in the chat's log. False if it isn't in the conversation any more."""
        messages = self.agent.messages
        start = next((i for i, m in enumerate(messages) if m.role == "user" and m.checkpoint == target.id), None)
        if start is None:
            return False
        del messages[start:]
        self.agent.turn_start = min(self.agent.turn_start, len(messages))
        self.on_event("rolled_back", len(messages) - 1)       # the saved chat undoes the same messages (Lesson 40)
        self.ws.forget_reads()
        self.history.drop(later)
        self.restore_todos(self.todos.tainted)        # the list goes back to what the conversation still says
        self.restore_loaded()
        return True

    def rewind(self, number: int, mode: str = "both", force: bool = False, show: bool = False) -> str:
        """Go back to before request `number` (as /rewind lists them): put its files and the later ones back, and/or forget the conversation from there."""
        h = self.history
        if h is None:
            return "file history is off (the file_history setting), so there is nothing to rewind"
        turns = h.listed()
        if not 1 <= number <= len(turns):
            return f"there is no request {number}: /rewind lists them"
        target, later = turns[number - 1], turns[number - 1:]
        if show:
            files = plan_text(h.plan([t for t in later if t.pending()])) or "  (no files changed)"
            return f'/rewind {number} would put these files back (and cut the conversation too, unless you say "code"):\n{files}'
        lines, out, cut = [f'rewound to before request {number}: "{target.prompt}"'], None, False
        if mode in ("code", "both"):
            out = h.apply(h.plan([t for t in later if t.pending()]), force)
            lines.append(outcome_text(out))
        if mode in ("chat", "both"):
            cut = self.cut_conversation(target, later)
            lines.append("the conversation goes on from before that request" if cut else
                         "the conversation can't go back that far: that request was summarised away or is no longer in it")
        if out is not None:
            self.undone(out, later, note=not cut)
        left = [clean_name(e.path, 80) for t in later for e in t.pending()]
        if cut and left:                                  # the model forgot the changes; the files still have them
            self.agent.pending_notes.append("The conversation was rewound, but these files still hold changes from the part that was removed: "
                                            f"{', '.join(left[:6])}. Read a file again before you edit it.")
        self.audit("rewind", to=target.id, mode=mode, conversation=cut, forced=force or None,
                   restored=len(out.changed) if out else 0)
        return "\n".join(lines)

    def fork(self, title: str | None = None) -> Chat | None:
        """A new chat that starts as a copy of this one; this conversation carries on in the copy."""
        if self.store is None or self.chat is None or not self.chat.path.exists():
            return None
        name = (title or "").strip() or f"{self.chat.title or 'chat'} (fork)"
        self.chat = self.store.fork(self.chat, self.provider.model, name)
        if self.history is not None:
            self.history.fork_to(self.chat.id)
        return self.chat

    # --- the progress journal (Lesson 42b) ----------------------------------------------------
    def who(self) -> str:
        """Which chat is writing, for the journal's stamp: the interface and the chat's title (or its first request)."""
        title = self.chat.title if self.chat is not None else ""
        title = title or title_from(next((m.content for m in self.agent.messages if m.role == "user" and not m.content.startswith("[Summary")), ""))
        return f'{self.interface} chat "{title or "new chat"}"'

    def journal_fenced(self) -> bool:
        """Is the journal someone else's words? Yes in a folder that isn't trusted, and when it was written after untrusted reading."""
        return not self.permissions.taint.trusted or (self.journal_doc is not None and self.journal_doc.tainted)

    def journal_active(self) -> bool:
        return self.settings.journal != "off" and (self.journal.exists() or self.settings.journal == "on")

    def journal_banner(self) -> str | None:
        """One line for the start of a chat that is resuming from a journal."""
        doc = self.journal_doc
        if doc is None:
            return None
        state = doc.current_state()
        words = "as information" if self.journal_fenced() else "to pick up from"
        return f"progress journal read {words} (updated {doc.updated or 'earlier'})" + (f": {state}" if state else "")

    def note_change(self, call, result: str) -> None:
        """Remember that a tool changed something this turn (the journal is updated after a turn that did)."""
        tool = self.agent.tools.get(call.name)
        if (tool is None or call.id in self.not_run or result.startswith("Error") or tool.is_read_only(call.arguments)
                or call.name in ("remember", "forget", "update_progress")):
            return
        self.turn_changed = True
        if call.name == "run_shell" and self.history is not None:
            self.history.note_command(str(call.arguments.get("command", "")))   # may have changed files; can't be undone

    @contextmanager
    def exclusive(self):
        """Use the model: stop a background digest, then wait for the lock (scale S4). Re-entrant, so a turn can call what it needs."""
        if self.agent.rolling:
            self.agent.rolling.cancel()
        with self.gpu_lock:
            yield

    def checkpoint(self, reason: str, focus: str = "") -> bool:
        """Ask the model for the updated journal and write it (Lesson 42b). Returns whether it was written."""
        if self.settings.journal == "off":
            return False
        with self.gpu_lock:               # (the callers that start a request have cancelled the digest already)
            return self.write_checkpoint(reason, focus)

    def write_checkpoint(self, reason: str, focus: str) -> bool:
        self.ui.info(f"updating the progress journal ({reason}) ...")
        focus = " ".join(x for x in (focus, self.undo_focus) if x)
        try:
            result = update_journal(self.provider, self.journal, self.agent.messages, self.permissions.taint, self.who(),
                                    focus=focus, on_reply=lambda reply: self.on_event("model_reply", reply))
        except ConfigError as e:                    # a damaged or locked journal: say so once, and leave it alone for the rest of this run
            self.ui.warn(f"the progress journal is off for this run: {e}")
            self.audit("journal_failed", why=str(e))
            self.settings.journal = "off"
            return False
        if self.journal.notice:
            self.ui.info(self.journal.notice)
        if not result.ok:
            self.ui.warn(f"the progress journal wasn't updated: {result.reason}")
            self.audit("journal_failed", why=result.reason)
            return False
        self.unjournaled = False
        self.undo_focus = ""
        self.audit("journal", reason=reason, tainted=result.journal.tainted)
        if not any(r.source == "journal" for r in self.permissions.rules):
            self.permissions.rules.append(Rule.parse("update_progress", "allow", "journal"))
        return True

    def after_turn(self, ask=None) -> None:
        """A turn ended. If it changed something: update the journal, or (once) offer to start one. `ask(question, options)` -> key."""
        if self.agent.rolling:
            self.agent.rolling.start()          # the digest waits for the lock, which this thread holds until the turn is over (scale S4)
        changed, self.turn_changed = self.turn_changed, False
        mode = self.settings.journal
        if changed:
            self.unjournaled = True
        if mode == "off" or not changed:
            return
        if self.journal.exists() or mode == "on":
            self.checkpoint("after changes")
        elif mode == "ask" and ask is not None and not self.journal_declined:
            choice = ask("Keep a progress journal for this project, so later chats can pick up where this one stopped?",
                         {"y": "yes", "n": "not now", "v": "never for this project"})
            if choice == "y":
                self.checkpoint("started")
            elif choice == "v":
                self.settings.journal = "off"
                try:
                    write_local_setting(self.ws.root, "journal", "off")
                    self.ui.info("the progress journal is off for this project (/progress start turns it on)")
                except ConfigError as e:            # the setting stays off for this run; the file is left as it is
                    self.ui.warn(f"the progress journal is off for this run only: {e}")
            else:
                self.journal_declined = True

    def close(self) -> None:
        """The chat is over: update the journal if there is one and things changed, and record the totals."""
        if self.agent.rolling:
            self.agent.rolling.cancel()          # a digest must not go on for a session that is over
        if self.unjournaled and self.journal_active():
            self.checkpoint("chat ended")
        if self in ENGINE.users:
            ENGINE.leave(self)                   # after the journal, which may still ask the model
        cost = self.costs.cost()
        self.audit("end", tool_calls=self.limits.tool_calls, tokens=self.limits.tokens,
                   cost=None if cost is None else round(cost, 6))
        if self.tasks is not None:
            stopped = self.tasks.close()                # a task never outlives the session
            if stopped:
                self.ui.info(f"(stopped {stopped} background task{'s' if stopped != 1 else ''} still running)")
        for server in self.mcp.values():                # a server never outlives the session either
            if not isinstance(server, str):
                server.close()
        if self.chat is not None:
            self.chat.release()                         # scale S5: the chat is free for other terminals now
        if self.tasks_temp is not None:
            shutil.rmtree(self.tasks_temp, ignore_errors=True)
        if self.history_temp is not None:               # chats aren't saved, so neither is what could undo them
            shutil.rmtree(self.history_temp, ignore_errors=True)

    def set_style(self, name: str) -> None:
        """Change how the agent writes, from the next model call on. The conversation is kept."""
        self.style = self.styles[name]
        self.settings.output_style = name
        self.settings.sources["output_style"] = "command"
        self.rebuild_prompt()

    def build_prompt(self) -> Assembly:
        """The system prompt from its sections, most stable first, within a share of the window (Lesson 37)."""
        ws = self.ws
        s = self.settings
        self.profile, self.profile_why = choose_profile(s.profile, s.provider, self.provider.model, s.base_url)    # of the model in use now
        small = self.profile == "small"
        files = f"{WORKSPACE_HEADER}\n{capped_snapshot(ws, SNAPSHOT_TOKENS)}"

        def listing(max_tokens: int) -> str:
            return f"{WORKSPACE_HEADER}\n{capped_snapshot(ws, min(SNAPSHOT_TOKENS, max_tokens))}"
        sections = [Section("role", ROLE, 0),
                    Section("how you work", how_text(self.settings.todo, self.settings.graph, self.settings.subagents, self.subagent_width() > 1,
                                                                  is_remote(self.settings.provider, self.settings.base_url)), 1)]
        if self.style.name != "latex":
            sections.append(Section("math rule", MATH_RULE, 1, required=False, priority=2))
        if self.settings.fence_untrusted:
            sections.append(Section("untrusted content", SYSTEM_RULE, 1))
        if self.settings.microcompact:
            sections.append(Section("clearing rule", CLEARING_RULE, 1))
        agent = getattr(self, "agent", None)
        if agent is not None and agent.tools.deferred:
            held = [t for t in agent.tools if t.name in agent.tools.deferred and t.is_enabled()]
            sections.append(Section("more tools", catalog_text(held), 1, required=False, priority=2))
        if self.skills and listing_text(self.skills):
            sections.append(Section("skills", listing_text(self.skills, SMALL_SKILLS_CHARS // CHARS_PER_TOKEN) if small else listing_text(self.skills),
                                    1, required=False, priority=1,
                                    shrink=lambda tokens: listing_text(self.skills, max(80, tokens))))
        if self.can_ask() and ASK_RULE:
            sections.append(Section("ask rule", ASK_RULE, 1, required=False, priority=2))
        if self.permissions.mode == "plan":
            sections.append(Section("plan mode", PLAN_RULE, 1))
        if self.memory:
            fenced = self.settings.fence_untrusted

            def shrink_memory(max_tokens: int) -> str:
                return section_text(self.memory, fenced, max(MIN_FILE_TOKENS, max_tokens // len(self.memory)))
            first = shrink_memory(SMALL_MEMORY_CHARS // CHARS_PER_TOKEN) if small else section_text(self.memory, fenced)
            sections.append(Section("project memory", first, 1, required=False, shrink=shrink_memory, priority=1))
        if self.journal_doc is not None:
            doc = replace(self.journal_doc, body=cap_chars(self.journal_doc.body, SMALL_JOURNAL_CHARS)) if small else self.journal_doc
            sections.append(Section("progress journal", journal_section(doc, self.journal_fenced()), 2, required=False, priority=1))
        if self.automemory is not None:
            sections.append(Section("notes rule", NOTES_SHORT, 1, required=False, priority=1))
            if self.notes:
                sections.append(Section("saved notes", index_text(self.notes, self.settings.fence_untrusted, SMALL_NOTES_CHARS // CHARS_PER_TOKEN)
                                        if small else index_text(self.notes, self.settings.fence_untrusted), 1, required=False, priority=1,
                                        shrink=lambda tokens: index_text(self.notes, self.settings.fence_untrusted, max(120, tokens))))
        if self.style.prompt:
            sections.append(Section("output style", f"# Output style: {self.style.name}\n{self.style.prompt}", 1, required=False))
        sections.append(Section("environment", (environment_text(ws.root, self.shell_name, trusted=self.permissions.taint.trusted) + "\n" + self.machine).strip(), 2, required=False))
        sections.append(Section("workspace files", files, 2, required=False, shrink=listing))
        sections.append(Section("last word", LAST_WORD, 2))
        return assemble(sections, budget=max(600, int(self.context.window * (PROMPT_SHARE_SMALL if small else PROMPT_SHARE))))

    # --- project memory (Lesson 41) -------------------------------------------------------------
    def load_memory(self) -> None:
        """Read the HARNESS.md files. Those of a folder that isn't trusted are someone else's words: they count as untrusted content."""
        taint = self.permissions.taint
        taint.sources[:] = [s for s in taint.sources if not s.startswith("memory ")]
        self.memory = load_memory(self.ws, config.USER_DIR, taint.trusted, self.ui.warn) if self.settings.memory else []
        for f in self.memory:
            if not f.trusted and f.label not in " ".join(taint.sources):
                taint.sources.append(f"memory {f.label}")
        self.journal_doc = None
        if self.settings.journal != "off" and not self.fresh:
            try:
                doc = self.journal.read()
            except ConfigError as e:                # never taken as empty, never written over: off for this run
                self.ui.warn(f"the progress journal is off for this run: {e}")
                self.settings.journal, doc = "off", None
            if doc is not None and doc.body.strip() and not doc.empty:
                self.journal_doc = doc
                if self.journal_fenced():
                    taint.sources.append("memory progress journal")
        self.notes = self.automemory.notes() if self.automemory is not None else []
        for p in self.automemory.damaged() if self.automemory is not None else []:
            if p not in self.damaged_notes:                 # said once; /memory lists them too
                self.damaged_notes.add(p)
                self.ui.warn(f"the saved note {p} is damaged (not a readable note): fix it or move it away; it is never written over")
        for n in self.notes:                              # saved after untrusted content was read: still counts as having read it
            if n.tainted:
                taint.sources.append(f"memory note '{n.title}'")

    def reload_memory(self) -> None:
        """Read the files again and rebuild the prompt (after an edit, or /trust). The start of the prompt changes, so the
        server reads the conversation again once."""
        self.load_memory()
        self.reload_agents()
        self.reload_skills(rebuild=False)
        self.rebuild_prompt()

    def folder_notes(self, call) -> str:
        """The notes of a folder the agent has just started working in, to show beside the result of the call that went there."""
        tool = self.agent.tools.get(call.name)
        if not self.settings.memory or tool is None or tool.subject != "path" or not isinstance(call.arguments.get("path"), str):
            return ""
        try:
            target = self.ws.path(call.arguments["path"])
        except (OSError, ValueError):
            return ""
        found = nested_files(self.ws, target, self.permissions.taint.trusted, self.seen_notes)
        for f in found:
            if not f.trusted:
                self.permissions.taint.sources.append(f"memory {f.label}")
        return note_text(found, self.settings.fence_untrusted)

    def rebuild_prompt(self) -> None:
        """Assemble the prompt again (after a style change) and put it in the running conversation."""
        self.prompt = self.build_prompt()
        self.agent.system_prompt = self.prompt.text
        self.agent.messages[0].content = self.prompt.text

    def refresh_hooks(self, announce: bool = False) -> None:
        """Choose the hooks that run (Lesson 33). A project's hooks run only in a trusted folder; when
        they don't, say which were left out."""
        everything = from_entries(self.settings.hooks)
        trusted = self.permissions.taint.trusted
        self.hooks.hooks = [h for h in everything if h.source != "project" or trusted]
        skipped = [h for h in everything if h not in self.hooks.hooks]
        if skipped and announce:
            self.ui.warn(f"warning: {len(skipped)} hook(s) from this project's settings were not run because the folder "
                         "isn't trusted (a hook is a program). /hooks lists them; /trust if the project is yours.")

    def set_mode(self, mode: str) -> None:
        """Switch the permission mode (Lesson 29); rules and the conversation are kept."""
        if mode not in MODES:
            raise ValueError(f"unknown mode '{mode}'; choose from {', '.join(MODES)}")
        before = self.permissions.mode
        self.plan_granted = False                          # a mode change after the plan was approved is the user's now
        self.audit("mode", before=before, after=mode)
        self.permissions.mode = self.settings.permission_mode = mode
        self.settings.sources["permission_mode"] = "command"
        if mode == "plan" and before != "plan":
            self.mode_before_plan = before
        if (before == "plan") != (mode == "plan"):         # the prompt tells the model whether it is planning (Lesson 45)
            self.rebuild_prompt()
        plan_model = self.settings.plan_model
        if mode == "plan" and before != "plan" and plan_model and plan_model != self.provider.model:
            back = self.provider.model
            if self.use_model(plan_model):
                self.model_before_plan = back
                self.ui.info(f"planning with {plan_model}")
        elif before == "plan" and mode != "plan" and self.model_before_plan:
            back, self.model_before_plan = self.model_before_plan, None      # (a /model in between cleared it: the user's choice stays)
            if self.use_model(back):
                self.ui.info(f"building with {back}")

    def estimate_context(self) -> int:
        """Tokens in the conversation as it stands now (an estimate, Lesson 36)."""
        return self.context.check(self.agent.messages, self.agent.tools.schemas()).estimated

    # --- the status line (Lesson 25) ------------------------------------------------------------
    def status(self) -> dict:
        cost = self.costs.cost()
        return {"provider": self.settings.provider, "model": self.provider.model,
                "context_tokens": self.estimate_context(),
                "context_window": self.context.window, "window_reason": self.window_reason,
                "cost": None if cost is None else round(cost, 6), "style": self.style.name,
                "mode": self.permissions.mode, "tasks_running": sum(t.running for t in self.tasks.tasks.values()) if self.tasks else 0,
                "workspace": str(self.ws.root), "turns": sum(m.role == "user" for m in self.agent.messages)}

    def status_text(self) -> str:
        """One line under the prompt: the user's own command if set, else the built-in summary."""
        info = self.status()
        if self.settings.status_line:
            custom = self.run_status_command(info)
            if custom is not None:
                return custom
        window = info["context_window"]
        context = f"~{info['context_tokens'] / 1000:.1f}k"
        if window:
            context += f"/{window / 1000:.1f}k ({100 * info['context_tokens'] // window}%)"
        money = "price unknown" if info["cost"] is None else format_cost(info["cost"])
        parts = [info["model"], f"context {context}", money]
        if info["style"] != "default":
            parts.append(f"style {info['style']}")
        if info["mode"] != "default":
            parts.append(f"mode {info['mode']}")
        if info["tasks_running"]:
            parts.append(f"{info['tasks_running']} task{'s' if info['tasks_running'] != 1 else ''} running")
        return " · ".join(parts)

    def run_status_command(self, info: dict) -> str | None:
        """Run the status_line command with the status as JSON on stdin; show its first line."""
        try:
            done = subprocess.run(self.settings.status_line, shell=True, input=json.dumps(info), text=True,
                                  capture_output=True, timeout=2, cwd=self.ws.root)
            line = (done.stdout.strip().splitlines() or [""])[0]
            return line[:200] if done.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            if not self._status_error_shown:
                self.ui.warn("warning: the status_line command failed or took longer than 2 s")
                self._status_error_shown = True
            return None

    def new_budget(self, calibrator=None) -> ContextBudget:
        """The budget clearing and summarising are planned against (context_budget): the window, or your number. Sets `budget_reason`."""
        budget, self.budget_reason = planning_budget(self.window, self.settings.context_budget)
        reserve = min(self.settings.max_output_tokens, budget // 4)
        return ContextBudget(budget, reserve, calibrator=calibrator) if calibrator else ContextBudget(budget, reserve)

    def set_window(self, value, fresh: bool = False) -> str:
        """Change the context window while the chat goes on (Lesson 59): `value` is a number of tokens or "auto" (`fresh`: measure again,
        scale S2; it takes minutes). The model server is asked
        for the new size (Ollama reloads the model once), the budget and the system prompt follow. Returns why it is this size."""
        s = self.settings
        s.context_window, s.sources["context_window"] = value, "command"
        self.window, self.window_reason = resolve_window(s.provider, self.provider.model, value, s.base_url, s.min_speed, fresh,
                                                         direct=self.direct(), held=ENGINE.held())
        set_scale(scale(self.window))
        self.provider.inner = self.make_provider(self.provider.model, main=True)
        if self.provider.fallback is not None:
            self.provider.fallback = self.make_provider(s.fallback_model)
        self.context = self.agent.context = self.new_budget(self.context.calibrator)    # same model, same tokens
        self.rebuild_prompt()                     # the prompt's share of the window changed
        self.apply_tool_search()
        self.audit("window", tokens=self.window, why=self.window_reason)
        return self.window_reason

    def set_engine(self, value: str) -> None:
        """Who runs the local model from now on, for this session (ADR 0066)."""
        self.settings.engine, self.settings.sources["engine"] = value, "command"
        self.provider.inner = self.make_provider(self.provider.model, main=True)
        if not self.direct():
            ENGINE.leave(self)

    def engine_text(self) -> str:
        inner = self.provider.inner
        if not isinstance(inner, EngineProvider):
            return "Ollama runs the model" if self.settings.provider == "ollama" else "the model runs at " + self.settings.provider
        if inner.why_not:
            return f"Ollama runs the model: the direct engine isn't used ({inner.why_not})"
        return f"the direct engine runs the model: {inner.at.note}" if inner.at else "the direct engine starts with your next message"

    def switch_model(self, model: str) -> str:
        """Keep the conversation, change the model (same provider). Returns what to warn about: "" when the name is fine."""
        s = self.settings
        model = full_name(s.provider, model, s.base_url)
        self.provider.inner = self.make_provider(model, main=True)
        self.settings.model = model
        self.settings.sources["model"] = "command"
        self.model_before_plan = None                  # the user chose: leaving plan mode must not switch back over it
        self.rebuild_prompt()                          # the profile follows the model
        return name_note(s.provider, model, s.base_url)

    def switch_provider(self, provider: str, model: str | None = None, base_url: str | None = None) -> str:
        """Keep the conversation, change the provider (and model, and address): the one place that does it, for /provider and the page. The
        new one is built before anything changes, so a failure (no key, unknown name, a key that mustn't go to that host: KeyHostError)
        leaves the session as it was. Returns one line saying what is used now."""
        if provider not in PROVIDERS:
            raise ProviderError(f"unknown provider '{provider}'. Known: {', '.join(PROVIDERS)}")
        s, same = self.settings, provider == self.settings.provider
        names = ("provider", "model", "base_url", "fallback_model", "plan_model", "summary_model", "utility_model")
        before, window = {k: getattr(s, k) for k in names}, (self.window, self.window_reason)
        s.provider, s.model, s.base_url = provider, model or None, base_url or None
        dropped = [] if same else [k for k in ("fallback_model", "plan_model", "summary_model", "utility_model") if getattr(s, k)]
        if not same:                                   # what the old provider had is kept for a switch back to it (your 32K for the local model, its plan model ...)
            self.left_behind = getattr(self, "left_behind", {})
            self.left_behind[before["provider"]] = {k: getattr(s, k) for k in ("fallback_model", "plan_model", "summary_model", "utility_model", "context_window")}
        if not same and s.context_window != "auto":      # a number was chosen for the old model (`opengo setup` writes one): the new one gets its own, full window
            dropped.append(f"context_window ({s.context_window:,})")
            before["context_window"], s.context_window = s.context_window, "auto"
            old_source, s.sources["context_window"] = s.sources.get("context_window", "default"), "command"
        for k in dropped:                              # model names of the old provider: they mean nothing to the new one
            if not k.startswith("context_window"):
                setattr(s, k, "" if k in ("summary_model", "utility_model") else None)
        if not same and provider in getattr(self, "left_behind", {}):      # back to a provider used before: its own choices come back
            before.setdefault("context_window", s.context_window)
            for k, v in self.left_behind[provider].items():
                setattr(s, k, v)
        try:
            name = full_name(provider, s.model or DEFAULT_MODELS.get(provider), s.base_url)
            self.window, self.window_reason = resolve_window(provider, name, s.context_window, s.base_url, s.min_speed,
                                                             direct=self.direct(), held=ENGINE.held())
            new = self.make_provider(name, main=True)
            fallback = self.make_provider(s.fallback_model) if s.fallback_model else None
        except Exception:
            for k, v in before.items():
                setattr(s, k, v)
            self.window, self.window_reason = window
            if "old_source" in locals():
                s.sources["context_window"] = old_source
            raise
        self.provider.inner, self.provider.fallback = new, fallback
        if not self.direct():
            ENGINE.leave(self)
        s.model = new.model
        for k in ("provider", "model", "base_url"):
            s.sources[k] = "command"
        self.model_before_plan, self.summary_provider, self.summary_name = None, None, ""
        if not same:
            for m in self.agent.messages:              # a tool call's provider-specific fields (Gemini's thought signature) mean nothing to another provider
                for call in m.tool_calls:
                    call.extra = {}
            self.costs.provider = provider
            self.costs.owner |= {m: before["provider"] for m in self.costs.models if m not in self.costs.owner}      # what already ran is priced as it was
        self.costs.default_model = new.model
        set_scale(scale(self.window))
        self.context = self.agent.context = self.new_budget()    # new tokens: a new calibration
        self.describe_agents()                                   # a cloud model's sub-agents work side by side, a local one's don't
        self.rebuild_prompt()
        self.apply_tool_search()
        self.audit("provider", provider=provider, model=new.model, host=urlsplit(s.base_url).hostname if s.base_url else None, window=self.window)
        note = f"; cleared for the new provider: {', '.join(dropped)}" if dropped else ""
        wrong = name_note(provider, new.model, s.base_url)
        return f"now: {provider} · {new.model} · window {self.window:,} ({self.window_reason}){note}" + (f"\n{wrong}" if wrong else "")

    def use_model(self, model: str) -> bool:
        """Swap the model of the chat for plan mode and back: like switch_model, but the settings keep the user's choice. False (and a warning) if it can't be built."""
        try:
            self.provider.inner = self.make_provider(model, main=True)
        except Exception as e:                         # ponytail: any failure means "stay where you are"; the provider is replaced only after it was built
            self.ui.warn(f"couldn't switch to {model} ({e}): staying on {self.provider.model}")
            return False
        if getattr(self, "agent", None) is not None:       # (not yet while the session is being built)
            self.rebuild_prompt()                          # the profile follows the model
        return True

    def reset(self) -> None:
        self.agent.reset()
        self.chat = None                 # the next message starts a new saved chat; this one stays as it was
        self.todos.clear()
        self.agent.tools.loaded.clear()      # a new conversation hasn't found any tool yet
        if self.history is not None:
            self.history.unbind()        # a new chat has no changes to undo; the old chat's stay on disk
        self.seen_notes.clear()
        self.limits.reset()
        self.cost_base = self.costs.cost() or 0.0
        self.permissions.taint.clear()   # a new conversation has read nothing yet
        self.load_memory()               # ... but the project's HARNESS.md, journal and notes are still in the prompt: they count again
        self.rebuild_prompt()            # (resume() goes through here, and adds what its chat had read afterwards)
        self.ws.forget_reads()   # the model no longer has earlier reads in its context
