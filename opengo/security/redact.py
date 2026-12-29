"""Lesson 34: finding secrets in text and replacing them.

Used before text leaves the machine or is kept: tool results on their way to the model (a `.env` file
read by `read_file`), the audit log, exported chats. It looks for the *shapes* secrets have, so it can
miss a secret with no recognisable shape and it can hide something that only looks like one; both are
trade-offs we state in the lesson. It never needs to know the secret in advance.

Every replacement keeps enough to see what was there and why it went: `[REDACTED: api key]`.

`NAME=value` needs care: in a `.env` file the value is the password, in a program it is a variable (`pass_count = pass_count + 1`). Hiding
the second kind leaves the model a line it can't read and can't edit. So a caller that knows the text is code says so (`is_code`), and other
text shows only a value that repeats the name's own words the way code does. When in doubt, it is hidden.
"""
import re
from dataclasses import dataclass
from pathlib import PurePath

from opengo.security.secrets import secret_name, words

PLACEHOLDER = "[REDACTED: {}]"

# (kind, pattern). The whole match is replaced, except where a pattern has a group named `secret`:
# then only that part is (so `Authorization: Bearer <token>` keeps its label).
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL)),
    ("api key", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{30,}|nvapi-[A-Za-z0-9_-]{16,})")),
    ("github token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("aws access key", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("stripe key", re.compile(r"\b[rsp]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("jwt", re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),   # not from inside a run: see ASSIGNMENT
    ("bearer token", re.compile(r"(?i)\b(?:authorization:\s*)?bearer\s+(?P<secret>[A-Za-z0-9._~+/=-]{20,})")),
    ("url password", re.compile(r"(?i)\b[a-z][a-z0-9+.-]{0,30}://[^\s/:@]+:(?P<secret>[^\s/@]+)@")),     # a scheme is short: see ASSIGNMENT
]
# NAME=value or NAME: value, where NAME says it is secret (ANTHROPIC_API_KEY=..., "db_password": "...").
# A name starts where a word starts and is at most 100 characters: unbounded, a long word with no "=" after it was tried
# from every letter, to its end and back (200 KB of base64 took minutes; found by the web UI's file viewer, Lesson 54).
ASSIGNMENT = re.compile(r"""(?<![A-Za-z0-9_])(?P<name>["']?[A-Za-z_][A-Za-z0-9_.-]{0,100}["']?)(?P<sep>\s*[=:]\s*)(?P<quote>["']?)(?P<secret>[^\s"',;#]{6,})(?P=quote)""")
# A value that points at a secret instead of being one: `$KEY`, `os.environ[...]`, `getenv(...)`, `<your key>`, `xxxxxxxx`.
REFERENCE = re.compile(r"^[$<{%]|^(?:os|process|env|self|config|settings)\.|getenv|environ|[(\[]|^your|^[x*.-]+$", re.IGNORECASE)
CODE_FILES = frozenset(""".py .pyi .js .jsx .mjs .cjs .ts .tsx .vue .svelte .c .h .cc .cpp .cxx .hpp .cs .java .kt .go .rs .swift .rb .php .scala .dart .lua .r .sql .zig
.v .vh .sv .svh .vhd .vhdl""".split())      # an unquoted value in these is a variable. Not .sh or .ps1: `TOKEN=abc` in a shell script is the token itself
VARIABLE = re.compile(r"[=~!&*(]*[A-Za-z_$][\w$]*(?:(?:\??\.|->|::)[A-Za-z_$][\w$]*)*(?![\w$]|\.\w|-[A-Za-z]|-\d{4})")      # name, a.b.c, p->x; not blue-horse-battery
RANDOM = re.compile(r"\d[A-Za-z]")            # hunter2hunter2, 9f8e7d: a name rarely goes on in letters after a digit
COMMENT = re.compile(r"(?:^|\s)(?:#|//|/\*|\*|--)\s")
KEYWORDS = {"continue", "function", "undefined"}                 # `if key == wanted:` and `continue` on the next line reads like `wanted: continue`
LINE = 300                 # characters of the line looked at on each side of a value (a minified file is one long line)
MIN_SECRET_LENGTH = 8      # shorter values after a secret-looking name (`TOKEN=1`) are settings, not secrets
KNOWN: set[str] = set()    # API keys this process holds (the environment's, ~/.harness/.env's, one just typed): hidden wherever they appear, whatever their shape


def register_secret(value: str | None) -> None:
    if value and len(value) >= MIN_SECRET_LENGTH:
        KNOWN.add(value)


@dataclass
class Redaction:
    text: str
    found: list[str]          # the kinds that were replaced, in order, with repeats

    @property
    def count(self) -> int:
        return len(self.found)


def is_code(path) -> bool:
    """Whether a file's name says it holds a program, where a secret has to be a quoted string."""
    return PurePath(str(path or "")).suffix.lower() in CODE_FILES


def is_variable(match: re.Match, code: bool) -> bool:
    """Whether the unquoted value of `NAME = value` is a variable of a program and not the secret itself. `code`: the text is a program."""
    value, sep, text = match["secret"], match["sep"], match.string
    if value.rstrip("):") in KEYWORDS and "\n" in sep:
        return True
    found = VARIABLE.match(value)
    if not found or RANDOM.search(found[0]):
        return False
    before = text[max(0, match.start() - LINE):match.start()].rsplit("\n", 1)[-1]
    if COMMENT.search(before):
        return False
    after = value[found.end():] + text[match.end():match.end() + LINE].split("\n", 1)[0]
    name, spaced = match["name"].strip("\"'"), sep != sep.strip()
    own = name.rsplit(".", 1)[-1]
    if found[0] == own and re.match(r"\s*(?:$|[;,)\]}]|\s[-+*/%&|^<>=?]|[-+*/]\s*\d{1,3}\s*;)", after):
        return True                            # x = x + 1, self.x = x, x=x: the value only repeats the name
    if "=" in sep and spaced and len(words(own)) > 1 and set(words(own)) <= set(words(found[0])) and re.match(r"\s*;\s*(?:$|//|/\*)", after):
        return True                            # auth_state = auth_state_next; has the whole name in it. `secret = secret_river;` may be a password: one word is too little
    return code and (spaced or not name.isupper())       # DB_PASSWORD=abc in a program's text is an example of a .env line


def redact(text: str, code: bool = False) -> Redaction:
    """`text` with secrets replaced, and what was replaced. `code`: it is a program (see `is_code`), so unquoted values are variables."""
    found: list[str] = []
    for secret in sorted(KNOWN, key=len, reverse=True):          # longest first: a key that contains another is hidden whole
        if secret in text:
            found += ["api key"] * text.count(secret)
            text = text.replace(secret, PLACEHOLDER.format("api key"))

    def replace(kind: str, match: re.Match) -> str:
        found.append(kind)
        if "secret" in match.re.groupindex and match.group("secret") is not None:
            whole, start = match.group(0), match.start()
            a, b = match.start("secret") - start, match.end("secret") - start
            return whole[:a] + PLACEHOLDER.format(kind) + whole[b:]
        return PLACEHOLDER.format(kind)

    for kind, pattern in PATTERNS:
        text = pattern.sub(lambda m, k=kind: replace(k, m), text)

    def assignment(match: re.Match) -> str:
        name = match.group("name").strip("\"'")
        value = match.group("secret")
        if value.startswith("[REDACTED") or len(value) < MIN_SECRET_LENGTH or not secret_name(name) or REFERENCE.search(value):
            return match.group(0)
        if not match.group("quote") and is_variable(match, code):
            return match.group(0)
        found.append("secret value")
        return f'{match.group("name")}{match.group("sep")}{match.group("quote")}{PLACEHOLDER.format("secret value")}{match.group("quote")}'

    text = ASSIGNMENT.sub(assignment, text)
    return Redaction(text, found)


def redacted(text: str, code: bool = False) -> str:
    return redact(text, code).text
