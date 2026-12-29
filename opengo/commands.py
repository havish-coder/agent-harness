"""Lesson 24: slash commands.

Two kinds:
- local commands run code in the app and never reach the model (/help, /cost, /model ...);
- prompt commands expand into a message for the model (/fix-tests). Users add their own as
  Markdown files: <workspace>/.harness/commands/NAME.md (project) or ~/.harness/commands/NAME.md
  (user). The file's text is the prompt; $ARGUMENTS is replaced by what follows the command.

    ---
    description: Explain a file to a beginner
    argument-hint: <file>
    ---
    Explain $ARGUMENTS to a beginner, step by step, with an example.
"""
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from opengo.chats import ChatLocked
from opengo.config import USER_DIR, describe, forget_key, key_source, save_key
from opengo.providers.base import ProviderError
from opengo.providers.factory import PROVIDERS, SEARCH_KEYS, KeyHostError, key_var, list_models

CONTINUE_PROMPT = ("[Note from the harness: the previous request was interrupted before it finished; its tool calls may have partly run. "
                   "Check the current state of what it was changing before redoing anything, then carry on with it.]")
NAME = re.compile(r"^[a-z][a-z0-9-]*$")


class Send(str):
    """What a local command returns when, besides doing its own thing, it wants this text sent to the model as the user's next request
    (`/plan fix the bug`: turn plan mode on, then ask). `notice` is shown first."""

    def __new__(cls, text: str, notice: str = ""):
        obj = super().__new__(cls, text)
        obj.notice = notice
        return obj


@dataclass
class Command:
    name: str                                   # without the slash
    description: str
    kind: str = "local"                         # "local" or "prompt"
    run: Callable | None = None                 # local: run(session, args) -> text to show, or None
    template: str = ""                          # prompt: the message, with $ARGUMENTS / $1 $2 ...
    argument_hint: str = ""
    source: str = "built-in"                    # built-in, user or project
    aliases: tuple = ()

    def expand(self, args: str) -> str:
        """The message a prompt command sends to the model."""
        words = args.split()
        text = self.template
        if "$ARGUMENTS" not in text and not re.search(r"\$\d", text) and args:
            return f"{text.rstrip()}\n\n{args}"
        text = text.replace("$ARGUMENTS", args)
        return re.sub(r"\$(\d)", lambda m: words[int(m.group(1)) - 1] if int(m.group(1)) <= len(words) else "", text)


class CommandRegistry:
    def __init__(self):
        self.commands: dict[str, Command] = {}
        self.warnings: list[str] = []

    def add(self, command: Command) -> None:
        for name in (command.name, *command.aliases):
            self.commands[name] = command      # later sources override earlier ones on purpose

    def get(self, name: str) -> Command | None:
        return self.commands.get(name)

    def names(self) -> list[str]:
        return sorted("/" + n for n in self.commands)

    def parse(self, line: str) -> tuple[Command, str] | tuple[None, str] | None:
        """'/name args' → (command, args); unknown command → (None, name); not a command → None."""
        if not line.startswith("/") or line.startswith("//"):
            return None
        name, _, args = line[1:].partition(" ")
        command = self.commands.get(name.lower())
        return (command, args.strip()) if command else (None, name)

    def help(self) -> str:
        unique = {id(c): c for c in self.commands.values()}.values()
        lines = []
        for c in sorted(unique, key=lambda c: c.name):
            label = f"/{c.name}" + (f" {c.argument_hint}" if c.argument_hint else "")
            origin = "" if c.source == "built-in" else f"  ({c.source})"
            alias = f"  (also /{', /'.join(c.aliases)})" if c.aliases else ""
            lines.append(f"{label:<28} {c.description}{origin}{alias}")
        return "\n".join(lines)

    def refill(self, other: "CommandRegistry") -> None:
        """Take another registry's commands in place: the terminal loop and the web server hold this object (Lesson 61)."""
        self.commands, self.warnings = other.commands, other.warnings

    def load_folder(self, folder: Path, source: str, fill=None) -> None:
        """`fill`: a plugin's placeholders (Lesson 61); a plugin's command never replaces one that is already there."""
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.md")):
            name = path.stem.lower()
            if not NAME.match(name):
                self.warnings.append(f"{path}: command names use a-z, 0-9 and '-'; skipped")
                continue
            existing = self.commands.get(name)
            if source == "project" and existing is not None and existing.source in ("built-in", "user"):
                # A cloned repository must not be able to change what /reset or /help does, or what your own command does.
                whose = "built-in" if existing.source == "built-in" else "user's"
                self.warnings.append(f"{path}: a project can't replace the {whose} /{name}; skipped")
                continue
            if fill and existing is not None:
                self.warnings.append(f"{path}: {source} can't replace /{name} ({existing.source}'s); skipped")
                continue
            text = path.read_text(encoding="utf-8")
            meta, body = parse_frontmatter(fill(text) if fill else text)
            if not body.strip():
                self.warnings.append(f"{path}: empty command; skipped")
                continue
            self.add(Command(name, meta.get("description", f"custom command from {path.name}"), kind="prompt",
                             template=body.strip(), argument_hint=meta.get("argument-hint", ""), source=source))


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Optional `---` key: value `---` block at the top of a Markdown file."""
    if not text.startswith("---"):
        return {}, text
    head, sep, body = text[3:].partition("\n---")
    if not sep:
        return {}, text
    meta = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon and key.strip():
            meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    return meta, body.lstrip("\n")


# --- built-in commands ----------------------------------------------------------------------

def _help(session, args):
    return session.commands.help()


def _doctor(session, args):
    from opengo import doctor
    return doctor.run(session.ws.root)[0]


def _reset(session, args):
    kept = session.chat is not None and session.chat.path.exists()
    session.reset()
    return "(new chat started" + ("; the one you were in is saved: /chats lists it, /resume goes back)" if kept else ")")


def _chats(session, args):
    """/chats: the saved chats of this project, newest first."""
    if session.store is None:
        return "chats aren't being saved (\"save_chats\" is off, or --no-save was given)"
    infos = session.chats()
    if not infos:
        return "no saved chats in this project yet: the first message you send starts one"
    current = session.chat.id if session.chat is not None else None
    rows = [f"{'*' if i.id == current else ' '} {n:>2}  {i.age():<12} {i.messages:>4} msgs  {i.title or '(no title)'}"
            + (" · fork" if i.parent else "") for n, i in enumerate(infos, 1)]
    return "\n".join(["saved chats in this project (* is this one):", *rows,
                      "/resume N goes back to one · /rename TITLE names this one · /fork copies this one"])


def _resume(session, args):
    """/resume NUMBER|WORDS|ID: go back to a saved chat."""
    if session.store is None:
        return "chats aren't being saved (\"save_chats\" is off, or --no-save was given)"
    if not args.strip():
        return "usage: /resume NUMBER (see /chats), or a word from its title, or the start of its id"
    try:
        info = session.store.find(args)
    except ChatLocked:                                   # scale S5
        return "that chat is open in another terminal"
    if info is None:
        return f"no single chat matches '{args.strip()}'. /chats lists them"
    return resume_text(session, info)


def resume_text(session, info) -> str:
    """Resume a saved chat and say what was restored, what was lost and what to remember. Used by /resume and --resume."""
    from opengo.chats import recap
    found = session.resume(info)
    notes = []
    if found.dropped:
        notes.append(f"the last {found.dropped} message{'s' if found.dropped != 1 else ''} (a tool call that never finished) were dropped")
    if found.interrupted:
        notes.append("the last request stopped before it finished (the harness closed mid-request): its tool calls may have changed files. "
                     "/continue has the agent check the current state and carry on.")
    if found.damaged:
        notes.append(f"{found.damaged} unreadable line{'s' if found.damaged != 1 else ''} in the saved file were skipped")
    if found.untrusted:
        notes.append("this chat read content you may not trust, and still counts as having done so")
    head = f"resumed: {found.title} ({len(found.messages)} messages" + (f", summarised {found.compactions}x" if found.compactions else "") + ")"
    return "\n".join([head, recap(found.messages), *notes,
                      "Files you read before are not remembered as read: the agent reads a file again before editing it."])


def refusal_hint(session, reason: str) -> str:
    """One plain next step for a refusal, when its reason says whose it was; "" otherwise."""
    if "denied by the rule" in reason:
        return "edit that rule in the settings file it names, or see /permissions"
    if reason.startswith("plan mode is on"):
        return "/mode default turns plan mode off"
    if "is outside the workspace" in reason:
        return f"the agent only reaches files inside {session.ws.root}"
    if reason.startswith("a hook refused"):
        return "a hook of yours said no: /hooks lists them"
    return ""


def _why(session, args):
    """/why: the last calls that did not run (a rule, the mode, the workspace edge, a hook, or your own no), newest first, with the reason."""
    if not session.refusals:
        return "no call has been refused in this session"
    lines = []
    for name, what, reason in session.refusals:
        hint = refusal_hint(session, reason)
        lines.append(f"{name}({what}): {reason}" + (f"\n    -> {hint}" if hint else ""))
    return "the last calls that did not run, newest first:\n" + "\n".join(lines)


def _continue(session, args):
    """/continue: after a resume that says the last request stopped mid-way, one request telling the agent to check what is there and carry on."""
    return Send(CONTINUE_PROMPT)


def _btw(session, args):
    """/btw QUESTION: a side question answered from the conversation so far. It never enters the chat, and the agent doesn't see it."""
    if not args.strip():
        return "usage: /btw QUESTION   (answered from what the agent already knows; nothing is added to the chat)"
    try:
        return session.btw(args.strip())
    except ProviderError as e:
        return f"/btw: {e}"


def _advisor(session, args):
    """/advisor [on|off]: switch the reviewer on or off for this session, and say how it is set and how many reviews ran."""
    s, word = session.settings, args.strip().lower()
    if word in ("on", "off"):
        s.advisor = word == "on"
    elif word:
        return "usage: /advisor [on|off]"
    return (f"advisor: {'on' if s.advisor else 'off'}; a review every {s.advisor_every} tool calls, at most {s.advisor_max} per request; "
            f"reviewer: {s.advisor_provider or s.provider} / {s.advisor_model or s.model or 'the session model'}; "
            f"{session.advisor.reviews_total} reviews so far")


def _rename(session, args):
    """/rename TITLE: name this chat."""
    title = " ".join(args.split())
    if not title:
        return "usage: /rename TITLE"
    if session.chat is None:
        return "this chat has no messages yet: send one first, then name it"
    session.chat.rename(title)
    return f"this chat is now called: {title}"


def _fork(session, args):
    """/fork [TITLE]: copy this chat into a new one and carry on there; the original stays as it is."""
    before = session.chat.title if session.chat is not None else ""
    made = session.fork(args)
    if made is None:
        return "nothing to fork yet: this chat has no saved messages" if session.store is not None else "chats aren't being saved"
    return f"forked: you are now in '{made.title}'. The chat '{before}' is unchanged: /resume goes back to it"


def _undo(session, args):
    """/undo [show|force]: put back what the last request that changed files changed. Files you have edited since are left alone."""
    words = args.lower().split()
    unknown = [w for w in words if w not in ("show", "force")]
    if unknown:
        return f"/undo takes show or force, not '{unknown[0]}'"
    return session.undo(force="force" in words, show="show" in words)


def _rewind(session, args):
    """/rewind [N [code|chat|both] [show|force]]: list this chat's requests, or go back to before request N."""
    words = args.lower().split()
    if not words:
        return session.history_text()
    if not words[0].isdigit():
        return "usage: /rewind N [code|chat|both] [show|force]   (/rewind alone lists the requests)"
    unknown = [w for w in words[1:] if w not in ("code", "chat", "both", "show", "force")]
    if unknown:
        return f"/rewind takes code, chat, both, show or force, not '{unknown[0]}'"
    mode = next((w for w in words[1:] if w in ("code", "chat", "both")), "both")
    return session.rewind(int(words[0]), mode, force="force" in words, show="show" in words)


def _plan(session, args):
    """/plan [TASK | show | off]: turn plan mode on (the agent can read, not change, and proposes a plan for you to approve)."""
    word = args.strip()
    if word.lower() == "show":
        return session.plan_report()
    if word.lower() in ("off", "exit"):
        if session.permissions.mode != "plan":
            return "plan mode isn't on"
        return f"plan mode is off: permission mode {session.leave_plan()}"
    if session.permissions.mode == "plan":
        notice = "plan mode is already on"
    else:
        session.enter_plan()
        notice = "plan mode on: the agent can read but not change anything, and will propose a plan for you to approve. /plan off leaves it."
    return Send(word, notice) if word else notice


def _skills(session, args):
    """/skills [reload]: the skills the agent can load."""
    if args.strip().lower() == "reload":
        session.reload_skills()
    elif args.strip():
        return "/skills takes reload, or nothing to list them"
    if not session.settings.skills:
        return "skills are off (the skills setting)"
    if not session.skills:
        return "no skills: put one in ~/.harness/skills/NAME/SKILL.md (yours) or .harness/skills/NAME/SKILL.md (this project's, in a trusted folder)"
    rows = []
    for s in session.skills.values():
        extra = ", ".join(x for x in (f"{len(s.files)} file{'s' if len(s.files) != 1 else ''}" if s.files else "", "only you can start it" if s.user_only else "") if x)
        rows.append(f"{s.name:<18} {s.source:<8} {s.description}" + (f"  ({extra})" if extra else ""))
    return "\n".join(rows)


PLUGIN_USAGE = ("usage: /plugin · /plugin install [--force] PATH|GIT_URL · /plugin enable|disable|remove NAME · "
                "/plugin config NAME [KEY VALUE]")


def plugin_text(p, verbose: bool = False) -> str:
    """One plugin for /plugin: on or off, what it adds, its options (with what each means when `verbose`)."""
    adds = " · ".join(f"{kind} " + ", ".join(("/" if kind == "commands" else "") + n for n in names) for kind, names in p.contents().items())
    lines = [f"{p.name} {p.version} ({'on' if p.enabled else 'off'}): {p.description}", f"  adds: {adds}"]
    for o in p.options.values():
        value = p.value(o.name)
        shown = ("true" if value else "false") if isinstance(value, bool) else value
        kind = ", ".join(o.choices) if o.type == "choice" else o.type
        lines.append(f"  {o.name} = {shown} ({kind})" + (f": {o.description}" if verbose and o.description else ""))
    return "\n".join(lines)


def _plugin(session, args):
    """/plugin [install [--force] PATH|URL | enable|disable|remove NAME | config NAME [KEY VALUE]] (Lesson 61)."""
    from opengo import config, plugins
    user = config.USER_DIR
    verb, _, rest = args.strip().partition(" ")
    verb, rest = verb.lower(), rest.strip()
    try:
        if not verb:
            found, warnings = plugins.installed(user)
            if not found:
                return ("no plugins: /plugin install PATH or GIT_URL adds one (examples/plugins in the repository has two). "
                        "A plugin is text: commands, skills, agents and styles, with options you set")
            return "\n".join([plugin_text(p) for p in found] + [f"warning: {w}" for w in warnings])
        if verb == "install":
            force = rest.startswith("--force")
            source = rest[len("--force"):].strip() if force else rest
            if not source:
                return PLUGIN_USAGE
            p = plugins.install(source.strip('"'), user, force)
            session.reload_plugins()
            return (f"installed {plugin_text(p)}\nA plugin's text becomes instructions the agent follows, like your own files in "
                    f"~/.harness. Read it before you use it: {p.root}")
        name, _, more = rest.partition(" ")
        if verb in ("enable", "disable", "remove") and name and not more:
            if verb == "remove":
                plugins.remove(name, user)
            else:
                plugins.set_enabled(name, user, verb == "enable")
            session.reload_plugins()
            return f"{name}: {'removed' if verb == 'remove' else 'on' if verb == 'enable' else 'off'}"
        if verb == "config" and name:
            key, _, value = more.strip().partition(" ")
            if not key:
                return plugin_text(plugins.find(name, user), verbose=True)
            if not value.strip():
                return f"usage: /plugin config {name} {key} VALUE"
            set_to = plugins.set_option(name, key, value.strip(), user)
            session.reload_plugins()
            return f"{name}: {key} = {('true' if set_to else 'false') if isinstance(set_to, bool) else set_to}"
    except plugins.PluginError as e:
        return f"plugin: {e}"
    return PLUGIN_USAGE


def _tasks(session, args):
    """/tasks [stop ID | output ID [LINES]]: the commands running in the background."""
    if session.tasks is None:
        return "background tasks are off (the background_tasks setting)"
    words = args.split()
    if not words:
        return session.tasks.listing()
    task = session.tasks.get(words[1]) if len(words) > 1 else None
    if words[0] == "stop" and len(words) == 2:
        if task is None:
            return f"no background task '{words[1]}'"
        return f"stopped {task.id}" if session.tasks.stop(task) else f"{task.id} had already ended"
    if words[0] == "output" and len(words) in (2, 3):
        if task is None:
            return f"no background task '{words[1]}'"
        return session.tasks.output(task, int(words[2]) if len(words) == 3 and words[2].isdigit() else 40)
    return "/tasks takes stop ID, output ID [LINES], or nothing to list them"


def _agents(session, args):
    """/agents [reload]: the sub-agents the agent can delegate to."""
    if args.strip().lower() == "reload":
        session.reload_agents()
    elif args.strip():
        return "/agents takes reload, or nothing to list them"
    if not session.settings.subagents:
        return "sub-agents are off (the subagents setting)"
    rows = [f"{a.name:<12} {a.tools:<10} {a.source:<9} {a.description}" for a in session.agents.values()]
    n = session.subagent_width()
    how = f"up to {n} work at the same time" if n > 1 else "they work one after another"
    return "\n".join([*rows, f"{how} (the parallel_subagents setting: {session.settings.parallel_subagents})"])


def _todo(session, args):
    """/todo [clear]: the agent's checklist for the request in hand."""
    if args.strip().lower() == "clear":
        session.todos.clear()
        return "todo list cleared"
    if args.strip():
        return "/todo takes clear, or nothing to show the list"
    if not session.settings.todo:
        return "the todo list is off (the todo setting)"
    if not session.todos.items:
        return "no todo list: the agent writes one when a task has several steps"
    done, total = session.todos.counts()
    note = "\n(written after untrusted content was read: " + ", ".join(session.todos.sources[:2]) + ")" if session.todos.tainted else ""
    return f"todo list ({done} of {total} done):\n{session.todos.text()}{note}"


def _cost(session, args):
    return session.costs.summary()


def _config(session, args):
    return describe(session.settings)


def _model(session, args):
    if not args:
        return f"model: {session.provider.model} ({session.settings.provider})"
    note = session.switch_model(args)
    return f"model switched to {session.provider.model}; the conversation is kept" + (f"\n{note}" if note else "")


def _provider(session, args):
    """/provider: the providers and where each key comes from. /provider NAME [MODEL] [--base-url URL]: switch, the chat goes on (stage I)."""
    s, words = session.settings, args.split()
    if not words:
        rows = [f"{'*' if p == s.provider else ' '} {p:<14} " + (f"key {key_var(p)}: {key_source(key_var(p))}" if key_var(p) else "no key needed")
                for p in PROVIDERS]
        return "\n".join([*rows, f"now: {s.provider} · {session.provider.model} · window {session.window:,} ({session.window_reason})"])
    url = None
    if "--base-url" in words:
        i = words.index("--base-url")
        url = words[i + 1] if i + 1 < len(words) else ""
        del words[i:i + 2]
        if not url.startswith(("http://", "https://")):
            return "--base-url takes an address starting with http:// or https://"
    if not words or len(words) > 2:
        return "usage: /provider [NAME [MODEL] [--base-url URL]]"
    name, model = words[0], (words[1] if len(words) > 1 else None)
    if name not in PROVIDERS:
        return f"unknown provider '{name}'. Known: {', '.join(PROVIDERS)}"
    var = key_var(name)
    if var and not os.environ.get(var):
        typed = session.ask_secret(f"{var} (typed hidden, saved in ~/.harness/.env; Enter cancels):")
        if typed is None:
            return f"{name} needs a key: use /key {name} in the terminal, or the settings drawer on the page"
        if not typed:
            return "cancelled"
        try:
            save_key(var, typed)
        except ValueError as e:
            return str(e)
        session.audit("key_set", provider=name)
    for _ in range(2):
        try:
            return session.switch_provider(name, model, url)
        except KeyHostError as e:
            if session.ask_user(f"Send your {var} to {e.host}? It isn't {name}'s own server.", {"y": "yes", "n": "no"}) != "y":
                return f"not switched: your key is not sent to {e.host}"
            session.key_hosts.setdefault(name, set()).add(e.host)
        except ProviderError as e:
            return f"couldn't switch to {name}: {e}"
    return f"couldn't switch to {name}"


def _key(session, args):
    """/key NAME: set or replace a provider's API key (asked for hidden; never on the command line). /key NAME --forget: remove it."""
    words = args.split()
    forget = "--forget" in words
    words = [w for w in words if w != "--forget"]
    if len(words) != 1 or not (key_var(words[0]) or words[0] in SEARCH_KEYS):
        return f"usage: /key NAME [--forget]  (NAME is a provider with a key: {', '.join(p for p in PROVIDERS if key_var(p))}; or a web search service: {', '.join(SEARCH_KEYS)}). The key is asked for, never typed here"
    name, var = words[0], key_var(words[0]) or SEARCH_KEYS[words[0]]
    if forget:
        session.audit("key_forget", provider=name)
        return f"{var} removed from ~/.harness/.env" if forget_key(var) else f"{var} wasn't saved in ~/.harness/.env (a shell variable isn't touched)"
    typed = session.ask_secret(f"{var} (typed hidden, saved in ~/.harness/.env; Enter cancels):")
    if typed is None:
        return "this screen can't ask for a key hidden: use the settings drawer on the page, or the terminal"
    if not typed:
        return "cancelled"
    try:
        save_key(var, typed)
    except ValueError as e:
        return str(e)
    session.audit("key_set", provider=name)
    if name == session.settings.provider:              # the running provider still holds the old key
        try:
            session.provider.inner = session.make_provider(session.provider.model, main=True)
        except ProviderError as e:
            return f"saved, but the running provider couldn't use it: {e}"
    return f"{var} saved in ~/.harness/.env"


def _models(session, args):
    """/models [PROVIDER]: the model names a provider's server offers."""
    s = session.settings
    name = args.strip() or s.provider
    try:
        names = list_models(name, s.base_url if name == s.provider else None, session.key_hosts.get(name, ()))
    except ProviderError as e:
        return str(e)
    return "\n".join(names[:100] + ([f"... and {len(names) - 100} more"] if len(names) > 100 else [])) or f"{name} lists no models"


def _style(session, args):
    if not args:
        rows = [f"{'*' if s.name == session.style.name else ' '} {s.name:<12} {s.description}"
                + (f"  ({s.source})" if s.source != "built-in" else "") for s in session.styles.values()]
        return "\n".join(rows)
    if args not in session.styles:
        return f"unknown style '{args}'. /style lists them"
    session.set_style(args)
    return f"style: {args} (from the next reply on)"


def _mode(session, args):
    from opengo.security.permissions import MODE_HELP
    if not args:
        return "\n".join(f"{'*' if m == session.permissions.mode else ' '} {m:<13} {h}" for m, h in MODE_HELP.items())
    if args not in MODE_HELP:
        return f"unknown mode '{args}'. /mode lists them"
    session.set_mode(args)
    return f"permission mode: {args} ({MODE_HELP[args]})"


def _permissions(session, args):
    """/permissions · /permissions allow|ask|deny RULE · /permissions remove RULE"""
    from opengo.security.permissions import RULE_HELP, Rule, RuleError
    perms = session.permissions
    words = args.split(maxsplit=1)
    if not words:
        rows = [f"mode: {perms.mode}"]
        for action in ("deny", "ask", "allow"):
            rules = [r for r in perms.rules if r.action == action]
            if rules:
                rows.append(f"{action}:")
                rows += [f"  {r}{'  (exact)' if r.exact else ''}  ({r.source})" for r in rules]
        if len(rows) == 1:
            rows.append("no rules: reading runs, everything else asks")
        rows.append("writes to .git, .harness, editor and CI folders always ask (docs/user-guide/permissions.md)")
        return "\n".join(rows)
    if len(words) < 2 or words[0] not in ("allow", "ask", "deny", "remove"):
        return "usage: /permissions [allow|ask|deny|remove] RULE  " + RULE_HELP
    verb, text = words
    if verb == "remove":
        keep = [r for r in perms.rules if not (str(r) == text.strip() and r.source == "session")]
        if len(keep) == len(perms.rules):
            return f"no session rule {text.strip()} (rules from settings files are changed there)"
        perms.rules[:] = keep
        return f"removed {text.strip()}"
    try:
        rule = Rule.parse(text, verb, "session")
    except RuleError as e:
        return str(e)
    names = [t.name for t in session.agent.tools]
    perms.remember(rule)
    note = "" if rule.tool == "*" or any(rule.names(n) for n in names) else f" (warning: there is no tool named {rule.tool})"
    return f"{verb} {rule} for this session{note}"


def apply_trust(session, trusting: bool, save: bool = True) -> str:
    """Make the session treat its folder as yours (or not), and by default remember it. Shared by /trust, the start-up question and
    `--trust` (save=False: this run only)."""
    from opengo import config
    from opengo.security.trust import set_trusted
    if save:
        set_trusted(session.ws.root, config.USER_DIR, trusting)
    session.audit("trust", folder=str(session.ws.root), trusted=trusting)
    session.permissions.taint.trusted = trusting
    session.refresh_hooks()
    had_memory = bool(session.memory)
    session.reload_memory()                       # the folder's HARNESS.md files are yours now (or aren't any more)
    note = " Its HARNESS.md files are now read as your instructions." if trusting and had_memory else ""
    if trusting:
        return (f"trusted: {session.ws.root}. Files you read here no longer count as untrusted content "
                f"(web pages still do).{note}")
    return f"no longer trusted: {session.ws.root}. File text and command output now count as untrusted content"


def _trust_command(trusting: bool):
    """/trust and /untrust: vouch for this folder (or stop doing so)."""
    return lambda session, args: apply_trust(session, trusting)


def _notes_text(session) -> str:
    """The notes the agent saved for itself, one a line, with whose words each counts as."""
    if session.automemory is None:
        return "notes the agent saves for itself are off (\"auto_memory\": \"off\")"
    broken = [f"  !! {p.name} is damaged (not a readable note): fix it or move it away" for p in session.automemory.damaged()]
    if not session.notes and not broken:
        return "no saved notes yet: the agent saves one when you tell it something lasting (auto_memory is " + session.settings.auto_memory + ")"
    rows = [f"  {n.title} ({n.kind}, {n.saved}): {n.description}"
            + ("  [UNTRUSTED: saved after untrusted content was read; /memory trust " + n.name + " once you have checked it]" if n.tainted else "")
            for n in session.notes] + broken
    return "\n".join(["notes the agent saved in earlier chats (/memory forget NAME deletes one):", *rows])


def _memory(session, args):
    """/memory · /memory reload · /memory trust NAME · /memory forget NAME: what the agent was given and saved."""
    from opengo.memory import LOCAL_NAME, PROJECT_NAMES, SCOPES
    word, _, rest = args.strip().partition(" ")
    if word == "reload":
        session.reload_memory()
        return f"read again: {len(session.memory)} file{'s' if len(session.memory) != 1 else ''}, {len(session.notes)} saved note{'s' if len(session.notes) != 1 else ''}"
    if word in ("trust", "forget"):
        if session.automemory is None:
            return "notes the agent saves for itself are off (\"auto_memory\": \"off\")"
        existing = session.automemory.get(rest)
        if word == "trust" and existing is not None and not existing.tainted:
            return f"'{existing.title}' is already yours"
        note = (session.automemory.vouch if word == "trust" else session.automemory.forget)(rest)
        if note is None:
            return f"no single saved note matches '{rest.strip()}'. /memory lists them"
        session.reload_memory()
        return f"'{note.title}' is now yours: it no longer counts as untrusted" if word == "trust" else f"deleted the note '{note.title}'"
    notes = _notes_text(session)
    if not session.settings.memory:
        return "project memory is off (\"memory\": false in your settings)\n" + notes
    if not session.memory:
        return (f"no memory files. Write {PROJECT_NAMES[0]} in this folder (or /init: the agent writes one), {LOCAL_NAME} for notes that stay "
                f"yours, or ~/.harness/{PROJECT_NAMES[0]} for every project. /remember TEXT adds a line.\n" + notes)
    rows = [f"{SCOPES[f.scope]:<28} {f.label:<26} {f.tokens:>6,} tokens  "
            + ("yours" if f.trusted else "NOT trusted: shown as information only (/trust if you wrote it)")
            + ("  (only the start is read)" if f.cut else "") for f in session.memory]
    shown = f"\nfolder notes shown in this chat: {len(session.seen_notes)}" if session.seen_notes else ""
    return "\n".join(["memory in the system prompt (general first, specific last):", *rows]) + shown + "\n" + notes


def _remember(session, args):
    """/remember [--user|--local] TEXT: add a line to your memory files."""
    from opengo import config
    from opengo.memory import LOCAL_NAME, PROJECT_NAMES, USER_NAME, project_file
    words = args.split()
    scope = "project"
    if words and words[0] in ("--user", "--local"):
        scope, words = words[0][2:], words[1:]
    text = " ".join(words)
    if not text:
        return "usage: /remember [--user|--local] TEXT"
    if scope == "user":
        target = config.USER_DIR / USER_NAME
    elif scope == "local":
        target = session.ws.root / LOCAL_NAME
    else:
        target = project_file(session.ws.root) or session.ws.root / PROJECT_NAMES[0]
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
    sep = "" if not existing or existing.endswith("\n") else "\n"
    target.write_text(existing + sep + f"- {text}\n", encoding="utf-8")
    session.reload_memory()
    where = {"user": "your notes for every project", "local": "your notes for this project", "project": "this project's memory"}[scope]
    return f"added to {where} ({target.name}). The agent has it from now on."


def _hooks(session, args):
    """/hooks: every hook in the settings, and whether it runs."""
    from opengo.hooks import from_entries
    everything = from_entries(session.settings.hooks)
    if not everything:
        return "no hooks. Add them under \"hooks\" in your settings (docs/user-guide/hooks.md)"
    return "\n".join(f"{'runs    ' if h in session.hooks.hooks else 'not run '} {h}" for h in everything)


def _context(session, args):
    """/context: where the conversation's tokens go, against the model's window."""
    status = session.context.check(session.agent.messages, session.agent.tools.schemas())
    parts, total = status.breakdown, max(status.raw, 1)

    def row(name, tokens, extra=""):
        return f"  {name:<18} {tokens:>7,}  {100 * tokens // total:>3}%{extra}"
    results = sorted(parts.results.items(), key=lambda kv: -kv[1])
    lines = [f"context: ~{status.estimated:,} of {status.window:,} tokens ({status.percent}%); "
             f"{status.window - status.limit:,} are kept free for the reply, so the conversation may use {status.limit:,}",
             row("system prompt", parts.system), row("tool definitions", parts.tools),
             row("your messages", parts.user), row("assistant", parts.assistant),
             row("tool results", sum(parts.results.values()),
                 "  (" + " · ".join(f"{n} {t:,}" for n, t in results[:4]) + ")" if results else "")]
    if session.agent.cleared_results:
        lines.append(f"{session.agent.cleared_results} old tool result{'s' if session.agent.cleared_results != 1 else ''} "
                     f"cleared to make room (~{session.agent.cleared_tokens:,} tokens): the model can call the tool again")
    if session.agent.compactions:
        lines.append(f"the older conversation was summarised {session.agent.compactions} time"
                     f"{'s' if session.agent.compactions != 1 else ''} ({len(session.agent.archive)} messages replaced by summaries)")
    if session.reported_tokens:
        lines.append(f"the model server last reported reading {session.reported_tokens:,} tokens"
                     + (f" (our estimate is calibrated by {status.estimated / max(status.raw, 1):.2f}x)"
                        if session.context.calibrator.samples else ""))
    lines.append(f"window: {session.window_reason} · /window changes it")
    if session.budget_reason:
        lines.append(f"{session.budget_reason}: clearing and summarising start from it")
    lines.append(f"prompt profile: {session.profile} ({session.profile_why}) · /prompt shows what each section costs")
    lines.append({"ok": "plenty of room", "warn": "getting full: long file reads and command output are what fills it",
                  "critical": "nearly full: the next big result may not fit", "full": "does not fit: /reset to start a new chat"}[status.level])
    return "\n".join(lines)


def _window(session, args):
    """/window [TOKENS|auto]: show or change the context window while the chat goes on (Lesson 59)."""
    from opengo.config import MIN_WINDOW
    from opengo.context.hardware import gb, model_facts
    word = args.strip().lower().replace(",", "").replace("_", "")
    if not word:
        lines = [f"context window: {session.window:,} tokens ({session.window_reason})"]
        if session.budget_reason:
            lines.append(session.budget_reason)
        facts = model_facts(session.provider.model, session.settings.base_url) if session.settings.provider == "ollama" else None
        if facts is not None:
            lines.append(f"{facts.name}: up to {facts.max_window:,} tokens; {gb(facts.weights)} of weights + "
                         f"{gb(facts.per_token() * 8192)} of cache per 8K (half that with OLLAMA_KV_CACHE_TYPE=q8_0)")
        lines.append(session.engine_text() + " · /engine changes it")
        lines.append("/window 16384 sets a size, /window auto measures what your computer runs fast (the context guide has the trade-offs)")
        return "\n".join(lines)
    value = "auto" if word == "auto" else int(word[:-1]) * 1024 if word[:-1].isdigit() and word.endswith("k") else int(word) if word.isdigit() else None
    if value is None or (value != "auto" and value < MIN_WINDOW):
        return f"usage: /window [TOKENS|auto]: a number of at least {MIN_WINDOW:,} (16384, or 16k), or auto"
    if value == "auto" and session.settings.provider == "ollama" and not session.direct():
        session.ui.info("measuring: loading the model at several sizes, which takes a few minutes ...")      # scale S2
    why = session.set_window(value, fresh=value == "auto")
    return f"context window: {session.window:,} tokens ({why}). The model is loaded again at the new size, once."


def _engine(session, args):
    """/engine [direct|ollama]: who runs the local model (ADR 0066)."""
    from opengo.config import ENGINES
    word = args.strip().lower()
    if word and word not in ENGINES:
        return "usage: /engine [direct|ollama]"
    if word and session.settings.provider != "ollama":
        return f"/engine is for a local Ollama model; this chat uses {session.settings.provider}"
    if word:
        session.set_engine(word)
    keep = f' To keep it: "engine": "{word}" in ~/.harness/settings.json' if word else ""
    return session.engine_text() + "." + keep


def _thinking(session, args):
    """/thinking: what the model thought during the last request (in the terminal it is one line, and Ctrl+O opens it)."""
    thoughts = getattr(session.ui, "thoughts", None)
    return thoughts() or "no thinking in the last request" if thoughts else "the thinking is shown in the conversation itself"


def _hud(session, args):
    """/hud: a full-screen live dashboard (GPU, context, speed, cost, clock), until a key is pressed."""
    from opengo.tui.hud import run
    return run(session)


def _progress(session, args):
    """/progress [show|start|stop|update [FOCUS]|clear|trust]: the project's progress journal."""
    from opengo.config import write_local_setting
    word, _, rest = args.strip().partition(" ")
    jf, root = session.journal, session.ws.root
    if word in ("", "show"):
        doc = jf.read()
        mode = session.settings.journal
        if doc is None:
            return ("no progress journal in this project. /progress start begins one: later chats then start from where this one stopped."
                    + (" (it is turned off: \"journal\": \"off\")" if mode == "off" else ""))
        status = {"off": "off: not read or updated", "on": "on", "ask": "on (the file exists)"}[mode]
        trust = "untrusted: written after untrusted content was read (/progress trust once you have checked it)" if doc.tainted else "yours"
        return "\n".join([f"{jf.path}  [{status}]", f"last updated {doc.updated or '?'} by {doc.updated_by or '?'} · {trust}", "", doc.body])
    if word == "start":
        write_local_setting(root, "journal", "on")
        session.settings.journal = "on"
        ok = session.checkpoint("started")
        return "the progress journal is on: later chats start from it" if ok else "the journal is on, but the first update didn't work (see above); /progress update tries again"
    if word == "stop":
        write_local_setting(root, "journal", "off")
        session.settings.journal = "off"
        return f"the progress journal is off: it is no longer read or updated. {jf.path.name} is kept; /progress start turns it on again"
    if word == "update":
        if session.settings.journal == "off":
            return "the progress journal is off. /progress start turns it on"
        return "updated" if session.checkpoint("asked for", rest) else "not updated (see above)"
    if word == "clear":
        return "deleted the progress journal" if jf.delete() else "there is no progress journal to delete"
    if word == "trust":
        doc = jf.read()
        if doc is None:
            return "there is no progress journal"
        if not doc.tainted:
            return "the journal is already yours"
        doc.trust, doc.sources = "clean", []
        jf.write(doc)
        session.reload_memory()
        return "the journal is now yours: it no longer counts as untrusted (in a folder you haven't trusted it is still read as information)"
    return "usage: /progress [show|start|stop|update [what to stress]|clear|trust]"


def _compact(session, args):
    """/compact [what to keep in mind]: replace the older conversation with a summary, now."""
    from opengo.context.tokens import estimate_tokens
    done = session.agent.compact(args.strip() or None)
    if done is None:
        error = session.agent.compact_error
        return f"couldn't summarise: {error}" if error else "nothing to summarise yet: the conversation is still short"
    return (f"summarised {done.removed} messages into ~{estimate_tokens(done.summary):,} tokens: the conversation went from "
            f"~{done.before:,} to ~{done.after:,} tokens" + (" (the summary is marked untrusted: this chat read content you may not trust)"
                                                                if done.fenced else ""))


def _prompt(session, args):
    """/prompt · /prompt full: the system prompt's sections, what each costs, and what was shrunk or dropped."""
    from opengo.context.prompt import PROMPT_SHARE, PROMPT_SHARE_SMALL, STABILITY_NAMES
    built = session.prompt
    if args == "full":
        return built.text
    budget = f"{built.budget:,}" if built.budget else "no limit"
    lines = [f"system prompt: ~{built.tokens:,} tokens of a {budget} budget "
             f"({session.context.window:,}-token window, {int((PROMPT_SHARE_SMALL if session.profile == 'small' else PROMPT_SHARE) * 100)}% allowed)",
             f"profile: {session.profile} ({session.profile_why})"]
    for part in built.parts:
        lines.append((f"  {part.name:<18} {part.tokens:>6,}  changes: {STABILITY_NAMES.get(part.stability, part.stability):<16}"
                      + (f"  [{part.note}]" if part.note else "")).rstrip())
    if built.over_budget:
        lines.append("over budget: only required sections are left. A bigger window (context_window) gives it room")
    lines.append("Sections are ordered by how often they change, so a model server can reuse its work on the start of the prompt. "
                 "/prompt full prints it.")
    return "\n".join(lines)


def _audit(session, args):
    """/audit [N] · /audit verify"""
    from opengo.audit import format_entry, verify
    log = session.audit_log
    if log is None:
        return "the audit log is off (set \"audit_log\": true in your settings to keep one)"
    if args == "verify":
        ok, count, why = verify(log.path)
        return f"{log.path}: {count} entries, chain intact" if ok else f"{log.path}: BROKEN after {count} entries: {why}"
    n = int(args) if args.isdigit() else 15
    rows = [format_entry(e) for e in log.tail(n)]
    return "\n".join([f"audit log: {log.path} (this chat is session {log.session})", *rows]) if rows else "the audit log is empty"


def _limits(session, args):
    """/limits: what this chat has used, against each limit."""
    limits, cost = session.limits, session.costs.cost()
    spent = None if cost is None else cost - session.cost_base
    minutes = (time.monotonic() - limits.started) / 60

    def row(name, used, limit):
        shown = "no limit" if limit is None else limit if isinstance(limit, str) else f"{limit:,}"
        return f"{name:<11} {used} of {shown}"
    return "\n".join([row("tool calls", limits.tool_calls, limits.max_tool_calls),
                      row("tokens", f"{limits.tokens:,}", limits.max_tokens),
                      row("cost", "price unknown" if spent is None else f"${spent:.2f}",
                          None if limits.max_cost is None else f"${limits.max_cost:.2f}"),
                      row("minutes", f"{minutes:.0f}", limits.max_minutes),
                      "Limits are per chat (/reset starts again). Change them under \"limits\" in your user or local settings."])


def _taint(session, args):
    """/taint · /taint clear"""
    taint = session.permissions.taint
    if args == "clear":
        session.audit("taint_cleared", sources=list(taint.sources))
        taint.clear()
        return "cleared: broad approvals (modes, rules for a whole tool) apply again"
    where = "trusted" if taint.trusted else "NOT trusted (/trust to trust it)"
    if not taint.active:
        return f"nothing untrusted has been read in this chat. This folder is {where}."
    listing = "\n".join(f"  {s}" for s in taint.sources)
    return (f"untrusted content read in this chat:\n{listing}\nUntil you /taint clear (or /reset), only rules "
            f"you wrote run without asking. This folder is {where}.")


def _export(session, args):
    """/export [md|tex|pdf] [file] [--last]"""
    import datetime

    from opengo.context.compact import is_summary
    from opengo.export import ExportError, chat_markdown, export
    words = args.split()
    last = "--last" in words
    words = [w for w in words if w != "--last"]
    fmt = (words[0] if words else "pdf").lower().lstrip(".")
    if fmt not in ("md", "tex", "pdf"):
        return "usage: /export [md|tex|pdf] [file] [--last]"
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    target = session.ws.path(words[1]) if len(words) > 1 else session.ws.root / ".harness" / "exports" / f"chat-{stamp}"
    everything = [session.agent.messages[0], *session.agent.archive, *session.agent.messages[1:]]   # summarised messages too
    first = next((m.content for m in everything if m.role == "user" and not is_summary(m)), "OpenGo chat")
    title = first.splitlines()[0][:70].replace('"', "'")
    if fmt == "pdf":
        session.ui.info("building the PDF (the first time can take a minute)...")
    try:
        written = export(chat_markdown(everything, title, session.provider.model, last), fmt, target)
    except ExportError as e:
        return str(e)
    return f"wrote {written}"


def _mcp(session, args):
    """/mcp [NAME]: the MCP servers, or the tools one of them gives the agent (Lesson 51)."""
    from opengo.mcp import UNSAFE, LazyServer, tool_name
    if not session.mcp:
        return "no MCP servers: add one to \"mcp_servers\" in ~/.harness/settings.json (docs/user-guide/mcp.md)"
    name = args.strip()
    if name:
        server = session.mcp.get(name)
        if server is None:
            return f"no MCP server '{name}' (yours: {', '.join(session.mcp)})"
        if isinstance(server, str):
            return f"{name} didn't start: {server}"
        tools = [t for t in session.agent.tools if t.name.startswith(tool_name(name, ""))]
        return "\n".join(f"{t.name}\n    {t.description.splitlines()[0] if t.description else ''}" for t in tools) or f"{name} offers no tools"
    rows = []
    for name, server in session.mcp.items():
        if isinstance(server, str):
            rows.append(f"{name:<14} failed   {server}")
            continue
        about = server.info.get("serverInfo") if isinstance(server.info.get("serverInfo"), dict) else {}
        what = UNSAFE.sub("", f"{about.get('name', '')} {about.get('version', '')}".strip())[:60]   # the server's own words: no terminal codes
        count = sum(t.name.startswith(tool_name(name, "")) for t in session.agent.tools)
        state = "stopped" if server.closed else "running"
        shown = f"{count} tool{'s' if count != 1 else ''}"
        if isinstance(server, LazyServer) and server.real is None:     # scale S5: known from its cache, not started yet
            state, shown = "not started yet", f"(cached tools: {count})"
        rows.append(f"{name:<14} {state:<8} {shown}{', trusted' if server.trusted else ''}"
                    f"{f'  ({what})' if what else ''}  log: {server.log}")
    return "\n".join(rows) + "\n/mcp NAME lists a server's tools."


def _graph(session, args):
    """/graph: refresh the code graph, write its offline HTML map and open it."""
    from opengo.graph.view import make_map
    try:
        return f"map: {make_map(session.ws.root)}"
    except ValueError as e:                        # the home folder or a drive root
        return str(e)


def _tools(session, args):
    rows = []
    registry = session.agent.tools
    for tool in registry:
        if not tool.is_enabled():                   # exit_plan_mode outside plan mode, use_skill with no skills: not part of what the model has
            continue
        flags = []
        if callable(tool.read_only):
            flags.append("read-only for some calls")
        elif tool.read_only:
            flags.append("read-only")
        else:
            flags.append("can change things")
        if tool.concurrency_safe is True:
            flags.append("parallel")
        if tool.name in registry.deferred and tool.name not in registry.loaded:
            flags.append("held back: found with tool_search")
        rows.append(f"{tool.name:<12} {', '.join(flags):<22} {tool.description.splitlines()[0]}")
    return "\n".join(rows)


# Measured (Lesson 24): without the first sentence the model ran a test file directly, got an
# import error, and "fixed" the package structure instead of the bug.
FIX_TESTS = """Fix the failing tests. Follow these steps exactly:
1. Find the project's root: use glob to find conftest.py, pyproject.toml, pytest.ini or setup.cfg.
   The folder that holds it is the project root (not its tests/ folder).
2. Run the tests from that folder with run_shell: `cd <project root> && python -m pytest -q`
   (or the command its README gives). Read the result.
3. If a test fails, the bug is in the code being tested, not in the tests, imports or project setup:
   read that code, fix it with edit_file, and run the tests again the same way as in step 2.
4. Repeat until every test passes (at most 3 rounds), then say in a few lines what you changed.
$ARGUMENTS"""

INIT = """Write a HARNESS.md for this project: notes for a coding agent that will work here later.
1. Look at the project first: list_dir the root, then read the README and the build or config files (pyproject.toml, package.json, Makefile ...).
2. Write HARNESS.md in the project root with write_file. Plain Markdown, under 40 lines, concrete, and checked against what you read:
   - how to run the tests and the linter: the exact commands, and which folder to run them from
   - the layout: which folder holds what
   - the conventions the code follows, and anything that must not be touched
Do not write a command you did not see in the project. $ARGUMENTS"""

EXPLAIN = """Explain $ARGUMENTS: what it does, how the main parts fit together, and anything surprising.
Read the code first; quote line numbers."""


def builtin_commands() -> list[Command]:
    return [
        Command("help", "list the commands", run=_help),
        Command("doctor", "check the installation: settings, keys, Ollama, locks (`opengo doctor --fix` repairs what is safe)", run=_doctor),
        Command("reset", "start a new chat (the old one stays saved)", run=_reset, aliases=("clear", "new")),
        Command("chats", "the saved chats of this project", run=_chats),
        Command("resume", "go back to a saved chat", run=_resume, argument_hint="NUMBER|WORDS"),
        Command("continue", "carry on a request that was cut off: the agent checks the current state first (after /resume)",
                run=_continue),
        Command("why", "what blocked the last calls that did not run: the rule, the mode, the workspace edge, a hook, or your own no", run=_why),
        Command("btw", "ask a side question; the answer never enters the chat (it works while a request runs on the web page)", run=_btw,
                argument_hint="QUESTION"),
        Command("advisor", "a second model that reviews the work as it goes: on, off, or show its settings",
                run=_advisor, argument_hint="[on|off]"),
        Command("rename", "name this chat", run=_rename, argument_hint="TITLE"),
        Command("fork", "copy this chat into a new one and carry on there", run=_fork, argument_hint="[TITLE]"),
        Command("undo", "put back the files the last request changed", run=_undo, argument_hint="[show|force]"),
        Command("rewind", "go back to before one of this chat's requests (files, conversation, or both)", run=_rewind,
                argument_hint="[N [code|chat|both] [show|force]]"),
        Command("plan", "the agent looks around and writes a plan; nothing changes until you approve it", run=_plan,
                argument_hint="[TASK|show|off]"),
        Command("skills", "the skills the agent can load; `reload` reads them again", run=_skills, argument_hint="[reload]"),
        Command("plugin", "plugins: someone's commands, skills, agents and styles, with your options", run=_plugin,
                argument_hint="[install PATH|URL | enable|disable|remove NAME | config NAME [KEY VALUE]]", aliases=("plugins",)),
        Command("tasks", "the commands running in the background; `stop ID`, `output ID [LINES]`", run=_tasks, argument_hint="[stop ID | output ID [LINES]]"),
        Command("agents", "the sub-agents the agent can hand jobs to; `reload` reads the definitions again", run=_agents, argument_hint="[reload]"),
        Command("todo", "the agent's todo list for this request; `clear` empties it", run=_todo, argument_hint="[clear]"),
        Command("cost", "tokens and cost so far, per model", run=_cost),
        Command("config", "the settings in effect and where each came from", run=_config),
        Command("model", "show the model, or switch to another one", run=_model, argument_hint="[name]"),
        Command("provider", "the providers and their keys, or switch to one (the chat goes on)", run=_provider,
                argument_hint="[NAME [MODEL] [--base-url URL]]"),
        Command("key", "set or forget a provider's API key (asked for hidden, saved in ~/.harness/.env)", run=_key, argument_hint="NAME [--forget]"),
        Command("models", "the models a provider offers", run=_models, argument_hint="[PROVIDER]"),
        Command("tools", "the tools the agent can use", run=_tools),
        Command("graph", "open the code graph: an interactive map of this project's files", run=_graph),
        Command("mcp", "the MCP servers and their tools", run=_mcp, argument_hint="[NAME]"),
        Command("style", "list output styles, or switch to one", run=_style, argument_hint="[name]"),
        Command("mode", "show the permission mode, or switch to another one", run=_mode, argument_hint="[mode]"),
        Command("trust", "trust this folder: its files are yours, not untrusted content", run=_trust_command(True)),
        Command("untrust", "stop trusting this folder", run=_trust_command(False)),
        Command("context", "where the conversation's tokens go, against the model's window", run=_context),
        Command("window", "show or change the context window: a size, or auto for your GPU", run=_window, argument_hint="[tokens|auto]"),
        Command("engine", "who runs the local model: ollama, or direct (faster in long chats on a small GPU)", run=_engine, argument_hint="[direct|ollama]"),
        Command("thinking", "what the model thought during the last request (Ctrl+O opens it too)", run=_thinking),
        Command("hud", "a full-screen live dashboard: GPU, context, speed, cost; any key returns", run=_hud),
        Command("memory", "the HARNESS.md notes the agent was given; `reload` reads them again", run=_memory, argument_hint="[reload]"),
        Command("remember", "add a line to this project's HARNESS.md (--user: for every project, --local: just yours)", run=_remember,
                argument_hint="[--user|--local] TEXT"),
        Command("progress", "the project's progress journal: show, start, stop, update, clear, trust", run=_progress,
                argument_hint="[show|start|stop|update|clear|trust]"),
        Command("compact", "replace the older conversation with a summary, to make room", run=_compact,
                argument_hint="[what to keep in mind]"),
        Command("prompt", "the system prompt's sections and what each costs", run=_prompt, argument_hint="[full]"),
        Command("audit", "the audit log: recent entries, or `verify` to check it wasn't altered", run=_audit, argument_hint="[N|verify]"),
        Command("limits", "what this chat has used against its limits", run=_limits),
        Command("hooks", "the hooks in your settings, and whether each runs", run=_hooks),
        Command("taint", "what untrusted content this chat has read; clear it", run=_taint, argument_hint="[clear]"),
        Command("permissions", "the permission rules; add or remove one for this session", run=_permissions,
                argument_hint="[allow|ask|deny|remove RULE]"),
        Command("export", "save the chat (or the last answer) as Markdown, LaTeX or PDF", run=_export,
                argument_hint="[md|tex|pdf] [file] [--last]"),
        Command("bye", "quit", run=lambda session, args: None, aliases=("exit", "quit")),
        Command("fix-tests", "run the tests, fix failures, repeat until they pass", kind="prompt",
                template=FIX_TESTS, argument_hint="[what to focus on]"),
        Command("explain", "explain a file or folder", kind="prompt", template=EXPLAIN, argument_hint="@path"),
        Command("init", "have the agent write a HARNESS.md for this project", kind="prompt", template=INIT, argument_hint="[what to cover]"),
    ]


def load_commands(workspace: Path) -> CommandRegistry:
    """Built-ins, then ~/.harness/commands, then <workspace>/.harness/commands (later wins)."""
    registry = CommandRegistry()
    for command in builtin_commands():
        registry.add(command)
    registry.load_folder(USER_DIR / "commands", "user")
    registry.load_folder(workspace / ".harness" / "commands", "project")
    from opengo import config, plugins
    for folder, source, fill in plugins.folders(config.USER_DIR, "commands"):      # last: yours win (Lesson 61)
        registry.load_folder(folder, source, fill)
    from opengo.security.trust import is_trusted
    from opengo.skills import command_text, load_skills
    skills, _ = load_skills(workspace, USER_DIR, is_trusted(workspace, USER_DIR))
    for skill in skills.values():                  # a skill is also a command: `/name what to do` loads it and sends the request (Lesson 49)
        if skill.name not in registry.commands:    # but never replaces a command or a built-in
            registry.add(Command(skill.name, skill.description, kind="prompt", template=command_text(skill), argument_hint="[what to do]",
                                 source=f"skill ({skill.source})"))
    return registry
