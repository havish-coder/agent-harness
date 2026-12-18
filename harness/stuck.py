"""Is the model stuck? A small model rewrites broken code again and again: the arguments differ every time, the error does not.
So "the same failure" is told by the error's kind and message, with what changes between attempts (paths, ids, big numbers) taken out."""
import re

from harness.security.taint import unfenced

SYNTAX = re.compile(r"SYNTAX ERROR in [^,\n]*, line (\d+): ([^\n]*)")      # appended by tools/edit.py valid(), even to an "Edited ..." result
SHELL = re.compile(r"exit code (-?\d+) \(failure\)|TIMED OUT")             # tools/shell.py: the first line of a failed command
NOISE = ((r"[a-z]:[\\/][^\s'\"]*", "<path>"),                              # C:\x\y.py
         (r"(?:/[\w.\-]+){2,}", "<path>"),                                 # /x/y.py
         (r"\btmp\w*", "<tmp>"),                                           # temp folder names
         (r"\b0x[0-9a-f]+\b|\b[0-9a-f]{8,}\b", "<id>"),                    # hex ids
         (r"\d+\.\d+|\d{3,}", "N"))                                        # timings, big numbers


def failure_signature(tool_name: str, text: str, lines: bool = True) -> str | None:
    """What kind of failure `text` (a tool's raw result) is, as a short stable string, or None if it isn't a failure.
    lines=False drops line numbers too: right inside one request they are stable, between a step's tries the code has moved."""
    text = unfenced(text).strip()
    if text.startswith("Error"):
        sig = text.split("\n")[0][:200]
    elif found := SYNTAX.search(text):
        sig = f"syntax error line {found[1]}: {found[2]}"
    elif tool_name == "run_shell" and (found := SHELL.match(text)):
        last = [x for x in text.splitlines() if x.strip()][-1]              # a traceback ends with its message
        sig = f"{'exit ' + found[1] if found[1] else 'timeout'}: {last[:200]}"
    else:
        return None
    return normalise(sig, lines)


ERROR_LINE = re.compile(r"^\s*(?:[\w.]+\.)?([A-Z]\w*(?:Error|Exception|Exit))\b:?\s*(.*)$")
LANGUAGE = {"py": "python", "js": "javascript", "ts": "typescript", "go": "go", "rs": "rust", "rb": "ruby", "java": "java"}
WORD = re.compile(r"[A-Za-z][A-Za-z\-]{1,24}")


def search_query(output: str, command: str = "", private: tuple = ()) -> str | None:
    """Words to look an error up with, or None when there is nothing worth looking up. Built from the error's class and the plain words of its message
    (an allow-list: letters and hyphens only, so a path, quoted value, number, id or address never gets in), minus `private` names (the project's, the user's)."""
    found = [m for line in output.splitlines() if (m := ERROR_LINE.match(line))]
    if not found or found[-1][1] == "SystemExit":          # no error, or the program's own exit code: not worth a search
        return None
    ban = [p.lower() for p in private if len(p) > 2]
    words = []
    for token in [found[-1][1], *found[-1][2].split()]:
        token = token.strip(",;:()[]{}!?")
        low = token.lower()
        if (WORD.fullmatch(token) and not re.fullmatch(r"[0-9a-f]{8,}", low) and not low.startswith("tmp")
                and not any(b == low or (len(b) > 3 and b in low) for b in ban) and low not in [w.lower() for w in words]):
            words.append(token)
    if len(words) < 2:
        return None
    ext = re.search(r"\.(py|js|ts|go|rs|rb|java)\b", command) or re.search(r"\.(py|js|ts|go|rs|rb|java)\b", output)
    return " ".join((([LANGUAGE[ext[1]]] if ext else []) + words)[:10])


def normalise(sig: str, lines: bool = True) -> str:
    sig = sig.lower()
    for pattern, word in NOISE:
        sig = re.sub(pattern, word, sig)
    if not lines:
        sig = re.sub(r"\bline \d+", "line N", sig)
    return " ".join(sig.split())
