"""`harness doctor [--fix]` and `/doctor`: one place that checks the installation and says what is wrong and what to do.

Each check is a `Check(id, check, fix)` in CHECKS. `check(ctx)` returns findings (a level, a one-line message, what to do). `fix(ctx)`, when a
check has one, does only the safe thing and returns what it did: remove a lock file nobody holds, or move a damaged *cache* aside. Settings,
notes, the journal, chats, keys and plugin state are never rewritten or deleted here: they get instructions only. A key is never printed,
not even a part of it: only the name of the variable that holds it. Nothing here calls a cloud provider.
"""
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from harness import config, lockfile, plugins
from harness.config import ConfigError, DamagedFile
from harness.context.hardware import ollama
from harness.providers.factory import DEFAULT_MODELS, key_var
from harness.security.trust import status as trust_status

OK, WARN, ERROR = "ok", "warn", "error"
DEFAULT_URL = "http://localhost:11434"


@dataclass
class Finding:
    level: str
    message: str
    todo: str = ""                   # what to do: shown under a warn or an error


@dataclass
class Ctx:
    user_dir: Path
    workspace: Path
    environ: dict = field(default_factory=lambda: os.environ)
    settings: object = None          # set by check_settings, read by the checks after it


@dataclass
class Check:
    id: str
    check: callable
    fix: callable = None


def check_settings(ctx: Ctx) -> list[Finding]:
    try:
        ctx.settings, warnings = config.load_settings(ctx.workspace, environ=ctx.environ)
    except ConfigError as e:                                   # a damaged file names its path; it is never touched
        return [Finding(ERROR, str(e), "fix or move that file away by hand, then run `harness doctor` again")]
    return [Finding(WARN, w, "see docs/user-guide/configuration.md") for w in warnings] or [Finding(OK, "every settings layer loads")]


def check_damaged(ctx: Ctx) -> list[Finding]:
    problems = [trust_status(ctx.user_dir)]                    # the same two files as the start-up warnings (cli.damaged_files)
    try:
        plugins.read_state(ctx.user_dir)
    except ConfigError as e:
        problems.append(str(e))
    problems = [Finding(ERROR, p, "fix or move that file away by hand: the harness never rewrites it") for p in problems if p]
    return problems or [Finding(OK, "trusted-folders.json and plugins.json are readable")]


def _cache_files(ctx: Ctx) -> list[Path]:
    return sorted((ctx.user_dir / "cache").glob("*.json"))     # caches the harness rebuilds (read_cache); nothing else is in this folder


def check_caches(ctx: Ctx) -> list[Finding]:
    bad = []
    for path in _cache_files(ctx):
        try:
            config.read_json(path)
        except DamagedFile:
            bad.append(Finding(WARN, f"{path} is damaged", "`harness doctor --fix` moves it aside; it is rebuilt"))
        except ConfigError:
            pass                                               # locked by another program: not damage
    return bad or [Finding(OK, "no damaged caches")]


def fix_caches(ctx: Ctx) -> list[str]:
    done = []
    for path in _cache_files(ctx):
        try:
            config.read_json(path)
        except DamagedFile:
            done.append(config.quarantine(path))
        except ConfigError:
            pass
    return done


def check_provider(ctx: Ctx) -> list[Finding]:
    s = ctx.settings
    if s is None:
        return []
    var = key_var(s.provider)
    if var is None:
        return [Finding(OK, f"provider {s.provider} needs no key")]
    if ctx.environ.get(var) or config.parse_dotenv(_read(ctx.user_dir / ".env")).get(var):
        return [Finding(OK, f"provider {s.provider}: {var} is set")]
    return [Finding(ERROR, f"provider {s.provider}: {var} is not set",
                    f"put {var}=... in {ctx.user_dir / '.env'} or set it in the environment")]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def check_ollama(ctx: Ctx) -> list[Finding]:
    s = ctx.settings
    if s is None or (s.provider != "ollama" and s.engine != "direct"):
        return []
    url = s.base_url or DEFAULT_URL
    tags = ollama(url, "/api/tags")
    if not tags:
        return [Finding(ERROR, f"Ollama does not answer at {url}", "start it (`ollama serve`), or set base_url")]
    model = s.model or DEFAULT_MODELS["ollama"]
    names = {m.get("name") for m in tags.get("models", [])}
    if model not in names and f"{model}:latest" not in names:
        return [Finding(ERROR, f"model {model} is not installed in Ollama", f"run `ollama pull {model}`, then `harness --check-model`")]
    caps = ollama(url, "/api/show", {"model": model}).get("capabilities")
    if caps is not None and "tools" not in caps:
        return [Finding(WARN, f"model {model} does not list the tools capability", "pick another model; `harness --check-model` tests it")]
    return [Finding(OK, f"Ollama answers and {model} is installed")]


def check_git(ctx: Ctx) -> list[Finding]:
    if shutil.which("git"):
        return [Finding(OK, "git is on PATH")]
    return [Finding(WARN, "git is not on PATH", "install git: worktrees and some tests need it")]


def check_workspace(ctx: Ctx) -> list[Finding]:
    pyproject = ctx.workspace / "pyproject.toml"
    if (ctx.workspace / "harness" / "agent.py").is_file() and 'name = "agent-harness"' in _read(pyproject):
        return [Finding(WARN, f"{ctx.workspace} is the harness's own repository", "start in a project folder: test builds keep landing here")]
    return [Finding(OK, "the workspace is not the harness's own repository")]


def stale_locks(ctx: Ctx) -> list[Path]:
    """Lock files no process holds. The lock is the operating system's, so a file nobody holds is left over from a process that died.
    One this process holds is not stale."""
    found = [p for root in (ctx.user_dir, ctx.workspace / ".harness") for p in root.rglob("*.lock")]
    # ponytail: lockfile._held is private; a public "do I hold it" would be cleaner if a third caller needs it
    return [p for p in found if str(p.resolve()) not in lockfile._held and not lockfile.is_locked(p)]


def check_locks(ctx: Ctx) -> list[Finding]:
    found = stale_locks(ctx)       # one line, however many: a crashed terminal leaves one per chat
    if not found:
        return [Finding(OK, "no stale lock files")]
    return [Finding(WARN, f"{len(found)} lock file(s) no process holds, e.g. {found[0]}", "`harness doctor --fix` removes them")]


def fix_locks(ctx: Ctx) -> list[str]:
    done = []
    for p in stale_locks(ctx):
        try:
            p.unlink()
            done.append(f"removed stale lock {p}")
        except OSError:
            pass                                               # still open somewhere (Windows): leave it
    return done


CHECKS = [Check("settings", check_settings), Check("files", check_damaged), Check("caches", check_caches, fix_caches),
          Check("provider", check_provider), Check("ollama", check_ollama), Check("git", check_git),
          Check("workspace", check_workspace), Check("locks", check_locks, fix_locks)]


def run(workspace: Path, fix: bool = False, user_dir: Path | None = None, environ: dict | None = None) -> tuple[str, int]:
    """Run every check. Returns the report and the exit code: 1 if any error, else 0 (warnings are fine)."""
    ctx = Ctx(Path(user_dir or config.USER_DIR), Path(workspace).resolve())
    if environ is not None:
        ctx.environ = environ
    lines = [f"fixed  {done}" for c in CHECKS if fix and c.fix for done in c.fix(ctx)]
    counts = {OK: 0, WARN: 0, ERROR: 0}
    for c in CHECKS:
        for f in c.check(ctx):
            counts[f.level] += 1
            lines.append(f"{f.level:<5}  {c.id}  {f.message}")
            if f.level != OK and f.todo:
                lines.append(f"       what to do: {f.todo}")
    lines.append(f"{counts[ERROR]} error(s), {counts[WARN]} warning(s), {counts[OK]} ok")
    return "\n".join(lines), 1 if counts[ERROR] else 0


def main(argv: list[str]) -> int:
    """`harness doctor [--fix]`: prints the report, returns the exit code."""
    report, code = run(Path.cwd(), fix="--fix" in argv)
    print(report)
    return code
