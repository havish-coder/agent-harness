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


def normalise(sig: str, lines: bool = True) -> str:
    sig = sig.lower()
    for pattern, word in NOISE:
        sig = re.sub(pattern, word, sig)
    if not lines:
        sig = re.sub(r"\bline \d+", "line N", sig)
    return " ".join(sig.split())
