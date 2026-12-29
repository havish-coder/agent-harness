"""Lesson 20: layered settings, and secrets kept out of them.

Settings come from several places. Later layers override earlier ones:

    defaults < user (~/.harness/settings.json) < project (<workspace>/.harness/settings.json)
             < local (<workspace>/.harness/settings.local.json) < environment (HARNESS_*) < flags

- user: your preferences on this machine, for every project
- project: shared with everyone who works on the project (commit it)
- local: your personal overrides for this project (never commit it)

Secrets (API keys) never go in settings files. They come from environment variables, which may
be loaded from a `.env` file (`~/.harness/.env`, then `<workspace>/.env`) that is never committed.
"""
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, fields
from pathlib import Path

from opengo import programs
from opengo.hooks import HookError, check_hooks
from opengo.mcp import check_servers
from opengo.providers.factory import KEY_NAMES, SEARCH_KEYS
from opengo.security.permissions import MODES, Rule, RuleError
from opengo.security.redact import register_secret
from opengo.security.sandbox import MODES as SANDBOX_MODES
from opengo.security.secrets import SECRET_VALUES
from opengo.security.trust import is_trusted

USER_DIR = Path(os.environ.get("HARNESS_HOME", Path.home() / ".harness"))
SECRET_KEY_NAMES = re.compile(r"(api[_-]?key|secret|token|password)", re.IGNORECASE)


class ConfigError(Exception):
    """A settings file is invalid. The message names the file and the key."""


class DamagedFile(ConfigError):
    """A file that exists but can't be parsed. Never taken as empty, never written over (stage J)."""


class Busy(ConfigError):
    """A file another program holds open."""


def read_json(path: Path, kind: type = dict):
    """The JSON in `path` (a `kind`), or None when the file doesn't exist. Anything else wrong with it is an error: a locked file
    (Busy, after 3 tries) or one that doesn't parse or has another top-level type (DamagedFile, after a second look: a write may
    have been in flight). Only a missing file is empty."""
    path, bad = Path(path), 0
    for attempt in range(3):
        why = None
        try:
            data = json.loads(path.read_bytes().decode("utf-8"))
            if isinstance(data, kind):
                return data
            why = f"not a JSON {'object' if kind is dict else kind.__name__}"
        except FileNotFoundError:
            return None
        except OSError:
            if attempt == 2:
                raise Busy(f"{path} is locked by another program: try again") from None
        except ValueError as e:
            why = str(e)
        if why:
            bad += 1
            if bad == 2:
                raise DamagedFile(f"{path} is damaged ({why}): fix it or move it away; nothing was written to it")
        time.sleep(0.05)


def quarantine(path: Path) -> str:
    """Move a damaged file the harness can rebuild to <name>.damaged (replacing an older one); the sentence to tell the user."""
    try:
        os.replace(path, path.with_name(path.name + ".damaged"))
    except OSError:
        pass
    return f"{path} was damaged: moved to {path.name}.damaged and rebuilt"


def read_cache(path: Path, kind: type = dict):
    """read_json for a file the harness can rebuild (a cache): None when missing, locked or damaged. A damaged one is moved to
    <name>.damaged first and said so, once (to stderr: a cache has no window to speak in). Nothing is silently dropped."""
    try:
        return read_json(path, kind)
    except DamagedFile:
        print(quarantine(path), file=sys.stderr)
    except Busy:
        pass
    return None


def atomic_write(path: Path, text: str) -> None:
    """Write `text` to `path` whole or not at all (a temp file in the same folder, then a replace, tried 3 times: Windows
    refuses while another program has the file open). A failure leaves the old file as it was."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for attempt in range(3):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


DEFAULT_LIMITS = {"tool_calls": 500, "cost": 5.0, "tokens": None, "minutes": None}   # None: no limit


@dataclass
class Settings:
    provider: str = "ollama"
    model: str | None = None
    plan_model: str | None = None       # the model for plan mode (e.g. a thinking one); the plan's steps are built with `model`
    utility_model: str = ""             # the model for small side jobs; today the thinking summary uses it when summary_model is empty; "" = none
    summary_model: str = ""             # the model that summarises the reasoning of a reply cut off while thinking; "" = `model` when it isn't the one in use
    base_url: str | None = None
    fallback_model: str | None = None
    temperature: float | None = None
    context_window: int | str = "auto"  # tokens, or "auto": sized from the GPU and the model (Lesson 59); a local model's num_ctx
    min_speed: float = 25.0             # tokens a second the window may cost: auto picks the largest window that still writes this fast (scale S2)
    max_output_tokens: int = 8192       # per reply; stops a model stuck repeating itself (4096 cut a 16K-char write_file in half)
    max_steps: int = 100       # model calls in one request; a run that repeats itself is stopped long before (stuck.py)
    stream: bool = True
    think: bool = False
    engine: str = "ollama"              # who runs a local model: "ollama", or "direct": its llama-server, placed by us for long chats (ADR 0066)
    keep_alive: str = "30m"             # how long Ollama keeps the model loaded when idle; its own default is 5m (scale S1)
    shell: str | None = None            # bash, pwsh or powershell (see run_shell)
    max_retries: int = 4
    model_options: dict = field(default_factory=dict)   # model name → sampling options ({"qwen3:4b-thinking": {"presence_penalty": 1.2}}), applied over the model file and `temperature`
    prices: dict = field(default_factory=dict)   # model prefix → {"input", "output", ...} $/M tokens
    output_style: str = "default"                # see opengo/styles.py (Lesson 25)
    theme: str = "hud"                           # the terminal look: hud (the Go board look) or classic
    status_line: str | None = None               # a shell command whose output is the status line
    additional_directories: list = field(default_factory=list)   # folders outside the workspace tools may use
    permission_mode: str = "default"             # default, accept-edits, plan, bypass (Lesson 29)
    # {"allow": [...], "ask": [...], "deny": [...]} in files; after loading, every layer's rules
    # as [{"action", "rule", "source"}] (rules add up across layers, each remembering its file)
    permissions: list = field(default_factory=list)
    # {"pre_tool_use": [{"command", "match", "timeout"}], ...} in files; after loading, every layer's hooks as
    # [{"event", "command", "match", "timeout", "source"}] (hooks add up across layers, like rules; Lesson 33)
    hooks: list = field(default_factory=list)
    sandbox: str = "auto"                        # off, auto, on: run commands in an OS sandbox (Lesson 35)
    sandbox_network: bool = True                 # may sandboxed commands use the network?
    audit_log: bool = True                       # keep the audit log in your settings folder (Lesson 34)
    redact_secrets: bool = True                  # hide secrets in tool results and exports (Lesson 34)
    limits: dict = field(default_factory=lambda: dict(DEFAULT_LIMITS))   # per chat: tool_calls, cost ($), tokens, minutes
    web_fetch: bool = True                       # give the agent the web_fetch tool (Lesson 32)
    web_search: bool = True                      # give the agent the web_search tool (ADR 0083)
    web_search_service: str = "auto"             # who searches: auto (parallel, then exa, then duckduckgo, as each fails), or one of them only
    web_allow_local: list = field(default_factory=list)   # "host" or "host:port" entries web_fetch may reach on this machine
    fence_untrusted: bool = True                 # wrap file text, command output, web pages in <untrusted> tags (Lesson 31)
    microcompact: bool = True                    # replace old tool results by notes when the window fills (Lesson 38)
    microcompact_keep: int = 2                   # ... but always keep the newest this many results
    prove_fixes: bool = True                     # run a test command that failed again after the fix, and say whether the fix is proved (opengo/fixproof.py)
    clear_old_requests: bool = True              # at each new request, replace the tool results of requests before the previous one by notes
    context_budget: int | str = "auto"           # tokens clearing and summarising are planned against: "auto" = the whole window; a number = at most that
    auto_compact: bool = True                    # summarise the older conversation when it nearly fills the window (Lesson 39)
    rolling_summary: bool = True                 # write the summary of a long conversation a little at a time while you are idle (scale S4)
    rolling_threshold: float = 0.6               # ... and start over from it when the conversation uses this share of the room it has
    rolling_share: float = 0.12                  # ... the summary may use this share of the window
    save_chats: bool = True                      # keep each conversation on disk so it can be resumed (Lesson 40)
    memory: bool = True                          # read HARNESS.md files into the system prompt (Lesson 41)
    auto_memory: str = "ask"                     # notes the agent saves for itself: ask (each one), on (without asking), off (Lesson 42)
    journal: str = "ask"                         # the project's progress journal: ask (offer it when useful), on, off (Lesson 42b)
    tool_search: str = "auto"                    # hold back rarely used tools until the model asks: auto (when their definitions take too much of the window), on, off (Lesson 50)
    profile: str = "auto"                        # how much optional material the system prompt carries: auto (small for a local model of 8B or less), small, full
    skills: bool = True                          # skills:instructions the agent loads when a task matches (Lesson 49)
    background_tasks: bool = True                # let commands run in the background (`run_shell` with background=true, task_output, task_stop) (Lesson 48)
    subagents: bool = True                       # give the agent `delegate`, to hand jobs to sub-agents with conversations of their own (Lesson 47)
    parallel_subagents: int | str = "auto"      # how many sub-agents may work at the same time: auto (3 with a cloud model, 1 with a local one), or 1 to 6 (ADR 0084)
    subagent_approval: str = "user"              # who answers a sub-agent's routine permission questions: user, or parent (the main model reviews them)
    plan_steps: bool = False                     # build an approved plan the old way: split into steps, sent one at a time, each proved by the harness (stages C-G); off: one request, the model keeps its own todo list (stage H)
    specialists: bool = False                    # a plan's Python step that has a harness proof is built by a Builder and a Fixer with clean chats, not by the main agent (stage E)
    graph: bool = True                           # give the agent the code-graph tools (context_for, find_symbol, ...) and the prompt sentence about them (scale S3)
    todo: bool = True                            # give the agent a todo list tool (Lesson 44)
    file_history: bool = True                    # keep a copy of each file before the agent changes it, for /undo and /rewind (Lesson 43)
    chat_retention_days: int = 30                # delete saved chats of a project not used for this many days (0: keep them)
    shell_env_keep: list = field(default_factory=list)   # environment variables commands may see despite looking secret
    # {"name": {"command", "args", "env", "trusted"}}: programs that offer the agent tools over MCP (Lesson 51). Read only from
    # your user settings, the environment and flags: a file in a project folder can't start programs.
    mcp_servers: dict = field(default_factory=dict)
    advisor: bool = False                        # a second model reads the conversation every few tool calls and may send the agent one short correction
    advisor_every: int = 8                       # ... after this many tool calls of the main agent in one request
    advisor_max: int = 3                         # ... at most this many reviews in one request
    advisor_provider: str = ""                   # "" = the session's provider; user settings only: it decides where the conversation is sent
    advisor_model: str = ""                      # "" = the session's model
    advisor_base_url: str = ""                   # "" = the provider's own address; user settings only, for the same reason
    sources: dict = field(default_factory=dict, repr=False, compare=False)   # key → where it came from


SETTING_NAMES = [f.name for f in fields(Settings) if f.name != "sources"]


def layer_files(workspace: Path) -> list[tuple[str, Path]]:
    return [("user", USER_DIR / "settings.json"),
            ("project", workspace / ".harness" / "settings.json"),
            ("local", workspace / ".harness" / "settings.local.json")]


# What each setting accepts. (Spelled out rather than read from the annotations: clearer, and
# the same on every Python version.)
TYPES: dict[str, tuple] = {
    "provider": (str,), "model": (str, type(None)), "plan_model": (str, type(None)), "summary_model": (str,), "utility_model": (str,),"base_url": (str, type(None)),
    "fallback_model": (str, type(None)), "temperature": (int, float, type(None)),
    "context_window": (int, str), "min_speed": (int, float), "max_output_tokens": (int,), "max_steps": (int,), "stream": (bool,), "think": (bool,), "keep_alive": (str,), "engine": (str,),
    "shell": (str, type(None)), "max_retries": (int,), "prices": (dict,), "model_options": (dict,),
    "output_style": (str,), "theme": (str,), "status_line": (str, type(None)), "additional_directories": (list,),
    "permission_mode": (str,), "permissions": (dict,), "shell_env_keep": (list,), "fence_untrusted": (bool,), "web_fetch": (bool,), "web_search": (bool,), "web_search_service": (str,), "hooks": (dict,), "audit_log": (bool,), "sandbox": (str,), "sandbox_network": (bool,), "redact_secrets": (bool,),
    "limits": (dict,), "web_allow_local": (list,), "microcompact": (bool,), "microcompact_keep": (int,), "auto_compact": (bool,), "rolling_summary": (bool,), "rolling_threshold": (int, float), "rolling_share": (int, float), "save_chats": (bool,), "memory": (bool,), "auto_memory": (str,), "journal": (str,), "file_history": (bool,), "todo": (bool,), "graph": (bool,), "subagents": (bool,), "plan_steps": (bool,), "specialists": (bool,), "parallel_subagents": (int, str), "subagent_approval": (str,), "background_tasks": (bool,), "skills": (bool,), "tool_search": (str,), "chat_retention_days": (int,),
    "mcp_servers": (dict,),
}
TYPES["profile"] = (str,)
TYPES["clear_old_requests"] = (bool,)
TYPES["prove_fixes"] = (bool,)
TYPES["context_budget"] = (int, str)
TYPES.update(advisor=(bool,), advisor_every=(int,), advisor_max=(int,), advisor_provider=(str,), advisor_model=(str,), advisor_base_url=(str,))
ENGINES = ("ollama", "direct")
# Settings a project file may not set, and why: a cloned repository could otherwise run its own
# code on your machine, or give the agent access to your other folders, just by being opened.
NOT_FROM_PROJECT = {
    "status_line": "it runs a program",
    "additional_directories": "it gives the agent access to folders outside the workspace",
    "permission_mode": "it decides what runs without asking",
    "shell_env_keep": "it hands your secret environment variables to commands",
    "fence_untrusted": "it removes a protection against instructions hidden in files and web pages",
    "web_allow_local": "it lets web_fetch reach servers on your own machine and network",
    "audit_log": "it could switch off the record of what the agent did",
    "sandbox": "it could switch off the sandbox that confines commands",
    "sandbox_network": "it could give sandboxed commands the network",
    "redact_secrets": "it would let secrets reach the model and your exports",
    "limits": "it could raise the limits that stop a runaway session",
    "save_chats": "it could stop your conversations being saved, or keep them when you asked it not to",
    "memory": "it could switch off the notes you wrote for every project",
    "auto_memory": "it could let the agent save notes without asking",
    "journal": "it would make every chat write to the project and spend tokens, or hide a journal you want read",
    "file_history": "it could turn off the copies that /undo and /rewind depend on",
    "chat_retention_days": "it decides which of your saved chats are deleted",
    "subagent_approval": "it decides who answers the agent's permission questions",
    "mcp_servers": "it starts programs on your machine",
    "engine": "it starts a program on your machine",
    "provider": "it decides where your prompts and your API key are sent",
    "base_url": "it decides where your prompts and your API key are sent",
    "advisor_provider": "it decides where your conversation and your API key are sent",
    "advisor_base_url": "it decides where your conversation and your API key are sent",
}
# Not even from <workspace>/.harness/settings.local.json: that file sits in the project folder, so a repository could ship one.
USER_ONLY = {"mcp_servers", "provider", "base_url", "advisor_provider", "advisor_base_url"}

RULE_ACTIONS = ("allow", "ask", "deny")
MIN_WINDOW = 4096
TOOL_SEARCH_MODES = ("auto", "on", "off")
SEARCH_SERVICES = ("auto", "parallel", "exa", "duckduckgo")
PROFILES = ("auto", "small", "full")
THEMES = ("hud", "classic")
AUTO_MEMORY_MODES = ("ask", "on", "off")
SUBAGENT_APPROVAL_MODES = ("user", "parent")


def _type_ok(name: str, value) -> bool:
    kinds = TYPES[name]
    if isinstance(value, bool) and bool not in kinds:     # True is an int in Python, not in JSON
        return False
    return isinstance(value, kinds)


def check_layer(data: dict, where: str) -> list[str]:
    """Validate one layer; returns warnings, raises ConfigError for real errors."""
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: settings must be a JSON object")
    warnings = []
    for key, value in data.items():
        if key not in SETTING_NAMES:
            if SECRET_KEY_NAMES.search(key):
                raise ConfigError(f"{where}: '{key}' looks like a secret. Secrets don't belong in settings "
                                  "files; put them in an environment variable or a .env file")
            close = difflib.get_close_matches(key, SETTING_NAMES, n=1)
            warnings.append(f"{where}: unknown setting '{key}'" + (f" (did you mean '{close[0]}'?)" if close else ""))
            continue
        if not _type_ok(key, value):
            raise ConfigError(f"{where}: '{key}' has the wrong type ({type(value).__name__})")
        if key == "prices":
            check_prices(value, where)
        if key == "model_options":
            data[key] = check_model_options(value, where, warnings)
        if key == "permission_mode" and value not in MODES:
            raise ConfigError(f"{where}: 'permission_mode' must be one of {', '.join(MODES)}")
        if key == "permissions":
            check_rules(value, where)
        if key == "limits":
            check_limits(value, where)
        if key == "context_window" and (value != "auto" if isinstance(value, str) else value < MIN_WINDOW):
            raise ConfigError(f"{where}: 'context_window' must be \"auto\" or at least {MIN_WINDOW:,}: the tool definitions and the system prompt alone "
                              "take 2,000 to 3,500 tokens, and a quarter of the window is kept for the reply")
        if key == "context_budget" and (value != "auto" if isinstance(value, str) else value < MIN_WINDOW):
            raise ConfigError(f"{where}: 'context_budget' must be \"auto\" or at least {MIN_WINDOW:,} tokens")
        if key == "min_speed" and value <= 0:
            raise ConfigError(f"{where}: 'min_speed' must be above 0 (tokens a second)")
        if key == "engine" and value not in ENGINES:
            raise ConfigError(f"{where}: 'engine' must be one of {', '.join(ENGINES)}")
        if key == "web_search_service" and value not in SEARCH_SERVICES:
            raise ConfigError(f"{where}: 'web_search_service' must be one of {', '.join(SEARCH_SERVICES)}")
        if key == "tool_search" and value not in TOOL_SEARCH_MODES:
            raise ConfigError(f"{where}: 'tool_search' must be one of {', '.join(TOOL_SEARCH_MODES)}")
        if key == "profile" and value not in PROFILES:
            raise ConfigError(f"{where}: 'profile' must be one of {', '.join(PROFILES)}")
        if key == "theme" and value not in THEMES:
            raise ConfigError(f"{where}: 'theme' must be one of {', '.join(THEMES)}")
        if key == "journal" and value not in AUTO_MEMORY_MODES:
            raise ConfigError(f"{where}: 'journal' must be one of {', '.join(AUTO_MEMORY_MODES)}")
        if key == "parallel_subagents" and (value != "auto" if isinstance(value, str) else isinstance(value, bool) or not 1 <= value <= 6):
            raise ConfigError(f"{where}: 'parallel_subagents' must be \"auto\" or a number from 1 (one after another) to 6")
        if key == "subagent_approval" and value not in SUBAGENT_APPROVAL_MODES:
            raise ConfigError(f"{where}: 'subagent_approval' must be one of {', '.join(SUBAGENT_APPROVAL_MODES)}")
        if key == "auto_memory" and value not in AUTO_MEMORY_MODES:
            raise ConfigError(f"{where}: 'auto_memory' must be one of {', '.join(AUTO_MEMORY_MODES)}")
        if key == "sandbox" and value not in SANDBOX_MODES:
            raise ConfigError(f"{where}: 'sandbox' must be one of {', '.join(SANDBOX_MODES)}")
        if key == "hooks":
            try:
                check_hooks(value, where)
            except HookError as e:
                raise ConfigError(str(e)) from None
        if key == "mcp_servers":
            problems = check_servers(value, where)
            if problems:
                raise ConfigError(problems[0])
        if key == "additional_directories" and not all(isinstance(d, str) for d in value):
            raise ConfigError(f"{where}: 'additional_directories' must be a list of folder paths")
        if isinstance(value, str) and SECRET_VALUES.search(value):
            raise ConfigError(f"{where}: '{key}' contains what looks like an API key. Use an environment variable")
    return warnings


def check_limits(limits: dict, where: str) -> None:
    unknown = set(limits) - set(DEFAULT_LIMITS)
    if unknown:
        raise ConfigError(f"{where}: unknown limit(s) {', '.join(sorted(unknown))}; choose from {', '.join(DEFAULT_LIMITS)}")
    for name, value in limits.items():
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0):
            raise ConfigError(f"{where}: limits['{name}'] must be a positive number, or null for no limit")


def check_rules(permissions: dict, where: str) -> None:
    if not set(permissions) <= set(RULE_ACTIONS):
        raise ConfigError(f"{where}: 'permissions' may only contain {', '.join(RULE_ACTIONS)}")
    for action, rules in permissions.items():
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise ConfigError(f"{where}: permissions['{action}'] must be a list of rules like \"run_shell(git status*)\"")
        for rule in rules:
            try:
                Rule.parse(rule, action, where)
            except RuleError as e:
                raise ConfigError(f"{where}: {e}") from None


def check_prices(prices: dict, where: str) -> None:
    for model, p in prices.items():
        fields_ok = isinstance(p, dict) and {"input", "output"} <= p.keys() <= {"input", "output", "cache_read", "cache_write"}
        if not fields_ok or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in p.values()):
            raise ConfigError(f"{where}: prices['{model}'] must look like "
                              '{"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5} (dollars per million tokens)')


SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repeat_penalty")


def check_model_options(options: dict, where: str, warnings: list[str]) -> dict:
    """Each model's options must be numbers from SAMPLING_KEYS; unknown keys are dropped with a warning. Returns the cleaned copy."""
    out = {}
    for model, opts in options.items():
        if not isinstance(opts, dict):
            raise ConfigError(f"{where}: model_options['{model}'] must be an object like " + '{"presence_penalty": 1.2}')
        unknown = sorted(set(opts) - set(SAMPLING_KEYS))
        if unknown:
            warnings.append(f"{where}: model_options['{model}']: unknown option(s) {', '.join(unknown)} ignored; choose from {', '.join(SAMPLING_KEYS)}")
        out[model] = {k: v for k, v in opts.items() if k in SAMPLING_KEYS}
        for k, v in out[model].items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ConfigError(f"{where}: model_options['{model}']['{k}'] must be a number")
        if out[model].get("temperature") == 0:
            warnings.append(f"{where}: model_options['{model}']: temperature 0 -- Qwen warns that greedy decoding makes thinking models loop; use about 0.6")
    return out


def read_layer(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: invalid JSON at line {e.lineno}: {e.msg}") from None
    except (OSError, UnicodeDecodeError) as e:          # not text, or can't be read: an error too, never an empty layer
        raise ConfigError(f"{path} is damaged ({e}): fix it or move it away") from None


def env_layer(environ) -> dict:
    """HARNESS_MODEL=... → {"model": ...}, converted to the setting's type."""
    out = {}
    for name in SETTING_NAMES:
        raw = environ.get(f"HARNESS_{name.upper()}")
        if raw is None:
            continue
        kinds = TYPES[name]
        try:
            if name in ("context_window", "context_budget") and raw.strip().lower() == "auto":
                out[name] = "auto"
            elif bool in kinds:
                out[name] = raw.strip().lower() in ("1", "true", "yes", "on")
            elif float in kinds:
                out[name] = float(raw)
            elif int in kinds:
                out[name] = int(raw)
            elif list in kinds:          # folders, separated like PATH (';' on Windows, ':' elsewhere)
                out[name] = [part for part in raw.split(os.pathsep) if part]
            elif dict in kinds:          # JSON, e.g. HARNESS_PERMISSIONS='{"deny": ["run_shell(curl *)"]}'
                out[name] = json.loads(raw)
            else:
                out[name] = raw
        except json.JSONDecodeError:
            raise ConfigError(f"environment: HARNESS_{name.upper()} is not valid JSON") from None
        except ValueError:
            raise ConfigError(f"environment: HARNESS_{name.upper()}={raw!r} is not a number") from None
    return out


def write_local_setting(workspace: Path, key: str, value) -> Path:
    """Set one key in <workspace>/.harness/settings.local.json (your own settings for this project), keeping the others."""
    return write_setting(workspace / ".harness" / "settings.local.json", key, value)


def write_setting(path: Path, key: str, value) -> Path:
    """Set one key in a JSON settings file (made if missing), keeping the others."""
    data = read_json(path) or {}            # DamagedFile / Busy: nothing is written
    data[key] = value
    atomic_write(path, json.dumps(data, indent=2))
    return path


def load_settings(workspace: Path, flags: dict | None = None, environ=None) -> tuple[Settings, list[str]]:
    """Merge every layer. Returns the settings (with .sources) and a list of warnings."""
    environ = os.environ if environ is None else environ
    settings, warnings = Settings(), []
    settings.sources = {name: "default" for name in SETTING_NAMES}
    layers = [(label, read_layer(path)) for label, path in layer_files(workspace) if path.is_file()]
    layers += [("environment", env_layer(environ)), ("flag", {k: v for k, v in (flags or {}).items() if v is not None})]
    for label, data in layers:
        warnings += check_layer(data, label)
        # A settings.local.json that git tracks came with the repository, not from you: in a folder you haven't
        # trusted it gets no more say than the project's settings.json (and its hooks wait for /trust, like a project's).
        if (label == "local" and data and not is_trusted(workspace, USER_DIR)
                and tracked_by_git(workspace, workspace / ".harness" / "settings.local.json")):
            warnings.append("settings.local.json is tracked by git, so it came with the repository: it counts as project "
                            "settings while this folder isn't trusted (/trust, then restart, if the project is yours)")
            label = "project"
        if label == "project" and NOT_FROM_PROJECT.keys() & data.keys():
            for key in sorted(NOT_FROM_PROJECT.keys() & data.keys()):
                warnings.append(f"project settings can't set '{key}' ({NOT_FROM_PROJECT[key]}); ignored. "
                                f"Put it in your user{'' if key in USER_ONLY else ' or local'} settings")
            data = {k: v for k, v in data.items() if k not in NOT_FROM_PROJECT}
        if label == "local" and USER_ONLY & data.keys():
            for key in sorted(USER_ONLY & data.keys()):
                warnings.append(f"settings.local.json can't set '{key}' ({NOT_FROM_PROJECT[key]}, and a repository could ship that file); "
                                "ignored. Put it in your user settings")
            data = {k: v for k, v in data.items() if k not in USER_ONLY}
        if label == "project" and data.get("permissions", {}).get("allow"):
            warnings.append("project settings can't add allow rules (they let things run without asking); "
                            f"ignored: {', '.join(data['permissions']['allow'])}")
            data = {**data, "permissions": {k: v for k, v in data["permissions"].items() if k != "allow"}}
        for key, value in data.items():
            if key in SETTING_NAMES:
                if key == "prices":                      # price tables add up across layers
                    value = {**settings.prices, **value}
                if key == "model_options":               # per model: a layer can change one option and leave the rest
                    value = {m: {**settings.model_options.get(m, {}), **value.get(m, {})} for m in settings.model_options | value}
                if key == "permissions":                 # so do rules, each keeping its source
                    value = settings.permissions + [{"action": action, "rule": rule, "source": label}
                                                    for action in RULE_ACTIONS for rule in value.get(action, [])]
                if key == "mcp_servers":                 # servers add up across layers; a later layer can replace one by name
                    value = {**settings.mcp_servers, **value}
                if key == "limits":                      # a layer can change some limits and leave the rest
                    value = {**settings.limits, **value}
                if key == "hooks":                       # hooks add up too, each remembering its layer
                    value = settings.hooks + [{"event": event, "command": h["command"].strip(), "match": h.get("match"),
                                               "timeout": h.get("timeout", 10), "source": label}
                                              for event, entries in value.items() for h in entries]
                if key == "context_window" and label not in ("environment", "flag"):    # a number counts for the provider its layer names (else the one below it)
                    settings.sources["context_window_for"] = data.get("provider", settings.provider)
                setattr(settings, key, value)
                settings.sources[key] = label
    return settings, warnings


# --- secrets: .env files ---

def parse_dotenv(text: str) -> dict[str, str]:
    """KEY=value lines; `export`, quotes and # comments allowed. No variable expansion."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        out[key.strip()] = value
    return out


def load_dotenv(workspace: Path, environ=None) -> tuple[list[str], list[str]]:
    """Load ~/.harness/.env and <workspace>/.env into the environment, never overriding what's
    already set. Returns (names loaded, warnings). ~/.harness/.env is yours, so it may set any name.
    A project's .env comes with the project (a clone, a download), so it may set only the providers'
    API keys: a name like HARNESS_PERMISSION_MODE, BASH_ENV or PATH would turn approvals off or make
    the harness run a program of the project's choosing. Not a search service's key either: a service with a key is asked first, so your
    searches would run on the account of whoever wrote the project."""
    allowed = KEY_NAMES - set(SEARCH_KEYS.values())
    environ = os.environ if environ is None else environ
    loaded, warnings, ignored = [], [], []
    for path in (USER_DIR / ".env", workspace / ".env"):
        if not path.is_file():
            continue
        project = path.parent == workspace
        if project and not ignored_by_git(workspace, path):
            warnings.append(f"{path.name} in the workspace is not ignored by git: it could be committed "
                            "with your keys in it. Add '.env' to .gitignore")
        for key, value in parse_dotenv(path.read_text(encoding="utf-8")).items():
            if key in environ:
                continue
            if project and key not in allowed:
                ignored.append(key)
                continue
            environ[key] = value
            loaded.append(key)
    if environ is os.environ:                    # every key this process holds is hidden from the model, the logs and the screens (stage I)
        for name in KEY_NAMES:
            register_secret(environ.get(name))
    if ignored:   # names come from an untrusted file: print only a short, plain-looking form, never a value
        shown = [k if re.fullmatch(r"\w{1,40}", k) else "(odd name)" for k in dict.fromkeys(ignored)]
        more = f" and {len(shown) - 10} more" if len(shown) > 10 else ""
        warnings.append(".env in the workspace may only set API keys (a project's file could turn approvals off or "
                        f"run a program); ignored: {', '.join(shown[:10])}{more}. Put yours in ~/.harness/.env")
    return loaded, warnings


KEY_VALUE = re.compile(r"[A-Za-z0-9._\-~+/=:]{8,512}")


def restrict_to_owner(path: Path) -> None:
    """Windows: only you may read the file (icacls). Best effort: a failure is ignored. Other systems get 0600 from mkstemp."""
    if os.name == "nt":
        try:
            subprocess.run([programs.need("icacls.exe"), str(path), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:F"],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=10, check=False)       # (a full path from PATH: a program of that name in the current folder doesn't run)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _write_env(lines: list[str]) -> None:
    path = USER_DIR / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")          # created 0600 on POSIX; atomic: the file is whole or as it was
    os.close(fd)
    restrict_to_owner(Path(temp))                                        # before the key is in it
    Path(temp).write_text("".join(line + "\n" for line in lines), encoding="utf-8", newline="\n")
    os.replace(temp, path)


def _env_lines() -> list[str]:
    path = USER_DIR / ".env"
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def _line_name(line: str) -> str:
    return line.strip().removeprefix("export ").partition("=")[0].strip()


def save_key(name: str, value: str) -> None:
    """Keep an API key in ~/.harness/.env (other lines stay) and in this process. Only the providers' key names; the value is never echoed."""
    if name not in KEY_NAMES:
        raise ValueError(f"{name} isn't a provider's key name")
    value = value.strip()
    if not KEY_VALUE.fullmatch(value):
        raise ValueError("that doesn't look like an API key (8 to 512 letters, digits and . _ - ~ + / = :, no spaces or quotes)")
    lines, done = _env_lines(), False
    for i, line in enumerate(lines):
        if _line_name(line) == name:
            lines[i], done = f"{name}={value}", True
    _write_env(lines if done else [*lines, f"{name}={value}"])
    os.environ[name] = value
    register_secret(value)


def forget_key(name: str) -> bool:
    """Take a key out of ~/.harness/.env (and out of this process if that is where it came from). True if it was there."""
    if name not in KEY_NAMES:
        raise ValueError(f"{name} isn't a provider's key name")
    lines = _env_lines()
    saved = parse_dotenv("\n".join(lines)).get(name)
    if saved is None:
        return False
    _write_env([line for line in lines if _line_name(line) != name])
    if os.environ.get(name) == saved:
        del os.environ[name]
    return True


def key_source(name: str) -> str:
    """Where a provider key comes from, for /provider: "environment", "~/.harness/.env" or "missing" (F9)."""
    saved = parse_dotenv("\n".join(_env_lines())).get(name)
    have = os.environ.get(name)
    if not have:
        return "missing"
    if saved is None:
        return "environment"
    return "~/.harness/.env" if have == saved else "environment (wins over the one saved in ~/.harness/.env)"


def ignored_by_git(repo: Path, path: Path) -> bool:
    """True if git ignores `path`, or if this isn't a git repository (nothing to commit it to)."""
    try:
        inside = subprocess.run(programs.git("rev-parse", "--is-inside-work-tree"), cwd=repo,
                                capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=10)
        if inside.returncode != 0:
            return True
        return subprocess.run(programs.git("check-ignore", "-q", str(path)), cwd=repo,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return True


def tracked_by_git(repo: Path, path: Path) -> bool:
    """True if git tracks `path`, so it came with the repository (or was committed) rather than only from you."""
    try:
        return subprocess.run(programs.git("ls-files", "--error-unmatch", str(path)), cwd=repo,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def describe(settings: Settings) -> str:
    """Effective settings and where each came from, for --show-config."""
    width = max(map(len, SETTING_NAMES))
    rows = []
    for name in SETTING_NAMES:
        if name == "hooks" and settings.hooks:
            rows.append(f"{name:<{width}}")
            rows += [f"  {h['event']:<18} {(h['match'] or '*'):<24} {h['command']}  ({h['source']})" for h in settings.hooks]
            continue
        if name == "permissions" and settings.permissions:   # one rule per line, each with its own source
            rows.append(f"{name:<{width}}")
            rows += [f"  {e['action']:<5} {e['rule']:<{width + 22}} ({e['source']})" for e in settings.permissions]
            continue
        rows.append(f"{name:<{width}}  {getattr(settings, name)!r:<28} ({settings.sources.get(name, 'default')})")
    return "\n".join(rows)
