"""Scale S3: symbols, imports and references of a Python file, read with the standard library's `ast`.

`ast.parse` turns source into a tree; walking it gives every `def` and `class` with its exact first and last line
(`end_lineno`), which is what lets `read_symbol` return one function instead of the file. If the file has a syntax
error (half-typed code is exactly when you want a map) we fall back to a regex over the `def`, `class` and `import` lines.
"""
import ast
import re
from collections import Counter

from harness.graph.other import IDENT, close_ranges

DECL = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+(\w+)")
IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))")


def signature(node) -> str:
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {node.name}({ast.unparse(node.args)}){ret}"[:160]


def first_line(doc: str | None) -> str:
    return doc.strip().splitlines()[0][:160] if doc and doc.strip() else ""


def parse(text: str) -> tuple[list[tuple], list[str], dict[str, int]]:
    """(symbols, imports, refs): symbols as (qualname, kind, line, end_line, signature, doc), refs as {name: count}."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return fallback(text)
    symbols, imports, refs = [], [], Counter()
    if tree.body and isinstance(tree.body[0], ast.Expr) and ast.get_docstring(tree):   # the module's own docstring explains the file
        symbols.append(("<module>", "module", 1, tree.body[0].end_lineno, "", first_line(ast.get_docstring(tree))))

    def walk(node, prefix: str, in_class: bool):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                is_class = isinstance(child, ast.ClassDef)
                qual = prefix + child.name
                kind = "class" if is_class else "method" if in_class else "function"
                symbols.append((qual, kind, child.lineno, child.end_lineno, signature(child), first_line(ast.get_docstring(child))))
                walk(child, qual + ".", is_class)
            else:
                walk(child, prefix, in_class)
    walk(tree, "", False)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            imports.append(base)           # `from pkg import name`: name may be a module too, so try pkg.name as well
            imports += [base + ("" if base.endswith(".") else ".") + a.name for a in node.names if a.name != "*"]
        elif isinstance(node, ast.Name):
            refs[node.id] += 1
        elif isinstance(node, ast.Attribute):
            refs[node.attr] += 1
    return symbols, imports, {k: v for k, v in refs.items() if len(k) > 2}   # ponytail: short names (i, x, db) are noise


def fallback(text: str) -> tuple[list[tuple], list[str], dict[str, int]]:
    """A file that doesn't parse: its def/class/import lines by regex, so it still has a map."""
    lines = text.splitlines()
    symbols, imports, stack = [], [], []        # stack: (indent, qualname, is_class)
    for n, line in enumerate(lines, 1):
        m = IMPORT.match(line)
        if m:
            imports.append(m.group(1) or m.group(2))
            continue
        m = DECL.match(line)
        if m:
            indent, is_class = len(m.group(1)), m.group(2) == "class"
            while stack and stack[-1][0] >= indent:
                stack.pop()
            qual = (stack[-1][1] + "." if stack else "") + m.group(3)
            kind = "class" if is_class else "method" if stack and stack[-1][2] else "function"
            symbols.append([qual, kind, n, n, line.strip().rstrip(":")[:160], ""])
            stack.append((indent, qual, is_class))
    return close_ranges(symbols, lines), imports, dict(Counter(IDENT.findall(text)))


def resolve(path: str, module: str, files: set[str]) -> str | None:
    """`harness.tools.base` -> harness/tools/base.py (or the package's __init__.py); `.x` and `..x` start at the importer's folder."""
    dots = len(module) - len(module.lstrip("."))
    parts = [p for p in module[dots:].split(".") if p]
    folder = path.split("/")[:-1]
    base = "/".join((folder[:len(folder) - (dots - 1)] if dots else []) + parts)
    return next((c for c in (base + ".py", base + "/__init__.py") if base and c in files), None)
