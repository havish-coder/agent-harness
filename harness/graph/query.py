"""Scale S3: asking the index. Five questions, each answered in a few lines of text the model can act on.

    repo_map     the biggest picture, within a token budget: the files that matter most and what is in them
    find_symbol  where is `name` defined
    read_symbol  the lines of that one definition (numbered, like read_file)
    related      what a file imports, what imports it, who uses the names it defines
    context_for  the key one: given a task in words, the few files and line ranges to read first

`context_for` is a plain word match, not a model: the words of the task (stemmed, like tool search) against the words in each
symbol's name (x3), each path (x2) and each docstring (x1), plus one point for the files the best hits import. It is
fast, explains itself, and needs no embeddings; when it misses, the model falls back to `grep`.
"""
import math
import re
import sqlite3
from collections import defaultdict

from harness.context.tokens import estimate_tokens
from harness.tools.fs import read_lines
from harness.toolsearch import words
from harness.workspace import Workspace

# Words that say nothing about what is wanted (stemmed like the rest); rarer words are told apart by IDF weights, not by a longer list.
STOP = set(words("where is the a an of to in for how what which does do and or it this that with on be are i we find code file"))
MAX_FIND = 20          # definitions listed by find_symbol
PER_FILE = 12          # signatures shown for one file in the map
TOP_HITS = 3           # the best context_for hits whose imports get the one-hop boost
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)(test_|conftest\.)[^/]*$|[._]tests?\.[^/]*$|\.spec\.[^/]*$")
TEST_WEIGHT = 0.3      # a test file's score is multiplied by this (not dropped: asking about a behaviour may need its test)
RANGES = 3             # line ranges shown per file in context_for


def importance(con: sqlite3.Connection) -> dict[str, int]:
    """For each file: how many other files import it or use a function or class it defines."""
    users: dict[str, set] = defaultdict(set)
    for path, target in con.execute("SELECT path, resolved FROM imports WHERE resolved IS NOT NULL"):
        users[target].add(path)
    for owner, user in con.execute(
            "SELECT DISTINCT s.path, r.path FROM symbols s JOIN refs r ON r.name = s.qualname "
            "WHERE s.kind IN ('function', 'class', 'type') AND r.path != s.path"):    # top-level only: nested names contain a dot
        users[owner].add(user)
    return {p: len(u - {p}) for p, u in users.items()}


def repo_map(con: sqlite3.Connection, budget_tokens: int = 1500) -> str:
    """Files most used by others first, each with its top-level symbols, cut off at the token budget."""
    rank = importance(con)
    paths = sorted((r[0] for r in con.execute("SELECT path FROM files WHERE lang != 'binary'")), key=lambda p: (-rank.get(p, 0), p))
    tops = defaultdict(list)
    docs = {}
    for path, qual, kind, sig, doc in con.execute(
            "SELECT path, qualname, kind, signature, doc FROM symbols ORDER BY path, line"):
        if kind == "module":
            docs[path] = doc
        elif "." not in qual:
            tops[path].append(sig)
    out, used = [], 0
    for i, path in enumerate(paths):
        head = f"{path}" + (f"  (used by {rank[path]} files)" if rank.get(path) else "") + (f" - {docs[path][:100]}" if path in docs else "")
        full = "\n".join([head] + [f"  {s}" for s in tops[path][:PER_FILE]])
        for block in (full, head):                       # the whole entry if it fits, else just the file's name
            cost = estimate_tokens(block) + 1
            if used + cost <= budget_tokens:
                out.append(block)
                used += cost
                break
        else:
            out.append(f"... {len(paths) - i} more files (raise budget_tokens, or ask about a folder with find_symbol / context_for)")
            break
    return "\n".join(out) or "(nothing indexed yet)"


def matches(con: sqlite3.Connection, name: str) -> list[tuple]:
    """Definitions of `name` as (path, qualname, kind, line, end_line, signature): the exact qualname, then `.name` at the end
    (a method, a nested function), then any symbol containing it, ignoring case."""
    rows = con.execute("SELECT path, qualname, kind, line, end_line, signature FROM symbols WHERE kind != 'module' "
                       "AND instr(lower(qualname), ?) > 0 ORDER BY path, line", (name.lower(),)).fetchall()
    return sorted(rows, key=lambda r: 0 if r[1] == name else 1 if r[1].endswith("." + name) else 2)   # stable: path order inside a tier


def find_symbol(con: sqlite3.Connection, name: str) -> str:
    found = matches(con, name.strip())[:MAX_FIND]
    if not found:
        return f"no symbol matching '{name}' in the index. Try grep for the word, or context_for with a description."
    return "\n".join(f"{p}:{line}  {kind}  {sig}" for p, _, kind, line, _, sig in found)


def read_symbol(con: sqlite3.Connection, ws: Workspace, name: str) -> str:
    """The best match's own lines, numbered by read_file's reader (so the workspace boundary and the 'already read' tracking apply)."""
    found = matches(con, name.strip())
    if not found:
        return f"no symbol matching '{name}' in the index. find_symbol or context_for can search by word."
    path, qual, _, line, end, _ = found[0]
    body = read_lines(ws, path, line, end - line + 1)
    others = [f"{p}:{ln}" for p, q, _, ln, _, _ in found[1:6] if q == qual or q.endswith("." + name)]
    return body + (f"\n(also defined at: {', '.join(others)})" if others else "")


def clean(con: sqlite3.Connection, path: str) -> str | None:
    """The indexed path a user's spelling means: backslashes and a leading ./ forgiven."""
    path = path.strip().replace("\\", "/").removeprefix("./")
    return path if con.execute("SELECT 1 FROM files WHERE path=? AND lang != 'binary'", (path,)).fetchone() else None


def related(con: sqlite3.Connection, path: str) -> str:
    found = clean(con, path)
    if found is None:
        return f"'{path}' isn't in the index (paths are relative to the workspace root; ignored and binary files aren't indexed)."
    imports = [r[0] for r in con.execute("SELECT DISTINCT resolved FROM imports WHERE path=? AND resolved IS NOT NULL ORDER BY 1", (found,))]
    imported_by = [r[0] for r in con.execute("SELECT DISTINCT path FROM imports WHERE resolved=? AND path!=? ORDER BY 1", (found, found))]
    names = [r[0] for r in con.execute("SELECT qualname FROM symbols WHERE path=? AND kind IN ('function', 'class', 'type') "
                                       "AND instr(qualname, '.') = 0 LIMIT 500", (found,)) if len(r[0]) > 2]
    users = con.execute(f"SELECT path, COUNT(DISTINCT name), SUM(count) FROM refs WHERE path != ? AND name IN ({','.join('?' * len(names))}) "
                        "GROUP BY path ORDER BY 2 DESC, 3 DESC, 1 LIMIT 15", (found, *names)).fetchall() if names else []
    lines = [found, "imports: " + (", ".join(imports) or "(nothing in the workspace)"),
             "imported by: " + (", ".join(imported_by) or "(nothing)")]
    if users:
        lines.append("uses its names: " + ", ".join(f"{p} ({n} names)" for p, n, _ in users))
    return "\n".join(lines)


def context_for(con: sqlite3.Connection, task: str, n: int = 8) -> str:
    """The files to read for a task: best first, each with the line ranges that matched and why."""
    wanted = set(words(task)) - STOP
    if not wanted:
        return "give a few words about what you are looking for, e.g. 'retry after a rate limit'"
    paths = [r[0] for r in con.execute("SELECT path FROM files WHERE lang != 'binary'")]
    hits = [(p, wanted & set(words(p)), set(), None) for p in paths]                  # (path, name words, doc words, range)
    for path, qual, kind, line, end, doc in con.execute("SELECT path, qualname, kind, line, end_line, doc FROM symbols"):
        by_name = wanted & set(words(qual)) if kind != "module" else set()
        by_doc = wanted & set(words(doc))
        if by_name or by_doc:
            hits.append((path, by_name, by_doc, (line, end, qual)))
    holders: dict[str, set] = defaultdict(set)                                       # word -> the files it matches in
    for path, a, b, _ in hits:
        for w in a | b:
            holders[w].add(path)
    rarity = {w: math.log(1 + len(paths) / len(f)) ** 2 for w, f in holders.items()}      # squared IDF: a rare word ("approv") beats a common one ("tool", "call") that only piles up in big files
    score: dict[str, float] = defaultdict(float)
    why: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    ranges: dict[str, list] = defaultdict(list)
    for path, a, b, rng in hits:
        if rng is None:                                                              # the path's own words
            if a:
                score[path] += 2 * sum(rarity[w] for w in a)
                why[path]["path"] |= a
            continue
        points = 3 * sum(rarity[w] for w in a) + sum(rarity[w] for w in b)
        why[path]["name"] |= a
        why[path]["doc"] |= b
        ranges[path].append((-points, *rng))
    for path, found in why.items():                                                  # each word counts once per file: eight `call_*` functions are not eight times the answer
        score[path] += 3 * sum(rarity[w] for w in found["name"]) + sum(rarity[w] for w in found["doc"])
    if "test" not in wanted:                                          # a test file's long names match everything: source before tests, unless asked for tests
        for path in score:
            if TEST_PATH.search(path):
                score[path] *= TEST_WEIGHT
    best = sorted(score, key=lambda p: (-score[p], p))[:TOP_HITS]
    for top in best:                                                   # one hop: what the best hits import is probably relevant too
        for (target,) in con.execute("SELECT DISTINCT resolved FROM imports WHERE path=? AND resolved IS NOT NULL", (top,)):
            if target != top:
                score[target] += 1
                why[target]["imported by"].add(top)
    ranked = sorted(score, key=lambda p: (-score[p], p))[:n]
    if not ranked:
        return f"nothing in the index matches '{task}'. Try other words, or grep."
    out = []
    for path in ranked:
        reason = "; ".join(f"{k}: {', '.join(sorted(v))}" for k, v in why[path].items())
        out.append(f"{path}  - {reason}")
        out += [f"  {line}-{end} {qual}" for _, line, end, qual in sorted(ranges[path])[:RANGES]]
    return "\n".join(out)
