"""Scale S3: symbols and imports for languages we don't parse, found with regular expressions.

A regex isn't a parser: it misses a declaration split over lines and sees one inside a string. For a *map* that is enough:
a wrong or missing line costs one extra `read_file`, and it needs no grammar for each language. Python has its own
module (`py.py`, which uses `ast`) and falls back to `scan` here when a file doesn't parse.
"""
import re

IDENT = re.compile(r"[A-Za-z_]\w{2,}")      # ponytail: names under 3 letters aren't kept as references (i, x, db)

N = r"([A-Za-z_$][\w$]*)"
# language -> (import regex, [(declaration regex, kind)]). Group 1 of a declaration is its name; an import's module is its first group that matched.
LANGS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "js": (r"""^\s*(?:import\b[^'"\n]*?['"]([^'"]+)['"]|(?:const|let|var)\b[^\n]*require\(\s*['"]([^'"]+)['"])""", [
        (rf"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*{N}", "function"),
        (rf"^(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+{N}", "class"),
        (rf"^(?:export\s+)?(?:interface|type|enum)\s+{N}", "type"),
        (rf"^(?:export\s+)?const\s+{N}\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>", "function")]),
    "go": (r"""^\s*(?:import\s+)?(?:\w+\s+)?"([\w./-]+)"\s*$""", [
        (rf"^func\s+(?:\([^)]*\)\s*)?{N}", "function"), (rf"^type\s+{N}", "type")]),
    "rust": (r"^\s*(?:pub\s+)?(?:use|mod)\s+([\w:]+)", [
        (rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+{N}", "function"),
        (rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+{N}", "type")]),
    "c": (r'^\s*#\s*include\s*["<]([^">]+)[">]', [
        (rf"^(?:[A-Za-z_][\w:<>,\s\*&]*?[\s\*&]){N}\s*\([^;]*$", "function"),
        (rf"^\s*(?:class|struct|enum)\s+{N}", "type")]),
    "java": (r"^\s*import\s+(?:static\s+)?([\w.]+)", [
        (rf"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*(?:class|interface|enum|record)\s+{N}", "class"),
        (rf"^\s*(?:(?:public|private|protected|static|final|abstract|synchronized)\s+)+[\w<>\[\],\s]+?\s{N}\s*\([^;]*$", "function")]),
}
EXT = {".js": "js", ".jsx": "js", ".mjs": "js", ".ts": "js", ".tsx": "js", ".go": "go", ".rs": "rust",
       ".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".hpp": "c", ".java": "java"}
KEYWORDS = {"if", "for", "while", "switch", "return", "else", "catch", "sizeof", "new"}   # `else if (x) {` looks like a C function


def close_ranges(symbols: list[list], lines: list[str]) -> list[tuple]:
    """Each symbol runs to the line before the next one starts (blank lines trimmed); a regex can't find a closing brace."""
    for i, s in enumerate(symbols):
        end = symbols[i + 1][2] - 1 if i + 1 < len(symbols) else len(lines)
        while end > s[2] and not lines[end - 1].strip():
            end -= 1
        s[3] = end
    return [tuple(s) for s in symbols]


def scan(text: str, lang: str) -> tuple[list[tuple], list[str]]:
    """(symbols, imports). A symbol is (qualname, kind, line, end_line, signature, doc)."""
    imports_re, decls = LANGS[lang]
    symbols, imports = [], []
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        m = re.match(imports_re, line)
        if m:
            imports.append(next(g for g in m.groups() if g))
            continue
        for pattern, kind in decls:
            m = re.match(pattern, line)
            if m and m.group(1) not in KEYWORDS:
                symbols.append([m.group(1), kind, n, n, line.strip()[:120], ""])
                break
    return close_ranges(symbols, lines), imports


def parse(text: str, lang: str) -> tuple[list[tuple], list[str], dict[str, int]]:
    symbols, imports = scan(text, lang)
    refs: dict[str, int] = {}
    for name in IDENT.findall(text):
        refs[name] = refs.get(name, 0) + 1
    return symbols, imports, refs


def tails(files: set[str]) -> dict[str, str]:
    """Every end of every path ("a/b/c.h" -> "a/b/c.h", "b/c.h", "c.h", and without the extension) -> the file; the first in sorted order wins."""
    out = {}
    for f in sorted(files, reverse=True):
        parts = f.split("/")
        for i in range(len(parts)):
            out["/".join(parts[i:])] = out["/".join(parts[i:]).rsplit(".", 1)[0]] = f
    return out


def resolve(path: str, module: str, files: set[str], ends: dict[str, str]) -> str | None:
    """The workspace file a module string names, when we can tell: "./x" and "../x" from the importer's folder; anything
    else (an #include "a/b.h", a Java import a.b.C) by the end of a path, looked up in `ends` (from `tails`)."""
    if module.startswith("."):
        parts = []
        for p in (path.rsplit("/", 1)[0] + "/" + module if "/" in path else module).split("/"):
            if p == "..":
                if parts:
                    parts.pop()
            elif p not in ("", "."):
                parts.append(p)
        base = "/".join(parts)
        return next((s for s in [base, *(base + e for e in EXT), *(base + "/index" + e for e in EXT)] if s in files), None)
    tail = module if "/" in module or module.endswith((".h", ".hpp")) else module.replace(".", "/")
    return ends.get(tail)
