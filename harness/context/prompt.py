"""Lesson 37: assembling the system prompt from named sections.

A system prompt used to be one string with a placeholder. It now has several parts that change at
different rates, and the order is chosen for the model server's **prefix cache**: a server that has
already read the start of a prompt can skip it next time, but only up to the first character that
differs. So the parts that never change come first, then those that change when a setting does, then
those fixed for a session, and anything that changes every turn would come last.

    stability 0   the role and the rules                    never changes
    stability 1   untrusted-content rule, output style      changes when a setting or `/style` does
    stability 2   environment, workspace files, memory      fixed for a session

The prompt also has a **budget** (a share of the window). When the parts don't fit, the most volatile
trimmable part is shrunk first, and only then are optional parts dropped. What was shrunk or dropped is
recorded, so `/prompt` can say so.
"""
import datetime
import platform
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from harness import programs
from harness.context.hardware import ollama
from harness.context.tokens import estimate_tokens

SEPARATOR = "\n\n"
PROMPT_SHARE = 0.25                # the system prompt may use this share of the context window
STABILITY_NAMES = {0: "never", 1: "with a setting", 2: "per session"}
MIN_TRIM = 40                      # a section is not shrunk below this many tokens: drop it instead

# The "small" profile (setting `profile`): a small model reads a long prompt worse and has a small window, so the optional material
# gets less room. The role, the rules (how you work) and the last word are NOT touched: an earlier experiment showed that prompt text
# that differs by profile made a 4B model stop using tools. The tools offered don't change either, and tool_search isn't turned on for
# small: a model told only a tool's name didn't search for it (Session.apply_tool_search).
PROMPT_SHARE_SMALL = 0.15          # of the window, against 0.25: a 4B model on a 8K-32K window keeps more room for the conversation
SMALL_MEMORY_CHARS = 2_000         # HARNESS.md files together (the full profile allows 1,500 tokens each); a file keeps at least 150 tokens, so many files can pass it
SMALL_JOURNAL_CHARS = 1_500        # the progress journal's body (it has no limit in the full profile)
SMALL_NOTES_CHARS = 1_000          # the index of saved notes (full: 800 tokens)
SMALL_SKILLS_CHARS = 800           # the list of skills (full: 600 tokens)
CHARS_PER_TOKEN = 4                # to hand a character cap to the token-based shrinking that memory, notes and skills already have
SMALL_MODEL_BILLIONS = 8           # "auto" is small up to this many parameters; openclaw uses 20B, ours targets 4B GPUs
_sizes: dict[tuple, float | None] = {}


def cap_chars(text: str, limit: int) -> str:
    """`text` cut to `limit` characters, with a line saying how much was left out."""
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n(cut: {len(text) - limit:,} characters; read the file for the rest)"


def parameter_billions(base_url: str | None, model: str) -> float | None:
    """The model's size in billions of parameters from Ollama's /api/show ("4.0B", "500M"), or None when it doesn't say. Asked once per process."""
    key = (base_url, model)
    if key not in _sizes:
        text = str((ollama(base_url, "/api/show", {"model": model}).get("details") or {}).get("parameter_size", "")).strip().upper()
        unit = {"B": 1, "M": 0.001, "T": 1000}.get(text[-1:])
        try:
            _sizes[key] = float(text[:-1]) * unit if unit else None
        except ValueError:
            _sizes[key] = None
    return _sizes[key]


def choose_profile(setting: str, provider: str, model: str, base_url: str | None) -> tuple[str, str]:
    """("small" or "full", why) for the model in use now. "auto" is small for a local Ollama model of SMALL_MODEL_BILLIONS or fewer; a
    cloud provider, an unknown size or any error is full."""
    if setting != "auto":
        return setting, f"the profile setting is {setting}"
    if provider != "ollama":
        return "full", f"{provider} is a cloud provider"
    size = parameter_billions(base_url, model)
    if size is None:
        return "full", f"the size of {model} is unknown"
    if size <= SMALL_MODEL_BILLIONS:
        return "small", f"{model} is {size:.1f}B"
    return "full", f"{model} is {size:.1f}B, over {SMALL_MODEL_BILLIONS}B"


@dataclass
class Section:
    name: str
    text: str
    stability: int = 2                                # 0 never, 1 settings, 2 session (see the module docstring)
    required: bool = True                             # False: may be dropped when the prompt is over budget
    shrink: Callable[[int], str] | None = None        # a smaller version for a token budget (the workspace listing)
    priority: int = 0                                 # among optional sections of the same stability, higher is dropped later

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


@dataclass
class Part:
    name: str
    tokens: int
    stability: int
    note: str = ""          # "shrunk from 900", "dropped: over budget"


@dataclass
class Assembly:
    text: str
    parts: list[Part] = field(default_factory=list)
    budget: int | None = None

    @property
    def tokens(self) -> int:
        return sum(p.tokens for p in self.parts if "dropped" not in p.note)

    @property
    def over_budget(self) -> bool:
        return self.budget is not None and self.tokens > self.budget


def _smaller(section: Section, target: int) -> str | None:
    """Text from the section's `shrink` that costs fewer tokens than it does now, or None.

    `shrink` is only told roughly how many tokens to aim for (a listing turns that into a line count), so
    the first answer may be no smaller. Ask again for less, down to MIN_TRIM."""
    while target >= MIN_TRIM:
        text = section.shrink(target)
        if estimate_tokens(text) < section.tokens:
            return text
        target = min(int(target * 0.9), target - 1)         # a little less each time: a coarse step cuts more than needed
    return None


def assemble(sections: list[Section], budget: int | None = None) -> Assembly:
    """Join the sections, most stable first, within `budget` tokens (None: no limit)."""
    ordered = sorted((s for s in sections if s.text.strip()), key=lambda s: s.stability)   # stable sort: keeps the given order
    current = [Section(s.name, s.text, s.stability, s.required, s.shrink, s.priority) for s in ordered]
    notes: dict[str, str] = {}
    original = {s.name: s.tokens for s in current}

    def total() -> int:
        return sum(s.tokens for s in current) + estimate_tokens(SEPARATOR) * max(0, len(current) - 1)

    while budget is not None and total() > budget:
        over = total() - budget
        # shrink the most volatile section that can still shrink
        candidates = [s for s in current if s.shrink and s.tokens > MIN_TRIM and notes.get(s.name) != "at minimum"]
        candidates.sort(key=lambda s: -s.stability)
        if candidates:
            s = candidates[0]
            smaller = _smaller(s, max(MIN_TRIM, s.tokens - over))
            if smaller is None:                              # it can't get smaller
                notes[s.name] = "at minimum"
                continue
            s.text = smaller
            notes[s.name] = f"shrunk from {original[s.name]:,}"
            continue
        optional = [s for s in current if not s.required]
        if not optional:
            break                                             # only required parts are left; report the overshoot
        victim = max(optional, key=lambda s: (s.stability, -s.priority, s.tokens))
        current.remove(victim)
        notes[victim.name] = "dropped: over budget"
    parts = [Part(s.name, s.tokens, s.stability, notes.get(s.name, "")) for s in current]
    parts += [Part(name, original[name], next(x.stability for x in ordered if x.name == name), note)
              for name, note in notes.items() if note.startswith("dropped")]
    return Assembly(SEPARATOR.join(s.text for s in current), parts, budget)


# --- the environment section ----------------------------------------------------------------------

def git_summary(root: Path, timeout: float = 2.0) -> str | None:
    """`branch main, 3 changed files`, or None when this isn't a git work tree (or git isn't there)."""
    try:
        # one call: the first line names the branch (also in a repository with no commits yet), the rest are changes
        status = subprocess.run(programs.git("status", "--porcelain", "--branch"), cwd=root, capture_output=True, stdin=subprocess.DEVNULL, text=True,
                                timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = status.stdout.splitlines()
    if status.returncode != 0 or not lines or not lines[0].startswith("## "):
        return None
    head = lines[0][3:]
    if head.startswith("HEAD (no branch)"):
        branch = "detached HEAD"
    else:
        branch = head.removeprefix("No commits yet on ").removeprefix("Initial commit on ").split("...")[0]
    changed = len([line for line in lines[1:] if line.strip()])
    return f"branch {branch}, " + (f"{changed} changed file{'s' if changed != 1 else ''}" if changed else "no changes")


def git_branch(root: Path) -> str | None:
    """The branch from .git/HEAD of the workspace or a parent (a `.git` file points at a worktree's folder); a hash when detached.
    Read directly: git may not be on the PATH."""
    for folder in (root, *root.parents):
        git = folder / ".git"
        try:
            if git.is_file():                                            # a worktree or submodule: "gitdir: PATH"
                line = git.read_text(encoding="utf-8").strip()
                if line.startswith("gitdir:") and line[7:].strip().startswith(("//", "\\\\")):
                    return None                                              # a network share: asking the file system would contact it
                git = folder / line[len("gitdir:"):].strip() if line.startswith("gitdir:") else git
            if git.exists():
                head = (git / "HEAD").read_text(encoding="utf-8").strip()
                return head.removeprefix("ref: refs/heads/") if head.startswith("ref:") else head[:7] or None
        except (OSError, ValueError):                   # unreadable, or not text (UnicodeDecodeError)
            return None
    return None


def environment_text(root: Path, shell_name: str, today: datetime.date | None = None, git: bool = True,
                     trusted: bool = True) -> str:
    """Facts the model can't know: today's date, the system and shell commands run in, the git state."""
    today = today or datetime.date.today()
    lines = ["# Environment", f"Date: {today.isoformat()}", f"System: {platform.system()} ({platform.machine()})",
             f"Shell for run_shell: {shell_name}"]
    if git and not trusted:                  # `git status` runs programs a project's .git/config names: until the folder is trusted, only the branch, read from .git/HEAD
        branch = git_branch(root)
        summary = f"branch {branch}" if branch else None
    else:
        summary = git_summary(root) if git else None
    if summary:
        lines.append(f"Git: {summary} (at session start)")
    return "\n".join(lines)
