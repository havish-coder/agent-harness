"""The `opengo` command: settings → session → an interactive terminal loop.

Run:  opengo                               (after `pip install opengo`)
      opengo --workspace C:\\some\\folder --provider anthropic

Lessons 07-25. The screen is drawn by opengo/tui (rich when available, plain otherwise); the
running app is a opengo.session.Session; slash commands live in opengo/commands.py.
"""
import argparse
import atexit
import os
import sys
from pathlib import Path

from opengo import __version__, config, modelcheck, plugins, worktree
from opengo.chats import ChatLocked
from opengo.commands import Send, apply_trust, load_commands, resume_text
from opengo.config import USER_DIR, ConfigError, describe, load_dotenv, load_settings
from opengo.graph.index import too_broad
from opengo.headless import HeadlessUI, run_print
from opengo.mentions import expand_mentions
from opengo.providers.base import ProviderError
from opengo.providers.factory import PROVIDERS
from opengo.security.permissions import MODE_HELP, MODES
from opengo.security.trust import is_answered, is_trusted, projects_in, set_trusted
from opengo.security.trust import status as trust_status
from opengo.session import SYSTEM_PROMPT, Session
from opengo.styles import load_styles
from opengo.tui import make_ui
from opengo.tui.keys import KeyWatcher
from opengo.tui.prompt import LineReader
from opengo.usage import format_cost
from opengo.web import DEFAULT_PORT
from opengo.workspace import Workspace

__all__ = ["SYSTEM_PROMPT", "main"]


def window_arg(value: str):
    """--context-window: a number of tokens or auto (Lesson 59)."""
    if value.strip().lower() == "auto":
        return "auto"
    try:
        return int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is neither a number of tokens nor auto") from None


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Chat with a coding agent in your terminal.")
    # Defaults live in opengo/config.py; a flag left as None means "not given" (Lesson 20).
    p.add_argument("--provider", default=None, choices=PROVIDERS, help="where the model runs")
    p.add_argument("--model", default=None, help="model name (default for ollama: qwen3:4b-instruct)")
    p.add_argument("--base-url", default=None, help="override the provider's server address")
    p.add_argument("--fallback-model", default=None,
                   help="a model (same provider) to try when the main one keeps failing")
    p.add_argument("--workspace", default=".", help="folder the agent works in (default: the current folder)")
    p.add_argument("--max-steps", type=int, default=None)
    p.add_argument("--context-window", type=window_arg, default=None, metavar="TOKENS|auto",
                   help="the model's window in tokens (Ollama's num_ctx), or auto (the default): the largest that fits your GPU")
    p.add_argument("--mode", default=None, choices=MODES,
                   help="permission mode: " + "; ".join(f"{m}: {h}" for m, h in MODE_HELP.items()))
    p.add_argument("--yes", action="store_true",
                   help="same as --mode bypass: run tool calls without asking (only for throwaway folders)")
    p.add_argument("--trust", action="store_true",
                   help="treat this folder as your own project for this run only (nothing is saved; /trust saves it)")
    p.add_argument("--version", action="version", version=f"opengo {__version__}")
    p.add_argument("--no-stream", action="store_true", help="wait for whole replies instead of streaming")
    p.add_argument("--think", action="store_true", help="for thinking models: show their reasoning separately")
    p.add_argument("--plain", action="store_true", help="plain text output (no colours, Markdown or spinners)")
    p.add_argument("--show-config", action="store_true", help="print the effective settings and where each came from")
    p.add_argument("-c", "--continue", dest="continue_chat", action="store_true",
                   help="carry on with the most recent chat in this folder that isn't open in another terminal")
    p.add_argument("-r", "--resume", nargs="?", const="", default=None, metavar="CHAT",
                   help="carry on with a saved chat: its number in /chats, a word from its title, or the start of its id "
                        "(with no value: choose from a list)")
    p.add_argument("--no-save", action="store_true", help="don't save this conversation")
    p.add_argument("--fresh", action="store_true", help="don't read the project's progress journal this time")
    p.add_argument("--worktree", default=None, metavar="NAME",
                   help="work in a git worktree of your own: .harness/worktrees/NAME on branch harness/NAME, made or resumed; "
                        "removed at the end if nothing in it changed")
    p.add_argument("--web", nargs="?", type=int, const=DEFAULT_PORT, default=None, metavar="PORT",
                   help=f"open the agent in your browser instead of the terminal (port {DEFAULT_PORT}, or a free one if that is taken; a port you give must be free; 0 picks a free one)")
    p.add_argument("--no-browser", action="store_true", help="with --web: print the address, don't open a browser")
    # Headless mode (upgrade U10)
    p.add_argument("-p", "--print", default=None, metavar="PROMPT",
                   help="run one request and print the answer, with no terminal (- reads the prompt from stdin). Nobody can be asked, so "
                        "a call that needs approval is refused: allow changes with --mode accept-edits or --yes. Exit code 0 when the "
                        "request completed, 1 otherwise, 130 when interrupted")
    p.add_argument("--output-format", default=None, choices=["text", "json", "stream-json"],
                   help="with -p: text (just the answer, the default), json (one object at the end) or stream-json (one object per event, "
                        "then the result)")
    p.add_argument("--check-model", nargs="?", const="", default=None, metavar="MODEL",
                   help="try the model on three small tasks (pong, a two-step file read, an edit) and say which pass: is it the model or "
                        "the harness? With no name, the configured model. Exit code 0 when all pass, 1 otherwise")
    p.add_argument("--max-cost", type=float, default=None, metavar="USD",
                   help="stop when this chat has cost this many dollars (the cost limit, for this run)")
    args = p.parse_args(argv)
    if args.output_format and args.print is None:
        p.error("--output-format only works with -p")
    return args


def choose_chat(session: Session, ref: str | None, latest: bool, ui):
    """The chat the user asked to resume at start-up, or None (with a message saying why)."""
    store = session.store
    if store is None:
        ui.warn("chats aren't being saved, so there is nothing to resume")
        return None
    if latest:
        info = store.latest()
        if info is None:
            ui.info("no earlier chat in this folder" + (" that isn't open in another terminal" if store.infos() else "") + "; starting a new one")
        return info
    if ref:
        try:
            info = store.find(ref)
        except ChatLocked as e:                                   # scale S5
            ui.warn(f"{e}; starting a new one")
            return None
        if info is None:
            ui.warn(f"no single saved chat matches '{ref}'; starting a new one. /chats lists them")
        return info
    infos = store.infos()
    if not infos:
        ui.info("no earlier chat in this folder; starting a new one")
        return None
    for n, i in enumerate(infos[:15], 1):
        ui.info(f"  {n:>2}  {i.age():<12} {i.messages:>4} msgs  {i.title or '(no title)'}")
    try:
        picked = input("resume which chat? (number, or Enter for a new one) ").strip()
    except EOFError:
        return None
    try:
        return store.find(picked) if picked else None
    except ChatLocked as e:
        ui.warn(f"{e}; starting a new one")
        return None


def run_turn(session: Session, watcher: KeyWatcher, message: str, mentions: bool | str = True) -> None:
    """Send one message to the agent and show the result and its cost, then whatever the approved plan sends next: its steps, the harness's proofs of them,
    the last check. `mentions`: False attaches no @files (text the harness wrote), a string attaches only those typed in it (a project's command,
    whose template is not yours).
    One key-watching block for each request, covering the agent, the plan question, the split and the proofs: Esc or Ctrl+C anywhere in it stops the plan,
    and the watcher can't be nested, so this is a loop and not a call to itself."""
    ui, agent, costs = session.ui, session.agent, session.costs
    while True:
        if mentions is not False:
            message, attached = expand_mentions(message, session.ws, None if mentions is True else mentions, session.settings.redact_secrets)
        else:
            attached = []
        if attached:
            ui.info("attached: " + ", ".join(attached))
        before, cost_before = agent.usage.copy(), costs.cost()
        try:
            with watcher.watching():
                answer = agent.run(message)
                report_turn(session, answer, before, cost_before)
                message = session.after_plan(answer) or session.next_step()  # a plan written as an answer: accept and implement, or revise (Lesson 58)
        except KeyboardInterrupt:
            ui.error("cancelled")
            session.stop_steps("was cancelled at")
            return
        except ProviderError as e:
            ui.error(str(e))
            session.stop_steps("stopped at")
            return
        except Exception:                                      # a bug in a proof must not leave the plan running with "accept file edits" on
            session.stop_steps("stopped at")
            raise
        if not message:
            session.end_plan()                                 # nothing more is coming: an approved plan's "accept file edits" ends here
            return
        (getattr(ui, "request", None) or ui.info)(message)      # the page shows it as your next message; the terminal as a line
        mentions = False                                       # a step we wrote ourselves: whatever @ it holds came from a plan or a file


def report_turn(session: Session, answer: str, before, cost_before) -> None:
    """The answer, what the request cost, and the journal."""
    ui, agent, costs = session.ui, session.agent, session.costs
    ui.answer(answer)
    turn = agent.usage - before
    cached = f" ({turn.cache_read_tokens:,} cached)" if turn.cache_read_tokens else ""
    cost_after = costs.cost()
    money = "price unknown" if cost_after is None or cost_before is None else format_cost(cost_after - cost_before)
    info = session.status()
    window = info["context_window"]
    hud = getattr(ui, "hud", False)                            # the status bar shows the context; the line keeps to this turn
    context = f" · context ~{100 * info['context_tokens'] // window}%" if window else ""
    if turn.output_seconds > 0 and hasattr(ui, "speeds"):
        ui.speeds = (ui.speeds + [turn.output_tokens / turn.output_seconds])[-20:]
    if hud:                                                    # the status bar carries this turn's tokens, speed and cost: one line, not two
        ui.turn = (turn.input_tokens, turn.output_tokens)
    else:
        ui.usage_line(f"{turn.input_tokens:,} input{cached} + {turn.output_tokens:,} output tokens{turn.speed()} · {money}{context}")
    # the journal question goes through session.ask_user: it steps the key watcher aside, which a bare ui.ask_choice would not
    session.after_turn(session.ask_user if getattr(ui, "ask_choice", None) else None)      # keep the progress journal up to date, or offer one (Lesson 42b)


def prompt_status(session: Session, reader) -> str:
    """The text for the bar under the prompt. The HUD builds its own (unless you set `status_line`); without prompt_toolkit
    there is no bar, so the board look prints the line above the prompt instead."""
    ui = session.ui
    if not getattr(ui, "hud", False) or session.settings.status_line:
        return session.status_text()
    from opengo.tui.hud import gather, status_line
    line = status_line(gather(session, probe=False))
    if reader.session is None:
        ui.console.print(line)
    return line.plain


def announce(session: Session) -> None:
    """What to know before the first request: the journal read, the sandbox, a mode other than default, untrusted files.
    Shared by the terminal and the web page."""
    ui, settings = session.ui, session.settings
    if not getattr(ui, "hud", False):                          # the start-up screen shows the window and why
        ui.info(f"context window: {session.window:,} tokens ({session.window_reason}) · /window changes it")      # Lesson 59
    banner = session.journal_banner()
    if banner:
        ui.info(banner)
    if session.sandbox is not None:
        ui.info(session.sandbox.describe(settings.sandbox_network))
    if settings.permission_mode != "default":
        ui.warn(f"permission mode {settings.permission_mode}: {MODE_HELP[settings.permission_mode]}")
    if several := projects_in(session.ws.root):
        ui.warn(f"{session.ws.root} holds {len(several)} projects ({', '.join(several[:3])}{', ...' if len(several) > 3 else ''}): the agent can read all of them "
                "without asking, and what it reads goes to the model. Start OpenGo in the one you are working on.")
    broad = settings.permission_mode in ("accept-edits", "bypass") or any(
        e["action"] == "allow" and "(" not in e["rule"] for e in settings.permissions)
    if broad and not session.permissions.taint.trusted:
        ui.warn("this folder isn't trusted: after the agent reads files or runs commands here, only rules "
                "with a pattern run without asking. /trust if the files are yours.")
    if any(not f.trusted for f in session.memory):
        names = ", ".join(f.label for f in session.memory if not f.trusted)
        ui.warn(f"{names} found, but this folder isn't trusted, so the agent reads it as information and not as your "
                "instructions. /trust if you wrote it; /memory shows what was read.")


def trust_question(session: Session) -> dict | None:
    """The once-per-folder question, or None when the folder is trusted or was answered before. Shared by the terminal and the page."""
    root = session.ws.root
    if session.permissions.taint.trusted or is_answered(root, config.USER_DIR):
        return None
    broad = too_broad(root)
    warning = f"{root} is your whole home folder or a whole drive: only say yes if everything in it is yours." if broad else ""
    return {"folder": str(root), "warning": warning,
            "question": f"Is {root} your own project? Files and command output here will be treated as yours.",
            "options": {"y": "yes, trust it", "n": "no, treat it as someone else's" + (" (default)" if broad else "")}}


def ask_trust(session: Session) -> None:
    """Terminal start-up: ask once per folder; both answers are saved. Enter or the end of input answers nothing (untrusted, asked again).
    ponytail: Enter means no for every folder, so the home-folder default needs no special case."""
    q = trust_question(session)
    if q is None or not sys.stdin.isatty():
        return
    if q["warning"]:
        session.ui.warn(q["warning"])
    answer = session.ask_user(q["question"], q["options"])
    if answer in ("y", "n"):
        try:
            session.ui.info(apply_trust(session, answer == "y"))
        except ConfigError as e:                        # trusted-folders.json is damaged: nothing was written; this run goes on untrusted
            session.ui.error(str(e))


def damaged_files() -> list[str]:
    """Start-up warnings for your own files that are damaged (they are never overwritten; see docs/user-guide/configuration.md)."""
    problems = [trust_status(USER_DIR)]
    try:
        plugins.read_state(USER_DIR)
    except ConfigError as e:
        problems.append(str(e))
    return [p for p in problems if p]


def handle_line(session: Session, watcher, commands, line: str) -> bool:
    """One line from the user: a request for the agent or a slash command. False for /bye. Shared by the terminal
    and the web server (Lesson 53), so a command behaves the same in both."""
    with session.exclusive():           # one model call at a time; a background digest stops first (scale S4)
        return run_line(session, watcher, commands, line)


def run_line(session: Session, watcher, commands, line: str) -> bool:
    ui = session.ui
    if line.lstrip().startswith("!"):                   # !command: run it yourself, no model turn (upgrade U14)
        command = line.lstrip()[1:].strip()
        if command:
            session.run_bang(command)
        else:
            ui.info("!command runs a shell command yourself, without the agent, e.g. !git status. The agent sees its output with your next message.")
        return True
    parsed = commands.parse(line)
    if parsed is None:
        run_turn(session, watcher, line[1:] if line.startswith("//") else line)   # //x sends "/x"
        return True
    command, rest = parsed
    if command is None:
        ui.warn(f"unknown command /{rest}. /help lists them; start with // to send a message beginning with /")
    elif command.name == "bye":
        return False
    elif command.kind == "local":
        try:
            output = command.run(session, rest)
        except ConfigError as e:                        # a damaged or locked file of yours: one line, nothing was written to it
            ui.error(str(e))                            # (the UI adds "error:")
            return True
        if command.name == "plugin":                    # a plugin brings commands: read them again, for both interfaces (Lesson 61)
            commands.refill(load_commands(session.ws.root))
        if isinstance(output, Send):                    # the command also has a request for the agent (Lesson 45)
            if output.notice:
                ui.info(output.notice)
            run_turn(session, watcher, str(output))
        elif output:
            ui.info(output)
    else:
        if command.source in ("project", "skill (project)") and not session.permissions.taint.trusted:     # its template is the project's: only your own words attach files
            run_turn(session, watcher, command.expand(rest), mentions=rest)
        else:
            run_turn(session, watcher, command.expand(rest))
    return True


def flags_from(args) -> dict:
    """The settings the command line gives (None: not given), as load_settings takes them."""
    return {"provider": args.provider, "model": args.check_model or args.model, "base_url": args.base_url,
            "fallback_model": args.fallback_model, "max_steps": args.max_steps, "context_window": args.context_window,
            "stream": False if args.no_stream else None, "think": True if args.think else None,
            "permission_mode": "bypass" if args.yes else args.mode, "save_chats": False if args.no_save else None}


def open_session(args, ui, approver, interface: str, workspace: Path | None = None) -> Session:
    """The session `opengo mcp-serve` and `opengo acp` build: settings, memory, hooks and permissions as for the terminal, from the user's
    settings and the command line (--trust is this run only) and from nothing a client sends. ProviderError/ConfigError: the caller says so."""
    workspace = Path(workspace or args.workspace).resolve()
    load_dotenv(workspace)
    settings, _ = load_settings(workspace, flags_from(args))
    ws = Workspace(workspace, extra_dirs=[workspace / Path(d).expanduser() for d in settings.additional_directories])
    commands = load_commands(workspace)
    session = Session(settings, ws, ui, approver, load_styles(workspace)[0], interface=interface, fresh=args.fresh)
    session.commands = commands
    if args.trust:
        apply_trust(session, True, save=False)
    return session


def protect_start() -> None:
    """cmd.exe looks in the current folder before PATH (`git` would run ./git.bat of a project): this makes it skip the folder, for every
    child (hooks, the status line, npx.cmd). A value the user set stays."""
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")


def main(argv=None):
    protect_start()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["graph"]:                                  # scale S3: `opengo graph build|query|serve`, no agent involved
        from opengo.graph.cli import main as graph_main
        sys.exit(graph_main(argv[1:]))
    if argv[:1] == ["setup"]:                                  # scale S2: `opengo setup`, a few questions, no agent involved
        from opengo.setup import main as setup_main
        sys.exit(setup_main())
    if argv[:1] == ["doctor"]:                                 # M11: `opengo doctor [--fix]`, checks the installation, no agent involved
        from opengo.doctor import main as doctor_main
        sys.exit(doctor_main(argv[1:]))
    if argv[:1] == ["mcp-serve"]:                              # H4: `opengo mcp-serve`, an MCP server another agent starts; stdout is the protocol
        from opengo.mcp_server import main as mcp_serve_main
        sys.exit(mcp_serve_main(argv[1:]))
    if argv[:1] == ["acp"]:                                    # H3: `opengo acp`, an Agent Client Protocol agent an editor starts; stdout is the protocol
        from opengo.acp import main as acp_main
        sys.exit(acp_main(argv[1:]))
    args = parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    headless = args.print is not None
    ui, approver = (HeadlessUI(args.output_format or "text"), None) if headless else make_ui(plain=args.plain)

    workspace = Path(args.workspace).resolve()
    if not workspace.is_dir():
        sys.exit(f"workspace folder not found: {workspace}")
    if too_broad(workspace):                                   # scale S5: any folder opens, but not this one quietly
        ui.warn(f"warning: {workspace} is your home folder or a drive root: the agent can reach everything in it, and the code graph "
                "won't index it. Start in a project folder.")

    flags = flags_from(args)
    wt = None
    try:
        _, env_warnings = load_dotenv(workspace)          # from your own folder: a worktree has no copy of a .env git ignores
        if args.worktree:                                  # Lesson 52
            if not (args.trust or is_trusted(workspace, USER_DIR)):      # `git worktree add` runs the project's hooks and filters
                sys.exit(f"worktree: {workspace} isn't trusted, and git would run the programs its repository names while making a worktree. "
                         "Start once without --worktree and trust the folder (or use --trust if it is yours), then try again.")
            wt = worktree.enter(workspace, args.worktree)
            if is_trusted(workspace, USER_DIR) and not is_trusted(wt.workspace, USER_DIR):
                set_trusted(wt.workspace, USER_DIR, True)  # the same files you trusted, on another branch
            workspace = wt.workspace
            atexit.register(lambda: ui.info(worktree.leave(wt)))   # after session.close(), and on every way out
        settings, warnings = load_settings(workspace, flags)
    except ConfigError as e:
        sys.exit(f"settings error: {e}")
    except worktree.WorktreeError as e:
        sys.exit(f"worktree: {e}")
    if hasattr(ui, "hud"):                                     # the rich UI: the board look unless `theme` is "classic"
        ui.hud = settings.theme == "hud"
    if args.max_cost is not None:
        settings.limits["cost"] = args.max_cost
    # Relative folders are relative to the workspace, like every other path the agent uses.
    ws = Workspace(workspace, extra_dirs=[workspace / Path(d).expanduser() for d in settings.additional_directories])
    commands = load_commands(workspace)
    styles, style_warnings = load_styles(workspace)
    for warning in env_warnings + warnings + commands.warnings + style_warnings + damaged_files():
        ui.warn(f"warning: {warning}")
    if args.show_config:
        print(describe(settings))
        return
    if args.check_model is not None:
        sys.exit(modelcheck.check_model(settings))
    if headless:                                               # upgrade U10
        sys.exit(run_print(args, settings, ws, commands, styles, ui))
    if args.web is not None:                                   # Lesson 53: the same session, driven from a browser
        from opengo.web.server import serve
        try:
            serve(workspace, flags, port=args.web, open_browser=not args.no_browser, fresh=args.fresh)
        except (ProviderError, ConfigError, OSError) as e:
            sys.exit(f"error: {e}")
        return

    try:
        session = Session(settings, ws, ui, approver, styles, interface="terminal", fresh=args.fresh)
    except ProviderError as e:
        sys.exit(f"error: {e}")
    session.commands = commands
    if args.trust:
        apply_trust(session, True, save=False)
    reader = LineReader(ws, USER_DIR / "history", commands=commands, hud=getattr(ui, "hud", False), thoughts=getattr(ui, "thoughts", str))
    watcher = KeyWatcher(on_details=getattr(ui, "toggle_thinking", lambda: None))
    approver.pause = watcher.paused

    stop_keys = "Esc or Ctrl+C stops a running task" if watcher.available else "Ctrl+C stops a running task"
    if getattr(ui, "hud", False):
        ui.dashboard(session)
    else:
        ui.banner("OpenGo", f"{settings.provider} · {session.provider.model} · {workspace}")
    ui.info(f"Type / for the commands, @file to attach a file. {stop_keys}.")
    if not (USER_DIR / "settings.json").exists():
        ui.info("first time here? `opengo setup` picks a model and a context window for this computer")
    if wt is not None:
        ui.info(f"worktree {wt.name} ({'new' if wt.created else 'resumed'}), branch {wt.branch}: your own checkout is not changed")
    ask_trust(session)
    announce(session)
    if args.continue_chat or args.resume is not None:
        info = choose_chat(session, args.resume, args.continue_chat, ui)
        if info is not None:
            ui.info(resume_text(session, info))

    while True:
        session.announce_tasks()                 # background tasks that ended while you were thinking (Lesson 48)
        try:
            # The status line is computed once per prompt: the toolbar redraws on every keystroke.
            line = reader.read(default=watcher.take_typeahead(), toolbar=prompt_status(session, reader)).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line and hasattr(ui, "typed"):
            ui.typed(line, echo=reader.session is not None)
        try:
            if line and not handle_line(session, watcher, commands, line):
                break
        except KeyboardInterrupt:                # Ctrl+C while a plan runs must not end the session; run_turn stops the plan itself, this is the backstop
            ui.error("cancelled")
            session.stop_steps("was cancelled at")
        except Exception as e:                   # a bug in one command mustn't end the session (the web server does the same)
            ui.error(f"{type(e).__name__}: {e}")

    session.close()
    if session.costs.models:
        ui.info(f"session: {session.costs.summary()}")


if __name__ == "__main__":
    main()
