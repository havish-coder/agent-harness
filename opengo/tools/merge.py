"""write_function: put whole functions, methods, classes, imports and constants into a Python file.

A 4B model has the right new function and can't do find-and-replace (49 of 75 edits sent old text == new text), so it sends only the new code and
this module puts it in place. The one thing that must never happen is code disappearing, so the work is done twice, by two separate pieces of code:
`Merger` decides where things go and splices lines; `verify` then reads the result back with `ast` and proves that everything the file had is still
there, unchanged unless it was sent, and that everything sent is there exactly as sent. If the proof fails nothing is returned.

Lines are always split with `split("\\n")`, never `splitlines()`: `ast` counts lines that way, and U+2028 or a form feed don't end a line.
"""
import ast
import copy
import io
import re
import sys
import tokenize
from collections import Counter

PY = f"{sys.version_info[0]}.{sys.version_info[1]}"


def why(e: Exception) -> str:
    """A syntax error's message, with its line, and the cause a small model can't guess: before 3.12 an f-string
    can't reuse its own quote inside {} (seen live: 7 identical retries of f"{c["file"]}")."""
    msg, line = getattr(e, "msg", str(e)), (getattr(e, "text", None) or "").strip()
    if msg.startswith("f-string") and sys.version_info < (3, 12):
        msg += f" (Python {PY} doesn't allow the f-string's own quote inside {{}}: write c['file'], not c[\"file\"])"
    return msg + (f": {line[:120]}" if line else "")

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
FENCE = re.compile(r"\A\s*```[\w+.-]*[ \t]*\n(.*?)\n?[ \t]*```\s*\Z", re.DOTALL)
# a comment that stands in for code that was left out; only a problem when the current version doesn't have the same comment
PLACEHOLDER = re.compile(r"^(?:\.\.\.|unchanged|same as (?:before|above))|existing code|rest of (?:the )?(?:function|method|class|code|file)|(?:code|logic|implementation) (?:here|unchanged|as before)", re.I)
INDENT = re.compile(r"[ \t]*")
UNSAFE = "this change could not be made safely; nothing was changed"
KINDS = {"def": "function", "class": "class", "var": "variable", "other": "variable assigned in a way write_function can't replace"}


class MergeError(Exception):
    """The code can't be merged (or the merge couldn't be proved safe). The message is written for the model; nothing was changed."""


def span(node, off: int = 0) -> tuple[int, int]:
    """[first, end) line indexes of a definition, its decorators included. `off`: lines in front of the source that the node's numbers count."""
    lo = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    return lo - 1 - off, node.end_lineno - off


def is_doc(s) -> bool:
    return isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str)


def is_filler(s) -> bool:
    """`pass`, `...` or a docstring: nothing to merge."""
    return isinstance(s, ast.Pass) or is_doc(s) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis)


def is_main(s) -> bool:
    return isinstance(s, ast.If) and ast.unparse(s.test).replace("'", '"') == '__name__ == "__main__"'


def is_future(s) -> bool:
    return isinstance(s, ast.ImportFrom) and s.module == "__future__"


def is_import(s) -> bool:
    return isinstance(s, (ast.Import, ast.ImportFrom))


def is_method(f) -> bool:
    """First argument self or cls, or a staticmethod/classmethod decorator."""
    args = f.args.posonlyargs + f.args.args
    decorated = any(getattr(d, "id", getattr(d, "attr", "")) in ("staticmethod", "classmethod") for d in f.decorator_list)
    return decorated or bool(args and args[0].arg in ("self", "cls"))


def bound(s) -> list[tuple[str, str]]:
    """The (name, kind) a statement binds, kind being def, class, var (`NAME = value`) or other (tuple assignment, `a = b = 1`)."""
    if isinstance(s, DEFS):
        return [(s.name, "def")]
    if isinstance(s, ast.ClassDef):
        return [(s.name, "class")]
    if isinstance(s, (ast.Assign, ast.AnnAssign)):
        targets = s.targets if isinstance(s, ast.Assign) else [s.target]
        kind = "var" if len(targets) == 1 and isinstance(targets[0], ast.Name) else "other"
        return [(n.id, kind) for t in targets for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    return []


def is_var(s) -> bool:
    return len(b := bound(s)) == 1 and b[0][1] == "var"


def nested(body) -> set[str]:
    """Names that module-level if/try/with/for blocks define: a definition there can't be found by name."""
    out, stack = set(), [s for s in body if not isinstance(s, (*DEFS, ast.ClassDef))]
    while stack:
        for c in ast.iter_child_nodes(stack.pop()):
            if isinstance(c, ast.stmt):
                out.update(name for name, _ in bound(c))
            if not isinstance(c, (*DEFS, ast.ClassDef)):
                stack.append(c)
    return out


def module_imports(tree) -> list:
    """Import statements that bind at module level, also those inside `try:` or `if:`."""
    out, stack = [], [tree]
    while stack:
        for c in ast.iter_child_nodes(stack.pop()):
            if is_import(c):
                out.append(c)
            elif not isinstance(c, (*DEFS, ast.ClassDef)):
                stack.append(c)
    return out


def import_keys(s) -> list[tuple[str | None, tuple]]:
    """(the name it binds, what it is) for each name an import statement brings in."""
    if isinstance(s, ast.Import):
        return [(a.asname or a.name.split(".")[0], ("i", a.name, a.asname)) for a in s.names]
    return [(None if a.name == "*" else a.asname or a.name, ("f", s.module, s.level, a.name, a.asname)) for a in s.names]


def strings(node) -> set[str]:
    """The text a function compares things with: `== "add"`, `in ("a", "b")`, `case "x":`."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Compare):
            for x in [n.left, *n.comparators]:
                out.update(y.value for y in (x.elts if isinstance(x, (ast.Tuple, ast.List, ast.Set)) else [x])
                           if isinstance(y, ast.Constant) and isinstance(y.value, str))
        elif isinstance(n, getattr(ast, "MatchValue", ())) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
            out.add(n.value.value)
    return out


def unit(s, scope: str = "") -> tuple[tuple, str]:
    """(what a statement is, its shape) for comparing a file before and after. `scope` is the class it is in ("Repo."): Repo.log and log are different things.
    A class is its header only: its members are units of their own."""
    if isinstance(s, DEFS):
        return ("def", scope + s.name), ast.dump(s)
    if isinstance(s, ast.ClassDef):
        head = copy.copy(s)
        head.body = []
        return ("class", scope + s.name), ast.dump(head)
    if is_var(s):
        return ("var", scope + bound(s)[0][0]), ast.dump(s)
    dump = ast.dump(s)
    return (("main",) if is_main(s) else ("stmt", dump)), dump


def flat(body, out: set, scope: str = "") -> set:
    for s in body:
        out.add(unit(s, scope))
        if isinstance(s, ast.ClassDef):
            out.add((("class-all", scope + s.name), ast.dump(s)))
            flat(s.body, out, f"{scope}{s.name}.")
    return out


def verify(old, new, changed: Counter, scope: str = "") -> None:
    """Every statement of `old` is still in `new`, in the same order; one that changed is counted in `changed` (and must be a definition or constant)."""
    olds = [(unit(s, scope), s) for s in old]
    pool = Counter(k for (k, _), _ in olds)
    kept = []
    for s in new:
        u = unit(s, scope)
        if pool[u[0]] > 0:
            pool[u[0]] -= 1
            kept.append((u, s))
    if [k for (k, _), _ in kept] != [k for (k, _), _ in olds]:
        raise MergeError(UNSAFE)
    for ((key, dump), s), ((_, old_dump), o) in zip(kept, olds, strict=True):
        if dump != old_dump:
            if key[0] not in ("def", "var", "main"):
                raise MergeError(UNSAFE)
            changed[key] += 1
        if key[0] == "class":
            verify(o.body, s.body, changed, key[1] + ".")


def keys(body, scope: str = "") -> Counter:
    """How many of each unit a body has, classes' members included."""
    out = Counter()
    for s in body:
        out[unit(s, scope)[0]] += 1
        if isinstance(s, ast.ClassDef):
            out += keys(s.body, f"{scope}{s.name}.")
    return out


def scope_of(f, old_tree, indented: bool = False) -> str:
    """Where a sent function belongs, worked out from the file as it was (not from where it was put). A method (self or cls first, or sent indented: it came out
    of a class) goes to its namesake at module level only if that is a method itself; else to the class that has it; else, with no namesake, the only class."""
    body = old_tree.body
    if not (indented or is_method(f)):
        return ""
    namesake = next((s for s in body if isinstance(s, DEFS) and s.name == f.name), None)
    if namesake is not None and is_method(namesake):
        return ""
    classes = [s for s in body if isinstance(s, ast.ClassDef)]
    owners = [c for c in classes if any(n == f.name for m in c.body for n, _ in bound(m))]
    owner = owners[0] if len(owners) == 1 else classes[0] if not owners and namesake is None and len(classes) == 1 else None
    return owner.name + "." if owner else ""


def promised(body, old_tree, indented: bool = False) -> tuple[set, Counter, list]:
    """What the new file must contain because it was sent: (unit, shape) pairs, the units allowed to differ from the old file, import keys."""
    classes = {s.name for s in old_tree.body if isinstance(s, ast.ClassDef)}
    want, free, imports = set(), Counter(), []

    def add(s, scope: str):
        if isinstance(s, DEFS) or is_var(s) or is_main(s):
            u = unit(s, scope)
            want.add(u)
            free[u[0]] += 1

    for s in body:
        if isinstance(s, ast.ClassDef) and s.name in classes:
            for m in s.body:
                add(m, s.name + ".")
        elif isinstance(s, ast.ClassDef):
            want.add((("class-all", s.name), ast.dump(s)))
        elif is_import(s):
            imports += [k for _, k in import_keys(s)]
        else:
            add(s, scope_of(s, old_tree, indented) if isinstance(s, DEFS) else "")
    return want, free, imports


class Sent:
    """The code the model sent, parsed. `lines` are its lines; a node's numbers are shifted by `off` when it was wrapped to parse (a method copied with its indentation)."""

    def __init__(self, code: str):
        code = code.replace("\r\n", "\n")
        if m := FENCE.match(code):
            code = m[1]
        self.lines = code.split("\n")
        first = next((x for x in self.lines if x.strip()), "")
        self.off = 1 if first[:1] in (" ", "\t") else 0
        src = ("if 1:\n" if self.off else "") + code
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError) as e:
            raise MergeError(f"your code has a syntax error at line {max((getattr(e, 'lineno', None) or 1) - self.off, 1)}: {why(e)}; nothing was changed") from None
        if self.off and len(tree.body) > 1:       # the wrapper's body ended at a lower indentation: what follows would be silently dropped
            raise MergeError("your code starts indented but continues at a lower indentation. Send it all at one indentation level; nothing was changed")
        self.body = tree.body[0].body if self.off else tree.body
        if not self.body:
            raise MergeError("no code was sent; nothing was changed")
        # which lines start inside a multi-line string (their indentation is content, never touched), and where the comments are
        self.inside, self.comments, opened = set(), [], []
        try:
            for t in tokenize.generate_tokens(io.StringIO(src).readline):
                name = tokenize.tok_name.get(t.type)
                if name == "FSTRING_START":                      # Python 3.12 reads an f-string as several tokens
                    opened.append(t.start[0])
                elif name == "FSTRING_END":
                    self.inside.update(r - 1 - self.off for r in range(opened.pop() + 1, t.end[0] + 1))
                elif name == "STRING":
                    self.inside.update(r - 1 - self.off for r in range(t.start[0] + 1, t.end[0] + 1))
                elif name == "COMMENT":
                    self.comments.append((t.start[0] - 1 - self.off, t.string))
        except (tokenize.TokenError, SyntaxError):
            raise MergeError(UNSAFE) from None

    def block(self, node, dst: str, comments: bool) -> list[str]:
        """The lines of a definition, re-indented to `dst` (plus the comment lines right above it when `comments`)."""
        a, b = span(node, self.off)
        old = INDENT.match(self.lines[a]).group()
        while comments and a > 0 and self.lines[a - 1].strip().startswith("#") and a - 1 not in self.inside:
            a -= 1
        out = []
        for i in range(a, b):
            line = self.lines[i]
            if i in self.inside:
                out.append(line)                                  # inside a string: not ours to change
            elif not line.strip():
                out.append("")
            else:
                out.append(dst + (line[len(old):] if line.startswith(old) else line.lstrip()))
        return out

    def comments_in(self, node) -> list[str]:
        a, b = span(node, self.off)
        return [c for i, c in self.comments if a <= i < b]


class Merger:
    """Splices the sent statements into the file's lines one at a time, parsing the file again after each so every position is current."""

    def __init__(self, text: str, sent: Sent):
        self.sent, self.did, self.warn = sent, [], []
        self.nl = text.endswith("\n") or not text
        self.lines = (text[:-1] if text.endswith("\n") else text).split("\n") if text else []

    def text(self) -> str:
        return "\n".join(self.lines) + ("\n" if self.nl else "")

    def tree(self):
        try:
            return ast.parse(self.text())
        except (SyntaxError, ValueError):
            raise MergeError(UNSAFE) from None

    def put(self, at: int, block: list[str], before: int, after: int) -> None:
        """Insert `block` before line `at`, with at least `before` blank lines above and `after` below (nothing is added next to the file's ends)."""
        lines = self.lines
        above = next((i for i in range(at) if lines[at - 1 - i].strip()), at)
        below = next((i for i in range(len(lines) - at) if lines[at + i].strip()), len(lines) - at)
        lines[at:at] = [""] * (before - above if at > above else 0) + block + [""] * (after - below if at + below < len(lines) else 0)

    def swap(self, old, node, new: list[str], label: str) -> None:
        """Put `new` where `old` is. Left alone when it says the same: also when only blank lines differ in their spaces (not inside a string: the shapes must match)."""
        a, b = span(old)
        cur = self.lines[a:b]
        if cur != new and not ([x if x.strip() else "" for x in cur] == new and ast.dump(old) == ast.dump(node)):
            self.lines[a:b] = new
            self.did.append(f"replaced {label}")

    def home(self) -> int:
        """Where a new top-level definition goes: before the `if __name__` block (and the comments above it), else the end of the file."""
        body = self.tree().body
        i = next((i for i, s in enumerate(body) if is_main(s)), None)
        if i is None:
            while self.lines and not self.lines[-1].strip():
                self.lines.pop()
            return len(self.lines)
        at, floor = body[i].lineno - 1, body[i - 1].end_lineno if i else 0
        while at > floor and self.lines[at - 1].lstrip().startswith("#"):
            at -= 1
        return at

    def top(self, future: bool) -> tuple[int, int, int]:
        """(line, blank lines before, blank lines after) for a new import: after the last import, else after the docstring; a __future__ one before the others."""
        body = self.tree().body
        imports = [s for s in body if is_import(s) and (is_future(s) or not future)]
        doc = body[0] if body and is_doc(body[0]) else None
        anchor = imports[-1] if imports else doc
        if anchor is None:
            first = span(body[0])[0] if body else len(self.lines)
            at = 0
            while at < first and self.lines[at].lstrip().startswith("#"):         # a shebang or a header comment stays on top
                at += 1
            after_this = body[0] if body else None
        else:
            at = anchor.end_lineno
            after_this = next((s for s in body if s.lineno > anchor.end_lineno), None)
        after = 0 if imports or is_import(after_this) else 2 if isinstance(after_this, (*DEFS, ast.ClassDef)) else 1
        return at, 1 if anchor is doc and anchor is not None else 0, after

    def find(self, body, name: str, kind: str, where: str):
        """The one statement in `body` that binds `name` as `kind`, or None. Refuses what it can't place with certainty."""
        hits = [(s, k) for s in body for n, k in bound(s) if n == name]
        if len(hits) > 1:
            raise MergeError(f"'{name}' appears {'twice' if len(hits) == 2 else f'{len(hits)} times'} in {where} (a property getter and setter, or overloads?), "
                             "so write_function can't tell which one you mean. Use edit_file or write_file for these. Nothing was changed")
        if not hits:
            if where == "the file" and name in nested(body):
                raise MergeError(f"'{name}' exists in the file only inside an if/try/with block, where write_function can't place it. Use edit_file. Nothing was changed")
            return None
        if hits[0][1] != kind:
            raise MergeError(f"'{name}' is a {KINDS[hits[0][1]]} in {where}, not a {KINDS[kind]}. Use edit_file. Nothing was changed")
        return hits[0][0]

    def member_indent(self, cls) -> str:
        if cls.body[0].lineno == cls.lineno:
            raise MergeError(f"class {cls.name} has its body on the class line, so a member can't be added to it. Use edit_file. Nothing was changed")
        return INDENT.match(self.lines[span(cls.body[0])[0]]).group()

    def unfinished(self, node, old) -> None:
        """A placeholder comment, or an empty body over a real one: sending it would delete what it stands in for."""
        kind = "class" if isinstance(node, ast.ClassDef) else "function"
        was = "\n".join(self.lines[slice(*span(old))]) if old is not None else ""
        for c in self.sent.comments_in(node):
            if PLACEHOLDER.search(c.lstrip("#").strip(" ([{")) and c not in was:
                raise MergeError(f"'{node.name}' has a placeholder comment ({c}) instead of its code, and what you leave out would be deleted: send the whole {kind}. Nothing was changed")
        if old is not None and all(map(is_filler, node.body)) and not all(map(is_filler, old.body)):
            raise MergeError(f"'{node.name}' has an empty body, but the file's has code, and what you leave out would be deleted: send the whole {kind}. Nothing was changed")

    def write(self, f, old, cls, label: str) -> None:
        """Replace `old` with the function `f`, or add it (at the end of `cls`, or at the top level)."""
        self.unfinished(f, old)
        if old is not None:
            a, b = span(old)
            self.swap(old, f, self.sent.block(f, INDENT.match(self.lines[a]).group(), False), label)
            if gone := strings(old) - strings(f):
                self.warn.append(f"the old {f.name} also handled {', '.join(map(repr, sorted(gone)))}; the new one doesn't")
            return
        if cls is not None:
            self.put(cls.body[-1].end_lineno, self.sent.block(f, self.member_indent(cls), True), 1, 1)
        else:
            self.put(self.home(), self.sent.block(f, "", True), 2, 2)
        self.did.append(f"added {label}")

    def function(self, f) -> None:
        body = self.tree().body
        old, cls, label = self.find(body, f.name, "def", "the file"), None, f.name
        # a method (self or cls first, or sent indented: it came out of a class) replaces a module-level namesake only if that is a method too: median(data) isn't NormalDist.median
        classes = [s for s in body if isinstance(s, ast.ClassDef)]
        if (is_method(f) or self.sent.off) and not (old is not None and is_method(old)) and classes:
            owners = [c for c in classes if any(n == f.name for m in c.body for n, _ in bound(m))]
            if len(owners) > 1 or (not owners and (old is not None or len(classes) > 1)):
                names = ", ".join(c.name for c in (owners or classes))
                raise MergeError(f"'{f.name}' is a method, and it is not clear which one to put it in ({names}"
                                 f"{', or the function of that name' if old is not None and not owners else ''}): send it inside its class: class {(owners or classes)[0].name}: ... "
                                 "Nothing was changed")
            cls = (owners or classes)[0]
            old, label = self.find(cls.body, f.name, "def", f"class {cls.name}"), f"{cls.name}.{f.name}"
        self.write(f, old, cls, label)

    def attribute(self, cls, m) -> None:
        """`NAME = value` in a class: replaced, or added after the docstring and the assignments that start the class."""
        name = bound(m)[0][0]
        old = self.find(cls.body, name, "var", f"class {cls.name}")
        if old is not None:
            a, b = span(old)
            return self.swap(old, m, self.sent.block(m, INDENT.match(self.lines[a]).group(), False), f"{cls.name}.{name}")
        i = 1 if is_doc(cls.body[0]) else 0
        while i < len(cls.body) and is_var(cls.body[i]):
            i += 1
        at = span(cls.body[i - 1])[1] if i else span(cls.body[0])[0]
        self.put(at, self.sent.block(m, self.member_indent(cls), True), 1 if i == 1 and is_doc(cls.body[0]) else 0, 1)
        self.did.append(f"added {cls.name}.{name}")

    def klass(self, c) -> None:
        """A class that is in the file is merged member by member, never replaced; one that isn't is added whole."""
        old = self.find(self.tree().body, c.name, "class", "the file")
        self.unfinished(c, old)
        if old is None:
            self.put(self.home(), self.sent.block(c, "", True), 2, 2)
            self.did.append(f"added class {c.name}")
            return
        members = [m for m in c.body if not is_filler(m)]
        for m in members:
            if isinstance(m, ast.ClassDef) or not (isinstance(m, DEFS) or is_var(m)):
                what = f"a nested class ('{m.name}')" if isinstance(m, ast.ClassDef) else f"a {type(m).__name__} statement"
                raise MergeError(f"class {c.name} can only be merged from methods and simple assignments, and yours has {what}. Use edit_file. Nothing was changed")
        twice = [n for n, k in Counter(n for m in members for n, _ in bound(m)).items() if k > 1]
        if twice:
            raise MergeError(f"'{twice[0]}' appears twice in your class {c.name} (a property getter and setter, or overloads?). Use edit_file or write_file for these. Nothing was changed")
        heads = lambda x: [ast.dump(y) for y in (*x.bases, *x.keywords, *x.decorator_list)]      # noqa: E731
        if heads(c) != heads(old):
            self.warn.append(f"the file's class line of {c.name} (its bases and decorators) was kept; yours differed")
        if ast.get_docstring(c) not in (None, ast.get_docstring(old)):
            self.warn.append(f"the file's docstring of {c.name} was kept; yours differed")
        for m in members:
            cls = self.find(self.tree().body, c.name, "class", "the file")
            if isinstance(m, DEFS):
                self.write(m, self.find(cls.body, m.name, "def", f"class {c.name}"), cls, f"{c.name}.{m.name}")
            else:
                self.attribute(cls, m)

    def imports(self, s) -> None:
        """Add only the names the file doesn't import yet; refuse one that would take the place of a name another import binds."""
        have = [(local, key, st) for st in module_imports(self.tree()) for local, key in import_keys(st)]
        want = []
        for a, (local, key) in zip(s.names, import_keys(s), strict=True):
            if any(k == key for _, k, _ in have):
                continue
            clash = next((st for loc, k, st in have if loc and loc == local and not (k[0] == key[0] == "i" and k[2] is key[2] is None)), None)
            if clash is not None:
                raise MergeError(f"'{local}' is already imported differently in the file: `{ast.unparse(clash)}`. Adding `{ast.unparse(s)}` would silently break the code "
                                 "that uses it. Use edit_file if you really want to change that import. Nothing was changed")
            want.append(a)
        if want:
            narrowed = copy.copy(s)
            narrowed.names = want
            at, before, after = self.top(is_future(s))
            self.put(at, self.sent.block(s, "", False) if len(want) == len(s.names) else [ast.unparse(narrowed)], before, after)
            self.did.append("added import " + ", ".join(a.asname or a.name for a in want))

    def constant(self, s, early: bool) -> None:
        """`NAME = value`: replaced; else added with the imports and constants if it was sent before any definition, otherwise before the main block."""
        name = bound(s)[0][0]
        body = self.tree().body
        old = self.find(body, name, "var", "the file")
        if old is not None:
            a, b = span(old)
            return self.swap(old, s, self.sent.block(s, INDENT.match(self.lines[a]).group(), False), name)
        block = self.sent.block(s, "", True)
        if early:
            first = next((span(x)[0] for x in body if isinstance(x, (*DEFS, ast.ClassDef)) or is_main(x)), len(self.lines))
            anchor = next((x for x in reversed(body) if span(x)[0] < first and (is_import(x) or is_var(x))), None)
            if anchor is not None:
                self.put(anchor.end_lineno, block, 1 if is_import(anchor) else 0, 0)
            else:
                at, before, after = self.top(False)
                self.put(at, block, before, after)
        else:
            self.put(self.home(), block, 2, 2)
        self.did.append(f"added {name}")

    def main_block(self, s) -> None:
        mains = [x for x in self.tree().body if is_main(x)]
        if len(mains) > 1:
            raise MergeError("the file has two `if __name__ == \"__main__\"` blocks, so write_function can't tell which one you mean. Use edit_file. Nothing was changed")
        if mains:
            return self.swap(mains[0], s, self.sent.block(s, "", False), "if __name__ block")
        self.put(self.home(), self.sent.block(s, "", True), 2, 2)
        self.did.append("added if __name__ block")


def merge(text: str, code: str) -> tuple[str, list[str]]:
    """The file's new text and the notes for the result (what was done, then warnings), or MergeError. Pure: nothing is read or written.
    `text` has "\\n" line ends and no BOM; the caller converts."""
    try:
        return merged(text, code)
    except MergeError:
        raise
    except Exception as e:                       # ponytail: a bug in the placing must refuse, never lose code; the message is generic
        raise MergeError(UNSAFE) from e


def merged(text: str, code: str) -> tuple[str, list[str]]:
    sent = Sent(code)
    if "\r" in text:
        raise MergeError("the file has a carriage return that isn't part of a Windows line ending, so lines can't be counted safely. Use edit_file. Nothing was changed")
    try:
        old_tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        raise MergeError(f"the file has a syntax error at line {getattr(e, 'lineno', None) or 1}: {getattr(e, 'msg', e)}, so functions can't be found in it. "
                         "Send the whole corrected file with write_file. Nothing was changed") from None
    names = [s.name if hasattr(s, "name") else "if __name__ block" if is_main(s) else bound(s)[0][0] for s in sent.body
             if isinstance(s, (*DEFS, ast.ClassDef)) or is_main(s) or is_var(s)]
    if twice := [n for n, k in Counter(names).items() if k > 1]:
        raise MergeError(f"'{twice[0]}' appears twice in your code. Send each function once. Nothing was changed")
    m, seen_def = Merger(text, sent), False
    for s in sent.body:
        if is_filler(s):
            continue
        if isinstance(s, DEFS):
            m.function(s)
        elif isinstance(s, ast.ClassDef):
            m.klass(s)
        elif is_import(s):
            m.imports(s)
        elif is_main(s):
            m.main_block(s)
        elif is_var(s):
            m.constant(s, not seen_def)
        elif ast.dump(s) not in {ast.dump(x) for x in old_tree.body}:
            raise MergeError("write_function takes functions, classes, imports and constants; that statement is none of them. Use edit_file. Nothing was changed")
        seen_def = seen_def or isinstance(s, (*DEFS, ast.ClassDef)) or is_main(s)
    new = m.text()
    if new == text:
        raise MergeError(f"{', '.join(names) or 'the file'} already says exactly that; nothing was changed")
    check(old_tree, new, sent)
    return new, m.did + m.warn


def check(old_tree, new: str, sent: Sent) -> None:
    """The proof, independent of how the lines were placed: nothing the file had is gone or changed (but what was sent), and what was sent is all there."""
    try:
        new_tree = ast.parse(new)
    except (SyntaxError, ValueError):
        raise MergeError(UNSAFE) from None
    want, free, imports = promised(sent.body, old_tree, bool(sent.off))
    changed = Counter()
    verify(old_tree.body, new_tree.body, changed)
    here = {k for st in module_imports(new_tree) for _, k in import_keys(st)}
    before, after = keys(old_tree.body), keys(new_tree.body)
    once = any(after[k] != (before[k] or 1) for k in free)          # what was sent replaced one, or was added once: never a second copy
    if once or any(n > free[k] for k, n in changed.items()) or not want <= flat(new_tree.body, set()) or not set(imports) <= here:
        raise MergeError(UNSAFE)
