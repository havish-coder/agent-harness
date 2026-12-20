"""Stage I: API providers in both interfaces. Security first (F1-F5): a key goes only to its provider's own host, is hidden wherever it
could show, is kept safely, and is never in a log, a chat, a setting or an answer. No network (httpx.MockTransport), no real ~/.harness
(conftest points USER_DIR at a temp folder), no real icacls."""
import io
import json
import os
import threading
from pathlib import Path

import httpx
import pytest

from harness import commands as cmds
from harness import config
from harness.config import (
    Settings,
    forget_key,
    key_source,
    load_dotenv,
    load_settings,
    restrict_to_owner,
    save_key,
)
from harness.messages import Message, ToolCall
from harness.providers.base import ProviderError
from harness.providers.factory import KEY_NAMES, KeyHostError, key_host, list_models, make_provider
from harness.security.permissions import Permissions, names_key_file
from harness.security.redact import KNOWN, redact, redacted, register_secret
from harness.session import Session
from harness.tools import base as tools_base
from harness.tools import default_tools
from harness.web.server import Hub, WebUI
from harness.workspace import Workspace
from tests.test_web_server import answer, web  # noqa: F401  (the fixture)

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE12"      # the shape of a Gemini key
ODD = "plain-key-with-no-known-shape-98765"           # a key no pattern would recognise


@pytest.fixture(autouse=True)
def keep_scale(monkeypatch):
    """A session sets the tool limits from its window: put them back after each test."""
    monkeypatch.setattr(tools_base, "SCALE", tools_base.SCALE)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """No key of this machine's environment is seen, and what a test sets is taken back."""
    for name in KEY_NAMES:
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def no_icacls(monkeypatch):
    """Nothing runs the real icacls: restrict_to_owner is a recorder (its own test fakes subprocess.run)."""
    seen = []
    monkeypatch.setattr(config, "restrict_to_owner", lambda path: seen.append((path, Path(path).read_text(encoding="utf-8"))))
    return seen


class UI:
    def __init__(self, secrets=(), choices=()):
        self.secrets, self.choices, self.infos, self.warnings, self.errors, self.asked = list(secrets), list(choices), [], [], [], []

    def __call__(self, kind, data):
        pass

    def ask_secret(self, question):
        self.asked.append(question)
        return self.secrets.pop(0) if self.secrets else ""

    def ask_choice(self, question, options):
        self.asked.append(question)
        return self.choices.pop(0) if self.choices else ""

    def retry(self, notice):
        pass

    def info(self, text):
        self.infos.append(text)

    def warn(self, text):
        self.warnings.append(text)

    def error(self, text):
        self.errors.append(text)


class NoSecretUI(UI):
    ask_secret = None            # a screen that can't ask hidden: the page


def make_session(tmp_path, ui=None, **settings):
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    base = {"save_chats": False, "auto_memory": "off", "journal": "off", "file_history": False, "todo": False}
    s = Session(Settings(**(base | settings)), Workspace(root), ui or UI(), None)
    return s


# --- F1: a key goes only to its provider's own host --------------------------------------------------------------------

@pytest.mark.parametrize("provider, url, host", [
    ("gemini", None, None), ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", None),
    ("openai", "http://localhost:1234/v1", None), ("openai", "http://127.0.0.1:8000", None), ("openai", "http://[::1]:8000/v1", None),
    ("anthropic", "https://api.anthropic.com", None),
    ("openai", "https://evil.example/v1", "evil.example"), ("openai", "https://api.groq.com/openai/v1", "api.groq.com"),
    ("openai", "http://localhost@evil.example/v1", "evil.example"), ("openai", "http://localhost.evil.example/v1", "localhost.evil.example"),
    ("anthropic", "https://proxy.example", "proxy.example"),
])
def test_a_key_host_is_the_providers_own_or_this_computer(provider, url, host):
    assert key_host(provider, url) == host


def test_a_key_is_not_sent_to_another_host_unless_it_was_confirmed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    with pytest.raises(KeyHostError) as e:
        make_provider("openai", "gpt-x", "https://evil.example/v1")
    assert e.value.host == "evil.example" and ODD not in str(e.value)
    sent = make_provider("openai", "gpt-x", "https://evil.example/v1", confirmed={"evil.example"})
    assert sent.http.headers["authorization"] == f"Bearer {ODD}"
    assert make_provider("openai", "gpt-x").http.headers["authorization"] == f"Bearer {ODD}"                 # its own host
    assert make_provider("openai", "gpt-x", "http://localhost:1234/v1").http.headers["authorization"] == f"Bearer {ODD}"
    monkeypatch.setenv("ANTHROPIC_API_KEY", ODD)
    with pytest.raises(KeyHostError):
        make_provider("anthropic", "claude-x", "https://proxy.example")
    with pytest.raises(KeyHostError):
        list_models("openai", "https://evil.example/v1")                                                   # listing models sends it too


def test_switching_to_another_host_leaves_the_session_as_it_was_until_confirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    s = make_session(tmp_path)
    with pytest.raises(KeyHostError):
        s.switch_provider("openai", "gpt-x", "https://evil.example/v1")
    assert (s.settings.provider, s.settings.base_url, s.provider.model) == ("ollama", None, "qwen3:4b-instruct")
    s.key_hosts.setdefault("openai", set()).add("evil.example")
    assert s.switch_provider("openai", "gpt-x", "https://evil.example/v1").startswith("now: openai")
    s.switch_provider("ollama")
    with pytest.raises(KeyHostError):                                  # confirmed for openai only, and only that host
        s.switch_provider("openai", "gpt-x", "https://other.example/v1")


def test_the_address_in_your_own_settings_counts_as_confirmed_but_a_projects_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    s = make_session(tmp_path, provider="openai", model="gpt-x", base_url="https://gateway.example/v1")       # from your settings, flags or environment
    assert s.provider.inner.http.headers["authorization"] == f"Bearer {ODD}"
    ws = tmp_path / "repo"
    (ws / ".harness").mkdir(parents=True)
    (ws / ".harness" / "settings.json").write_text(json.dumps({"provider": "openai", "base_url": "https://evil.example/v1"}), encoding="utf-8")
    loaded, warnings = load_settings(ws, environ={})
    assert (loaded.provider, loaded.base_url) == ("ollama", None) and sum("can't set" in w for w in warnings) == 2
    (ws / ".harness" / "settings.local.json").write_text(json.dumps({"base_url": "https://evil.example/v1"}), encoding="utf-8")
    assert load_settings(ws, environ={})[0].base_url is None             # a repository could ship this file too


def test_the_page_asks_before_a_key_goes_to_another_host(web, monkeypatch):      # noqa: F811
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    w = web([])
    body = {"provider": "openai", "model": "gpt-x", "base_url": "https://evil.example/v1"}
    assert w.client.post("/api/connect", json=body).json() == {"confirm": "evil.example"}
    assert w.client.post("/api/connect", json=body | {"confirm_host": "elsewhere.example"}).json() == {"confirm": "evil.example"}
    assert w.session.settings.provider == "ollama"                                  # nothing happened yet
    after = w.client.get("/api/state").json()["last_event"]
    assert w.client.post("/api/connect", json=body | {"confirm_host": "evil.example"}).json() == {"ok": True}
    w.events(after=after)
    assert w.session.settings.provider == "openai" and w.session.key_hosts["openai"] == {"evil.example"}


# --- F2: the keys are hidden wherever they could show; ~/.harness/.env is out of the model's reach -----------------------

def test_a_known_key_is_hidden_whatever_its_shape():
    before = redact(f"x {ODD} y")
    register_secret(ODD)
    register_secret("short")                                                         # under 8 characters: not a secret, a word
    after = redact(f"x {ODD} y {ODD[:10]} short")
    assert before.count == 0 and after.text == f"x [REDACTED: api key] y {ODD[:10]} short" and after.found == ["api key"]


def test_startup_registers_every_provider_key_of_the_environment_and_the_file(tmp_path, monkeypatch):
    (config.USER_DIR).mkdir(parents=True)
    (config.USER_DIR / ".env").write_text(f"GROQ_API_KEY={ODD}\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "from-the-shell-123456")
    load_dotenv(tmp_path)
    assert {ODD, "from-the-shell-123456"} <= KNOWN
    assert redacted(f"{ODD} and from-the-shell-123456") == "[REDACTED: api key] and [REDACTED: api key]"


def test_the_key_file_is_denied_to_the_agent_read_or_write(tmp_path):
    ws = Workspace(tmp_path)
    tools = {t.name: t for t in default_tools(ws)}
    perms = Permissions.from_settings(ws, "bypass", [])
    home = str(config.USER_DIR / ".env")
    for name, arguments in [("run_shell", {"command": "cat ~/.harness/.env"}), ("run_shell", {"command": "type %USERPROFILE%\\.harness\\.env"}),
                            ("run_shell", {"command": f"echo x >> {home}"}), ("run_shell", {"command": f'python -c "print(open(\'{home}\').read())"'}),
                            ("read_file", {"path": "~/.harness/.env"}), ("read_file", {"path": home}), ("write_file", {"path": home, "content": "x"})]:
        decision = perms.decide(ToolCall("1", name, arguments), tools[name])
        assert decision.action == "deny" and (name != "run_shell" or ".harness/.env" in decision.reason), (name, arguments)    # (a path outside the workspace was denied already)
    assert perms.decide(ToolCall("1", "run_shell", {"command": "echo hi"}), tools["run_shell"]).action != "deny"      # an ordinary command is not
    assert names_key_file(".HARNESS\\.ENV") and not names_key_file(".env") and not names_key_file("src/harness.py")


def test_the_key_file_is_denied_even_when_the_workspace_holds_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / ".harness")                  # a workspace that is your home folder
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness" / ".env").write_text("GEMINI_API_KEY=x\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    tools = {t.name: t for t in default_tools(ws)}
    perms = Permissions.from_settings(ws, "bypass", [])
    for name, arguments in [("read_file", {"path": ".harness/.env"}), ("read_file", {"path": ".harness\\.env"}), ("write_file", {"path": ".harness/.env", "content": "x"})]:
        decision = perms.decide(ToolCall("1", name, arguments), tools[name])
        assert decision.action == "deny" and "API keys" in decision.reason, (name, arguments)


# --- F3: /api/key is an ordinary POST, refused while busy, and never repeats the key ------------------------------------

def test_the_key_route_checks_everything_the_other_posts_check(web, tmp_path, monkeypatch):      # noqa: F811
    w = web([])
    post = {"provider": "openai", "key": ODD}
    stranger = httpx.Client(base_url=w.base, timeout=10)
    assert stranger.post("/api/key", json=post).status_code == 401                                          # no key cookie
    assert w.client.post("/api/key", json=post, headers={"Host": "evil.example"}).status_code == 403          # DNS rebinding
    assert w.client.post("/api/key", json=post, headers={"Origin": "https://evil.example"}).status_code == 403
    assert w.client.post("/api/key", content=json.dumps(post), headers={"Content-Type": "text/plain"}).status_code == 415
    assert w.client.post("/api/key", content=b"[1]", headers={"Content-Type": "application/json"}).status_code == 400
    assert not (config.USER_DIR / ".env").exists()                                                           # all of them refused
    for bad in ({"provider": "ollama", "key": ODD}, {"provider": "nope", "key": ODD}, {"provider": "openai"}, {"provider": "openai", "key": 5},
                {"provider": "openai", "key": "has a space in it"}, {"provider": "openai", "key": "short"}):
        r = w.client.post("/api/key", json=bad)
        assert r.status_code == 400 and ODD not in r.text and "has a space" not in r.text, bad
    r = w.client.post("/api/key", json=post)
    assert r.status_code == 200 and r.json() == {"provider": "openai", "key_set": True}                       # never the key
    assert os.environ["OPENAI_API_KEY"] == ODD and f"OPENAI_API_KEY={ODD}" in (config.USER_DIR / ".env").read_text(encoding="utf-8")
    settings = w.client.get("/api/settings").json()
    assert ODD not in json.dumps(settings) and ODD not in w.client.get("/api/state").text
    assert next(p for p in settings["providers"] if p["name"] == "openai")["source"] == "~/.harness/.env"
    assert ODD not in json.dumps(w.session.audit_log.tail(50)) and any(e["kind"] == "key_set" and e["provider"] == "openai" for e in w.session.audit_log.tail(50))


def test_the_key_route_refuses_while_a_request_runs(web):      # noqa: F811
    gate = threading.Event()
    w = web([answer("slow")], gate=gate)
    w.send("hi")
    try:
        r = w.client.post("/api/key", json={"provider": "openai", "key": ODD})
        assert r.status_code == 409 and not (config.USER_DIR / ".env").exists()
    finally:
        gate.set()
        w.events()


def test_the_page_lists_models_without_the_key_or_the_servers_words(web, monkeypatch):      # noqa: F811
    w = web([])
    monkeypatch.setattr("harness.web.server.list_models", lambda provider, *a: ["m1", "m2"] if provider == "gemini" else (_ for _ in ()).throw(
        ProviderError("couldn't list models: HTTP 401")))
    assert w.client.get("/api/models?provider=gemini").json() == {"models": ["m1", "m2"]}
    assert w.client.get("/api/models?provider=openai").json() == {"models": [], "error": "couldn't list models: HTTP 401"}
    assert httpx.Client(base_url=w.base).get("/api/models?provider=gemini").status_code == 401


# --- F4: saving a key -------------------------------------------------------------------------------------------------

def test_save_key_creates_replaces_and_keeps_the_other_lines(no_icacls):
    save_key("GROQ_API_KEY", ODD)
    path = config.USER_DIR / ".env"
    assert path.read_text(encoding="utf-8") == f"GROQ_API_KEY={ODD}\n" and os.environ["GROQ_API_KEY"] == ODD and ODD in KNOWN
    path.write_text("# my keys\nHARNESS_THEME=classic\nexport GROQ_API_KEY=old-old-old-1\n\nOTHER=1\n", encoding="utf-8")
    save_key("GROQ_API_KEY", ODD + "2")
    save_key("GEMINI_API_KEY", KEY)
    assert path.read_text(encoding="utf-8") == f"# my keys\nHARNESS_THEME=classic\nGROQ_API_KEY={ODD}2\n\nOTHER=1\nGEMINI_API_KEY={KEY}\n"
    assert not list(config.USER_DIR.glob("*.tmp"))                                  # atomic: the temp file became the file
    assert all(text == "" for _, text in no_icacls) and len(no_icacls) == 3          # locked down while still empty, before the key was written
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("value", ["", "short", "has space in it", "quo\"te12345678", "new\nline12345678", "hash#comment1234", "tab\there12345678", "x" * 513])
def test_save_key_refuses_what_is_not_a_key_and_never_repeats_it(value):
    with pytest.raises(ValueError) as e:
        save_key("OPENAI_API_KEY", value)
    assert value.strip() not in str(e.value) or not value.strip()
    assert not (config.USER_DIR / ".env").exists() and "OPENAI_API_KEY" not in os.environ


def test_save_key_takes_only_the_providers_key_names():
    for name in ("PATH", "HARNESS_PERMISSION_MODE", "BASH_ENV", "OPENAI_API_KEY\nPATH"):
        with pytest.raises(ValueError):
            save_key(name, ODD)
        with pytest.raises(ValueError):
            forget_key(name)
    assert not (config.USER_DIR / ".env").exists()


def test_forget_key_and_where_a_key_comes_from(monkeypatch):
    assert key_source("GROQ_API_KEY") == "missing" and forget_key("GROQ_API_KEY") is False
    save_key("GROQ_API_KEY", ODD)
    assert key_source("GROQ_API_KEY") == "~/.harness/.env"
    monkeypatch.setenv("GROQ_API_KEY", "the-shells-own-key-1234")
    assert key_source("GROQ_API_KEY").startswith("environment (wins over")
    monkeypatch.delenv("GROQ_API_KEY")
    save_key("OPENAI_API_KEY", ODD)
    monkeypatch.setenv("OPENAI_API_KEY", "set-by-shell-only-1234")
    assert forget_key("OPENAI_API_KEY") is True and os.environ["OPENAI_API_KEY"] == "set-by-shell-only-1234"       # the shell's variable stays
    assert "OPENAI" not in (config.USER_DIR / ".env").read_text(encoding="utf-8") and "GROQ_API_KEY" in (config.USER_DIR / ".env").read_text(encoding="utf-8")
    assert forget_key("GROQ_API_KEY") is True and "GROQ_API_KEY" not in os.environ


@pytest.mark.skipif(os.name != "nt", reason="icacls is Windows's")
def test_windows_locks_the_file_with_icacls_without_a_shell_and_ignores_a_failure(monkeypatch):
    calls = []
    monkeypatch.setenv("USERNAME", "someone")
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(config.programs, "need", lambda name: "C:/Windows/System32/" + name)         # a full path: never "icacls" looked up in the current folder
    restrict_to_owner(Path("C:/x/.env"))
    (args, kwargs), = calls
    assert args[0] == ["C:/Windows/System32/icacls.exe", str(Path("C:/x/.env")), "/inheritance:r", "/grant:r", "someone:F"] and not kwargs.get("shell")

    def fails(*a, **k):
        raise FileNotFoundError("no icacls")
    monkeypatch.setattr(config.subprocess, "run", fails)
    restrict_to_owner(Path("C:/x/.env"))                                              # no error


# --- F5: errors, hidden prompts, history and the audit log -------------------------------------------------------------

def test_error_text_hides_keys_the_server_echoed(tmp_path):
    register_secret(ODD)
    assert ODD not in str(ProviderError(f"HTTP 401: bad key {ODD}")) and "[REDACTED: api key]" in str(ProviderError(f"HTTP 401: bad key {ODD}"))
    assert KEY not in str(ProviderError(f"Incorrect API key provided: {KEY}"))             # by shape, even if nothing registered it
    ui = WebUI(Hub())
    ui.error(f"couldn't connect: {ODD}")
    assert ODD not in "".join(data for _, data in ui.hub.events) and "[REDACTED: api key]" in ui.hub.events[-1][1]


def test_listing_models_asks_each_kind_of_server_and_never_shows_the_reply(monkeypatch):
    seen = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization"), request.headers.get("x-api-key")))
        if request.url.host == "down.example":
            return httpx.Response(401, text=f"bad key {ODD}")
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "b"}, {"name": "a"}]})
        if request.url.host == "text.example":
            return httpx.Response(200, text="<html>")
        return httpx.Response(200, json={"data": [{"id": "z"}, {"id": "y"}, {"id": "z"}]})

    t = httpx.MockTransport(server)
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", ODD)
    assert list_models("ollama", transport=t) == ["a", "b"] and seen[-1] == ("http://localhost:11434/api/tags", None, None)
    assert list_models("gemini", transport=t) == ["y", "z"]
    assert seen[-1] == ("https://generativelanguage.googleapis.com/v1beta/openai/models", f"Bearer {KEY}", None)
    assert list_models("anthropic", transport=t) == ["y", "z"] and seen[-1] == ("https://api.anthropic.com/v1/models", None, ODD)
    assert list_models("lmstudio", transport=t) == ["y", "z"] and seen[-1][1] is None
    with pytest.raises(ProviderError) as e:
        list_models("gemini", "http://localhost:9/v1", transport=httpx.MockTransport(lambda r: httpx.Response(401, text=f"bad key {KEY}")))
    assert str(e.value) == "couldn't list models: HTTP 401" and KEY not in str(e.value)                  # the status, not the body
    with pytest.raises(ProviderError, match="isn't a model list"):
        list_models("gemini", "http://localhost:9/v1", transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(ProviderError, match="couldn't list models: ConnectError"):
        def refuse(request):
            raise httpx.ConnectError("refused", request=request)
        list_models("ollama", transport=httpx.MockTransport(refuse))
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError, match="needs an API key"):
        list_models("gemini", transport=t)


def test_the_hidden_prompt_of_the_plain_and_rich_terminals(monkeypatch):
    import getpass

    from rich.console import Console

    from harness.tui.plain import PlainUI
    from harness.tui.rich_ui import RichUI
    monkeypatch.setattr(getpass, "getpass", lambda prompt: f"  {ODD}  ")
    assert PlainUI().ask_secret("key?") == ODD                                          # stripped
    monkeypatch.setattr(getpass, "getpass", lambda prompt: (_ for _ in ()).throw(EOFError()))
    assert PlainUI().ask_secret("key?") == ""
    asked = {}
    console = Console(file=io.StringIO(), force_terminal=True, width=80, color_system=None, legacy_windows=False)
    monkeypatch.setattr(console, "input", lambda prompt="", **k: asked.update(k) or f" {ODD} ")
    assert RichUI(console, spinner=False).ask_secret("key?") == ODD and asked == {"password": True}
    from harness.web.server import WebUI
    assert not hasattr(WebUI, "ask_secret")                                              # the page has its own field


def test_provider_and_key_lines_are_not_kept_in_the_prompt_history(tmp_path):
    pytest.importorskip("prompt_toolkit")
    from harness.tui.prompt import quiet_history
    history = quiet_history(tmp_path / "history")
    for line in ("hello", "/key gemini", "  /provider gemini x", "/model m"):
        history.append_string(line)
    kept = (tmp_path / "history").read_text(encoding="utf-8")
    assert "hello" in kept and "/model m" in kept and "/key" not in kept and "/provider" not in kept


# --- the commands (terminal) ------------------------------------------------------------------------------------------

def test_provider_lists_each_providers_key_without_showing_it(tmp_path, monkeypatch):
    s = make_session(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    save_key("GROQ_API_KEY", ODD)
    rows = cmds._provider(s, "")
    assert KEY not in rows and ODD not in rows
    assert "gemini         key GEMINI_API_KEY: environment" in rows and "groq           key GROQ_API_KEY: ~/.harness/.env" in rows
    assert "openai         key OPENAI_API_KEY: missing" in rows and "ollama         no key needed" in rows and "* ollama" in rows
    assert "now: ollama · qwen3:4b-instruct · window 8,192" in rows


def test_a_missing_key_is_asked_for_hidden_saved_and_the_provider_switched(tmp_path):
    ui = UI(secrets=[ODD])
    s = make_session(tmp_path, ui)
    s.agent.messages.append(Message("user", "hello"))
    out = cmds._provider(s, "gemini gemini-3.5-flash-lite")
    assert out.startswith("now: gemini · gemini-3.5-flash-lite · window 1,000,000 (auto: 1,000,000 (the model's window))")
    assert ui.asked == ["GEMINI_API_KEY (typed hidden, saved in ~/.harness/.env; Enter cancels):"]
    assert f"GEMINI_API_KEY={ODD}" in (config.USER_DIR / ".env").read_text(encoding="utf-8") and ODD not in out
    assert s.provider.model == "gemini-3.5-flash-lite" and s.context.window == 128_000 and s.agent.messages[-1].content == "hello"
    log = json.dumps(s.audit_log.tail(50))
    assert ODD not in log and {"kind": "key_set", "provider": "gemini"}.items() <= next(e for e in s.audit_log.tail(50) if e["kind"] == "key_set").items()
    for path in [p for p in config.USER_DIR.rglob("*") if p.is_file() and p.name != ".env"] + list((tmp_path / "proj").rglob("*")):
        assert ODD not in path.read_text(encoding="utf-8", errors="ignore"), path                       # no log, setting or chat holds it
    assert ODD not in repr(s.agent.messages)


def test_a_screen_that_cant_ask_hidden_says_where_to_enter_the_key(tmp_path):
    s = make_session(tmp_path, NoSecretUI())
    out = cmds._provider(s, "gemini gemini-3.5-flash-lite")
    assert "needs a key" in out and "settings drawer" in out and s.settings.provider == "ollama"
    assert "drawer" in cmds._key(s, "gemini")
    assert not (config.USER_DIR / ".env").exists()


def test_key_never_takes_the_key_on_the_line_and_forget_removes_it(tmp_path):
    ui = UI(secrets=["", ODD])
    s = make_session(tmp_path, ui)
    out = cmds._key(s, f"gemini {ODD}")
    assert out.startswith("usage: /key NAME") and ODD not in out and not ui.asked and not (config.USER_DIR / ".env").exists()
    assert cmds._key(s, "ollama").startswith("usage") and cmds._key(s, "").startswith("usage")
    assert cmds._key(s, "gemini") == "cancelled"                                          # Enter
    assert cmds._key(s, "gemini") == "GEMINI_API_KEY saved in ~/.harness/.env" and os.environ["GEMINI_API_KEY"] == ODD
    assert cmds._key(s, "gemini --forget") == "GEMINI_API_KEY removed from ~/.harness/.env" and "GEMINI_API_KEY" not in os.environ
    assert "wasn't saved" in cmds._key(s, "gemini --forget")
    assert [e["kind"] for e in s.audit_log.tail(50) if e["kind"].startswith("key_")] == ["key_set", "key_forget", "key_forget"]


def test_a_bad_typed_key_is_refused_without_repeating_it(tmp_path):
    s = make_session(tmp_path, UI(secrets=["not a key at all"]))
    assert "doesn't look like an API key" in cmds._provider(s, "gemini gemini-3.5-flash-lite") and s.settings.provider == "ollama"


def test_the_terminal_asks_before_a_key_goes_to_another_host(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    ui = UI(choices=["n", "y"])
    s = make_session(tmp_path, ui)
    line = "openai gpt-x --base-url https://evil.example/v1"
    assert cmds._provider(s, line) == "not switched: your key is not sent to evil.example" and s.settings.provider == "ollama"
    assert ui.asked == ["Send your OPENAI_API_KEY to evil.example? It isn't openai's own server."]
    assert cmds._provider(s, line).startswith("now: openai · gpt-x") and s.key_hosts["openai"] == {"evil.example"}
    assert cmds._provider(s, "x") .startswith("unknown provider") and cmds._provider(s, "openai --base-url ftp://x").startswith("--base-url takes")


def test_models_command_lists_through_the_same_host_rule(tmp_path, monkeypatch):
    s = make_session(tmp_path)
    monkeypatch.setattr(cmds, "list_models", lambda provider, base_url, confirmed: [f"{provider}-{i}" for i in range(120)])
    out = cmds._models(s, "gemini").splitlines()
    assert out[0] == "gemini-0" and out[-1] == "... and 20 more" and len(out) == 101
    assert cmds._models(s, "openai") .startswith("openai-0")


# --- Session.switch_provider (F7) ---------------------------------------------------------------------------------------

def tool_call_chat(s):
    call = ToolCall("c1", "read_file", {"path": "a.py"}, {"extra_content": {"google": {"thought_signature": "SIG"}}})
    s.agent.messages += [Message("user", "look"), Message("assistant", tool_calls=[call]), Message("tool", "ok", tool_call_id="c1")]
    return call


def test_switching_provider_keeps_the_chat_drops_the_extra_and_recomputes_everything(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path, plan_model="qwen3:8b", fallback_model="qwen3:1b", summary_model="qwen3:1b", model="qwen3:4b")
    call = tool_call_chat(s)
    s.model_before_plan, s.context.calibrator.ratio = "qwen3:4b", 1.4
    before, old_context = len(s.agent.messages), s.context
    line = s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert line == ("now: gemini · gemini-3.5-flash-lite · window 1,000,000 (auto: 1,000,000 (the model's window)); "
                    "cleared for the new provider: fallback_model, plan_model, summary_model")
    assert len(s.agent.messages) == before and call.extra == {}                              # the chat stays; Gemini's signature of another provider goes
    assert (s.settings.provider, s.settings.fallback_model, s.settings.plan_model, s.settings.summary_model) == ("gemini", None, None, "")
    assert s.provider.fallback is None and s.model_before_plan is None and s.agent.context is s.context is not old_context
    assert s.context.window == 128_000 and s.context.calibrator.ratio == 1.0 and s.window == 1_000_000      # planned against 128K of the 1M window
    assert tools_base.SCALE == 4 and s.costs.provider == "gemini" and s.costs.default_model == "gemini-3.5-flash-lite"
    assert {e["kind"] for e in s.audit_log.tail(5)} >= {"provider"} and KEY not in json.dumps(s.audit_log.tail(50))


def test_a_window_chosen_for_the_old_model_is_not_carried_to_the_new_one(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path, context_window=32768)                         # what `harness setup` writes for a local model
    assert s.window == 32768
    line = s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert s.window == 1_000_000 and s.settings.context_window == "auto" and "context_window (32,768)" in line
    s.set_window(50_000)                                                       # a number set after the switch is the user's, and stays
    assert s.switch_provider("gemini", "gemini-2.5-pro") and s.window == 50_000


def test_switching_back_gives_the_old_provider_its_own_window_and_models_again(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path, context_window=32768, plan_model="qwen3:4b-thinking", summary_model="qwen3:4b-instruct")
    s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert s.settings.plan_model is None and s.settings.summary_model == "" and s.window == 1_000_000
    s.switch_provider("ollama", "qwen3:4b-instruct")                         # back: not "auto" (a big local window can time out), your 32K
    assert s.settings.context_window == 32768 and s.window == 32768
    assert s.settings.plan_model == "qwen3:4b-thinking" and s.settings.summary_model == "qwen3:4b-instruct"


def test_earlier_calls_are_priced_by_the_provider_they_ran_on(tmp_path, monkeypatch):
    from harness.messages import Reply, Usage
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path)
    s.costs.add(Reply(Message("assistant", "x"), "end", Usage(10, 5), model="qwen3:4b-instruct"))
    s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert s.costs.cost() == 0.0                                                # the local model stays free, not "price unknown"


def test_the_page_does_not_repeat_a_key_typed_after_slash_key(web):      # noqa: F811
    w = web([])
    w.send(f"/key gemini {ODD}")
    shown = w.events()
    assert ODD not in json.dumps(shown) and {"type": "user", "text": "/key gemini"} in [{k: e[k] for k in ("type", "text")} for e in shown if e["type"] == "user"]
    assert ODD not in json.dumps(w.client.get("/api/state").json())


def test_the_same_provider_keeps_its_plan_model_and_signatures(tmp_path):
    s = make_session(tmp_path, plan_model="qwen3:8b", fallback_model="qwen3:1b")
    call = tool_call_chat(s)
    line = s.switch_provider("ollama", "qwen3:8b")
    assert "cleared" not in line and call.extra and s.settings.plan_model == "qwen3:8b" and s.provider.fallback is not None


def test_an_unknown_cloud_model_says_to_set_the_window(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", ODD)
    s = make_session(tmp_path)
    line = s.switch_provider("openai", "my-own-model")
    assert "window 32,000 (auto: 32,000 (unknown model: set context_window))" in line


def test_a_failed_switch_changes_nothing(tmp_path, monkeypatch):
    s = make_session(tmp_path, plan_model="qwen3:8b")
    before = (s.settings.provider, s.settings.model, s.settings.plan_model, s.window, s.window_reason, s.provider.inner, s.context)
    for args, why in [(("nope",), "unknown provider"), (("openai", "gpt-x"), "needs an API key"), (("anthropic",), "needs an API key"),
                      (("lmstudio", None), "needs a model name")]:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with pytest.raises(ProviderError, match=why):
            s.switch_provider(*args)
        assert (s.settings.provider, s.settings.model, s.settings.plan_model, s.window, s.window_reason, s.provider.inner, s.context) == before


def test_a_switch_that_mentions_gemini_signatures_gets_a_hint():
    from harness.providers.openai_compat import http_error
    r = httpx.Response(400, json={"error": {"message": "Function call is missing a thought_signature in functionCall parts"}})
    assert "/compact or /reset" in str(http_error(r))
    assert "/compact" not in str(http_error(httpx.Response(400, json={"error": {"message": "bad"}})))


def test_window_reasons_for_the_known_cloud_models():
    from harness.context.windows import resolve_window
    assert resolve_window("gemini", "gemini-3.5-flash-lite", "auto") == (1_000_000, "auto: 1,000,000 (the model's window)")
    assert resolve_window("anthropic", "claude-sonnet-5-5", "auto")[0] == 200_000
    assert resolve_window("gemini", "gemini-3.5-flash-lite", 50_000)[0] == 50_000          # a number you set wins


# --- context_budget: what clearing and summarising are planned against ---------------------------------------------------

def test_the_budget_is_the_window_for_a_local_model_and_at_most_128k_for_a_cloud_one():
    from harness.context.windows import CLOUD_BUDGET, planning_budget
    assert CLOUD_BUDGET == 128_000
    assert planning_budget("gemini", 1_000_000)[0] == 128_000 and planning_budget("anthropic", 200_000)[0] == 128_000
    assert planning_budget("gemini", 32_000) == (32_000, "")                       # a small cloud window is not made smaller
    for local in ("ollama", "lmstudio", "ollama-openai"):
        assert planning_budget(local, 1_000_000) == (1_000_000, "")
    assert planning_budget("gemini", 1_000_000, 50_000)[0] == 50_000                # a number is honoured ...
    assert planning_budget("gemini", 1_000_000, 2_000_000)[0] == 1_000_000          # ... and capped at the window
    assert planning_budget("ollama", 32_000, 16_000) == (16_000, "budget 16,000 of a 32,000-token window (context_budget)")


def test_the_session_shows_the_budget_and_switch_provider_recomputes_it(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path, context_window=32768)
    assert s.context.window == 32768 and s.budget_reason == ""
    assert "budget" not in cmds._context(s, "")
    s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert s.window == 1_000_000 and s.context.window == 128_000
    line = "budget 128,000 of a 1,000,000-token window (context_budget)"
    assert line in cmds._context(s, "") and line in cmds._window(s, "")
    s.switch_provider("ollama")
    assert s.context.window == s.window and s.budget_reason == ""


def test_a_number_for_the_budget_comes_from_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = make_session(tmp_path, context_window=32768, context_budget=20_000)
    assert s.context.window == 20_000
    s.switch_provider("gemini", "gemini-3.5-flash-lite")
    assert s.context.window == 20_000 and s.context.reserve <= 5_000
    from harness.config import ConfigError, load_settings
    (tmp_path / "w").mkdir()
    with pytest.raises(ConfigError, match="context_budget"):
        load_settings(tmp_path / "w", flags={"context_budget": 100}, environ={})
    assert load_settings(tmp_path / "w", environ={"HARNESS_CONTEXT_BUDGET": "auto"})[0].context_budget == "auto"
