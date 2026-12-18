"""Stage D: the harness runs the proof of each step itself, instead of taking the model's word that it worked.

Attempt 6 accepted two false proofs: `hash-object` printed "File file.txt not found" and exited 0, and the step "add" was proved with `ls file.txt`.
A step now says what to run and what to expect (`file | what to add | command | expected`, plan.py), and the harness runs that command in a fresh temporary
folder holding the plan's .py files, and judges the result itself.

A command is only run when it is one of a few plain forms, so the harness can read all of it (no shell is started: `python FILE.py ARG...` is run
directly):  `python FILE.py ARG...`, several of them chained with `&&`, where FILE.py is a file of the plan and the arguments are plain words or quoted text.
Anything else has no harness proof, and the step keeps today's way: the model's own check.

Expected: `prints TEXT`, `prints an id` (40 hex digits), `creates PATH`, `page shows TEXT` (the harness picks a free port, puts it in the command,
GETs / and stops the server). Anything else is "not checkable". Whatever is expected, a step fails on a non-zero exit, a timeout, a Traceback, or a
word that says the program refused (not found, usage:, unknown command, invalid, error) unless the expected text itself has it.

This is tidy, not a sandbox: HOME and the temp folders point into the fresh folder, and a program that wants to can still reach the rest of the disk.
"""
import ast
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from harness.security.permissions import protected_reason
from harness.security.shell import ShellSyntaxError, Word, analyze, lex
from harness.tools.shell import child_env, kill_tree, read_ends

TIMEOUT = 15                                         # seconds for one command, and for a page to answer
MAX_FILE = 2_000_000                                 # a plan file bigger than this isn't copied
FIXTURES = {"a.txt": "one\n", "b.txt": "two\n", "file.txt": "hello\n"}      # what the commands of a version-control or file tool may name
FAILED_WORDS = ("not found", "usage:", "unknown command", "invalid", "error")
HOME_VARIABLES = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR")


class Declined(Exception):
    """The user, a rule or a hook said no to a proof command."""


@dataclass(frozen=True)
class Proof:
    file: str                         # the step's file
    command: str                      # as the model wrote it: this is what one yes covers
    expected: str                     # as the model wrote it
    cmds: tuple                       # one tuple of words per && part: (FILE.py, ARG, ...)
    kind: str                         # "prints", "id", "creates", "page", or "" (not checkable)
    text: str = ""                    # the TEXT or the PATH
    port: str = ""                    # a page proof: the word the harness replaces with a free port ("{port}" or the model's number)


@dataclass
class Result:
    verdict: str                      # "proved", "failed", "unchecked" (not checkable, or something not the program's fault)
    code: int | None = None           # the exit code of the last command (None: it timed out or didn't run)
    output: str = ""
    why: str = ""


@dataclass
class Proving:
    """What the session knows about the approved plan's proofs. Gone when the plan ends."""
    approved: set = field(default_factory=set)          # the commands of the plan, as written: what one yes covers (D2)
    reads: int = 0                                      # the web and external reads at the yes: more than that asks again
    files: list = field(default_factory=list)           # the plan's .py files
    existing: set = field(default_factory=set)          # of them, the ones that were there when the plan was approved: shown to a specialist, they count as a read (T31)
    proofs: list = field(default_factory=list)          # the proofs of the steps still to come, one per step (None: no harness proof)
    lines: list = field(default_factory=list)           # the steps' one-line names, for the table
    earlier: list = field(default_factory=list)         # steps that ran their proof and exited 0: (number, proof, was proved)
    table: list = field(default_factory=list)           # (number, name, what became of it)
    backup: dict = field(default_factory=dict)          # the plan's .py files as they were before the step
    now: Proof | None = None                            # the proof of the step in hand
    final: bool = False                                 # the last check was sent: the table comes after it
    failed: dict = field(default_factory=dict)          # this step's failed proofs: command -> what failed, without line numbers (stuck.py); emptied when the step ends
    start: str | None = None                            # checkpoint of the step's first request: a fresh retry cuts the chat from there
    stuck: bool = False                                 # the last check failed with the same failure as the step's try before: the model's approach isn't working


@dataclass
class Check:
    """What running the proofs after a step found."""
    verdict: str | None               # "proved", "failed", "unchecked", "broke" (an earlier proved step fails now), or None (this step has no harness proof)
    result: Result | None = None      # of the proof that failed or was judged
    proof: Proof | None = None        # that proof
    broke: int = 0                    # the number of the step it broke
    hurt: str = ""                    # why the step is to be undone after its last try ("" if not)
    exited: bool = False              # this step's own proof exited 0: later proofs run it first

    @property
    def fix(self) -> bool:
        return self.verdict in ("failed", "broke")


# --- reading a command ---------------------------------------------------------------------------------------------------------

def plain(word: str) -> bool:
    """A word a proof may pass on: not an absolute path, not .., ~, $, a drive or stream (:), a pipe or a redirection, no command inside."""
    return bool(word) and not re.match(r"(-+[\w-]*=?)?[/\\]", word) and not re.search(r"\.\.|[~$:|<>`]", word)      # nor behind an option: -o/x, --out=/x


def split_command(command: str, files: list[str]) -> tuple | None:
    """The words of each `python FILE.py ARG...` in `command`, or None when it isn't only that, chained with &&. The shell reader (security/shell.py)
    does the reading; it keeps the operators between the words, which is how `;`, `|`, `||`, `&` and redirections are found."""
    analysis = analyze(command)
    inner: list[str] = []
    try:
        tokens = lex(command, inner)
    except ShellSyntaxError:
        return None
    if not analysis.understood or analysis.nested or inner:
        return None
    if re.search(r"(^|\s)#", command):
        return None                            # a comment, or what could be one: the question would show words that never run
    parts: list[list[str]] = [[]]
    for token in tokens:
        if isinstance(token, Word):
            if token.dynamic:
                return None
            parts[-1].append(token.text)
        elif token == "&&":
            parts.append([])
        else:
            return None
    names = {f.replace("\\", "/") for f in files}
    for words in parts:
        if len(words) < 2 or words[0] not in ("python", "python3") or words[1].startswith("-") or words[1].replace("\\", "/") not in names or not all(plain(w) for w in words[1:]):
            return None
    return tuple(tuple(words[1:]) for words in parts)


def expectation(expected: str) -> tuple[str, str]:
    """(kind, text) of what a step expects, or ("", "") when we can't check it."""
    e = expected.strip()
    if re.fullmatch(r"prints an id", e, re.I):
        return "id", ""
    m = re.fullmatch(r"(prints|creates|page shows)\s+(.+)", e, re.I | re.S)
    if not m:
        return "", ""
    kind, text = m[1].lower().split()[0], m[2].strip().strip("`'\"").strip()
    return ("", "") if not text or (kind == "creates" and not plain(text)) else (kind, text)


def parse_proof(file: str, command: str, expected: str, files: list[str]) -> Proof | None:
    """The proof of a step, or None when its command is not one the harness runs (the step then keeps the model's own check)."""
    cmds = split_command(command, files)
    if cmds is None:
        return None
    kind, text = expectation(expected)
    if kind in ("prints", "page") and text.lower() in command.lower():
        kind, text = "", ""                    # a program that only repeats what it was given would pass
    port = ""
    if re.match(r"\s*page shows\b", expected, re.I):
        # the page needs exactly one word to put the port in; a server run as a plain command would only hang until the timeout
        slots = [w for w in cmds[-1][1:] if w == "{port}"] or [w for w in cmds[-1][1:] if re.fullmatch(r"\d{4,5}", w)]
        if kind != "page" or len(slots) != 1:
            return None
        port = slots[0]
    elif any(w == "{port}" for c in cmds for w in c):
        return None
    return Proof(file, command, expected, cmds, kind, text, port)


FIELD = re.compile(r"^(File|Prove it with|Expect): (.*)$", re.M)


def read_step(text: str, files: list[str]) -> Proof | None:
    """The proof in a step's text (plan.proof_text), or None."""
    got = dict(FIELD.findall(text))
    return parse_proof(got.get("File", ""), got["Prove it with"], got.get("Expect", ""), files) if "Prove it with" in got else None


def plan_files(found: list[tuple[str, str]]) -> list[str]:
    """The .py files the steps name, once each."""
    names = (dict(FIELD.findall(text)).get("File", "").replace("\\", "/") for _, text in found)
    return list(dict.fromkeys(n for n in names if n.endswith(".py")))


def steps_text(found: list[tuple[str, str]], absent: list[str] = ()) -> str:
    """The steps and what the harness will run for each, shown with the plan: one yes approves both. `absent`: what the request names and no step carries."""
    if not found:
        return ""
    files = plan_files(found)
    rows = ["", "", "The harness builds these steps one at a time and runs each step's command itself, in a temporary folder. One yes approves them all:"]
    for i, (line, text) in enumerate(found, 1):
        proof = read_step(text, files)
        rows.append(f"{i}. {line}")
        rows.append(f"     run: {proof.command}\n     expect: {proof.expected if proof.kind else 'not checkable'}" if proof else "     no harness proof: the model's own check")
    if absent:
        rows.append("From your request, in no step: " + "; ".join(absent))
    return "\n".join(rows)


def fill(proof: Proof, port: int) -> str:
    """The command with the port the harness picked (the last place the model's word stands)."""
    found = list(re.finditer(re.escape(proof.port) if proof.port == "{port}" else rf"(?<![\w.]){proof.port}(?![\w.])", proof.command))
    m = found[-1]
    return proof.command[:m.start()] + str(port) + proof.command[m.end():]


# --- judging what happened -----------------------------------------------------------------------------------------------------

def shown(out: str, err: str) -> str:
    return out.strip() + ("\n--- stderr ---\n" + err.strip() if err.strip() else "")


def basics(code: int | None, out: str, err: str, text: str = "") -> str:
    """Why this run failed whatever was expected, or ""."""
    if code is None:
        return f"timed out after {TIMEOUT} s"
    if code:
        return f"exit code {code}"
    if "Traceback (most recent call last)" in err:
        return "a Traceback in stderr"
    low = (out + "\n" + err).lower()
    word = next((w for w in FAILED_WORDS if w in low and w not in text.lower()), None)
    return f"the output says '{word}'" if word else ""


def judge(proof: Proof, code: int | None, out: str, err: str, root: Path) -> Result:
    why = basics(code, out, err, proof.text if proof.kind in ("prints", "page") else "")
    if why:
        return Result("failed", code, shown(out, err), why)
    if proof.kind == "id":
        ok, why = re.search(r"\b[0-9a-f]{40}\b", out) is not None, "no 40-character id was printed"
    elif proof.kind == "prints":
        ok, why = proof.text.lower() in out.lower(), f"it didn't print '{proof.text}'"
    elif proof.kind == "creates":
        if (root / proof.text).is_dir():                  # a folder may be there from an earlier command: nothing says this one made it
            return Result("unchecked", code, shown(out, err), f"'{proof.text}' is a folder; name a file it makes")
        ok, why = (root / proof.text).is_file(), f"it didn't create '{proof.text}'"
    else:
        return Result("unchecked", code, shown(out, err))
    return Result("proved" if ok else "failed", code, shown(out, err), "" if ok else why)


# --- running ---------------------------------------------------------------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def fetch(port: int) -> str:
    # no proxy: the page is on this computer
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/", timeout=2).read().decode("utf-8", errors="replace")


def start(argv: list[str], cwd: Path, env: dict, out_file, err_file) -> subprocess.Popen:
    kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out_file, stderr=err_file, **kwargs)


def stop(proc: subprocess.Popen) -> None:
    """The command and everything it started, even when this is Esc or Ctrl+C on the way out."""
    if proc.poll() is None:
        kill_tree(proc)
    proc.wait()


def usable(ws, rel: str) -> Path | None:
    """A plan file a proof may copy or put back: inside the project, a regular file under 2 MB, never a protected one such as .env."""
    try:
        p = ws.path(rel)
    except (OSError, ValueError):
        return None
    return p if p.is_file() and not protected_reason(rel) and p.stat().st_size <= MAX_FILE else None


def snapshot(ws, files: list[str]) -> dict[str, bytes | None]:
    """The plan's files as they are now (None: not there, or not one a proof may use)."""
    out = {}
    for rel in files:
        p = usable(ws, rel)
        out[rel] = p.read_bytes() if p else None
    return out


def parses(data: bytes | None) -> bool:
    try:
        ast.parse(data or b"")
    except (SyntaxError, ValueError):
        return False
    return data is not None


class Bench:
    """A fresh folder with the plan's files and a few fixtures, to run proofs in. `with Bench(...) as bench:`; it is gone afterwards.
    ponytail: only the .py files the steps name are copied, so a helper module the model adds on its own is an ImportError here (a false failure);
    and Esc, Ctrl+C or the page's Stop is only seen when the running command ends (up to 15 s): Popen.wait can't be interrupted on Windows."""

    def __init__(self, ws, files: list[str], pick_port: Callable[[], int] = free_port):
        self.dir = Path(tempfile.mkdtemp(prefix="harness-proof-"))
        self.root, self.pick_port = self.dir / "work", pick_port
        home = self.dir / "home"
        self.root.mkdir()
        home.mkdir()
        self.env = child_env() | {name: str(home) for name in HOME_VARIABLES}
        for name, body in FIXTURES.items():
            (self.root / name).write_text(body, encoding="utf-8")
        (self.root / "remote").mkdir()
        for rel in files:
            source, dest = usable(ws, rel), (self.root / rel).resolve()
            if source and dest.is_relative_to(self.root.resolve()):
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run(self, args, timeout: int | None = None) -> tuple[int | None, str, str]:
        """One command, `python ARGS`: (exit code or None on a timeout, stdout, stderr)."""
        with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
            proc = start([sys.executable, *args], self.root, self.env, out_file, err_file)
            try:
                proc.wait(timeout=timeout or TIMEOUT)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                code = None
            finally:
                stop(proc)
            return code, read_ends(out_file), read_ends(err_file)

    def check(self, proof: Proof, allow: Callable[[Proof, str], bool] | None = None) -> Result:
        """Run the proof and judge it. `allow(proof, the command as it will run)` is asked first; False raises Declined."""
        port = self.pick_port() if proof.kind == "page" else 0
        if port and answers(port):
            return Result("unchecked", why=f"something already answers on port {port}, so the page can't be proved")
        command = fill(proof, port) if port else proof.command
        if allow is not None and not allow(proof, command):
            raise Declined(command)
        *setup, last = proof.cmds
        for args in setup:
            code, out, err = self.run(args)
            why = basics(code, out, err)
            if why:
                return Result("failed", code, shown(out, err), f"{' '.join(args)}: {why}")
        if proof.kind == "page":
            return self.page(proof, [port if w == proof.port else w for w in last], port)
        return judge(proof, *self.run(last), self.root)

    def page(self, proof: Proof, args: list, port: int) -> Result:
        with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
            proc = start([sys.executable, *map(str, args)], self.root, self.env, out_file, err_file)
            try:
                body, deadline = None, time.monotonic() + TIMEOUT
                while body is None and proc.poll() is None and time.monotonic() < deadline:
                    try:
                        body = fetch(port)
                    except urllib.error.HTTPError as e:           # it answered, with an error page: that is the program's answer, not a wait
                        return Result("failed", 0, e.read(500).decode("utf-8", errors="replace"), f"the page answered {e.code} {e.reason}")
                    except OSError:
                        time.sleep(0.2)
                if body is None:
                    died = proc.poll()
                    stop(proc)
                    return Result("failed", died, shown(read_ends(out_file), read_ends(err_file)),
                                  f"it exited with code {died} before the page answered" if died is not None else f"nothing answered on port {port} within {TIMEOUT} s")
            finally:
                stop(proc)
            ok = proof.text.lower() in body.lower()
            return Result("proved" if ok else "failed", 0, body[:500], "" if ok else f"the page doesn't show '{proof.text}'")
