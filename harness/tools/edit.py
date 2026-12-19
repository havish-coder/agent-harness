"""Lesson 12: changing files safely.

`edit_file` replaces an exact piece of text; `write_file` creates or overwrites a whole file; `write_function` puts whole new
functions, methods or classes into a Python file, found by name.
All refuse to touch a file the model hasn't read, or one that changed since it was read,
and both return a diff so the model (and the user, when approving) can see what changes.
"""
import ast
import codecs
import difflib
import hashlib
import re
import textwrap
import warnings

from harness.tools.base import Tool, tool
from harness.tools.fs import read_lines
from harness.tools.merge import MergeError, merge, why
from harness.workspace import SEEN_MAX, FileStamp, Workspace

MAX_EDIT_BYTES = 1_000_000
DIFF_CONTEXT = 2
MAX_DIFF_LINES = 60
# "    12\t" — the prefix read_file adds. Models sometimes copy it into old_string.
LINE_PREFIX = re.compile(r"^ *\d+\t", re.MULTILINE)


ESCAPED = "the code had \\n written as two characters; the harness turned them into line breaks."


def parses(code: str) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(textwrap.dedent(code))
    except (SyntaxError, ValueError):
        return False
    return True


def unescaped(text: str, py: bool) -> str | None:
    """Small models write line breaks as the two characters backslash and n. The text with those made real, when that is surely what was meant: Python only if it
    doesn't parse as sent and does parse fixed; other files only a whole file on one line. ponytail: no scan for strings; code that already parses is left alone."""
    if "\\n" not in text:
        return None
    fixed = text.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')
    ok = (not parses(text) and parses(fixed)) if py else ("\n" not in text and text.count("\\n") >= 2)
    return fixed if ok else None


class EditError(Exception):
    """A planned edit can't be applied. The message is written for the model."""


def lines_word(n: int) -> str:
    return f"{n} line" if n == 1 else f"{n} lines"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def unified_diff(name: str, before: str, after: str) -> str:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{name}", f"b/{name}",
                                      n=DIFF_CONTEXT, lineterm=""))
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"... ({len(lines) - MAX_DIFF_LINES} more diff lines)"]
    return "\n".join(lines)


def make_edit_tools(ws: Workspace, history=None) -> list[Tool]:
    """`history` (Lesson 43), when given, is shown each file's exact bytes just before a tool overwrites them, so the change can be undone."""

    def check_fresh(p, name: str, tool: str = "edit_file") -> bytes:
        """The file must have been read in this conversation and not changed since.

        When it hasn't been (or has changed), the error includes the current content, which
        counts as reading it, and says plainly that nothing was changed. Measured (Lesson 24):
        after a bare "read it first" refusal the model read the file and then believed its edit
        had been applied, never retrying it. `tool` words the retry for the tool that was called.
        """
        stamp: FileStamp | None = ws.reads.get(p)
        by_code = tool == "write_function"
        if stamp is None:
            raise EditError(f"the edit was NOT made: you hadn't read '{name}' yet. Its current content is "
                            f"below (this counts as reading it). "
                            + ("If your code still fits it, call write_function again with the same arguments." if by_code
                               else "If your old_string matches it, call the tool again with the same arguments.") + f"\n{current(name)}")
        if p.stat().st_size > MAX_EDIT_BYTES:      # before reading: a huge file is never loaded just to be refused
            raise EditError(f"'{name}' is too large to edit ({p.stat().st_size:,} bytes; the limit is {MAX_EDIT_BYTES:,})")
        data = p.read_bytes()
        if p.stat().st_mtime_ns != stamp.mtime_ns and digest(data) != stamp.digest:
            ws.forget_reads()
            raise EditError(f"the edit was NOT made: '{name}' changed since you read it (by the user or "
                            f"another program). Its current content is below; "
                            + ("call write_function again with code that fits it." if by_code else "call the tool again with an old_string that matches it.")
                            + f"\n{current(name)}")
        return data

    def load(p, name: str, tool: str = "edit_file") -> tuple[bytes, str]:
        """A file's bytes and its UTF-8 text (a BOM dropped; the callers put it back), once it is fresh and editable."""
        data = check_fresh(p, name, tool)
        # ponytail: UTF-16 is read but not edited (P3); a UTF-8 BOM is dropped here and put back on write
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            raise EditError(f"'{name}' is UTF-16; {tool} only edits UTF-8 files. Convert it first (for example "
                            "with PowerShell: Get-Content x | Set-Content -Encoding utf8 x) or ask the user.")
        try:
            return data, data.removeprefix(codecs.BOM_UTF8).decode("utf-8")
        except UnicodeDecodeError:
            raise EditError(f"'{name}' is not UTF-8 text, so it can't be edited safely") from None

    def current(name: str) -> str:
        """The file as read_file would show it, recorded as read."""
        try:
            return read_lines(ws, name)
        except (OSError, ValueError) as e:
            return f"(could not show it: {e})"

    def remember(p, data: bytes) -> None:
        """After our own write the model knows the new content: keep the file 'fresh'."""
        st = p.stat()
        ws.reads[p] = FileStamp(st.st_mtime_ns, st.st_size, digest=digest(data),
                                seen=data if len(data) <= SEEN_MAX else None)      # upgrade U4

    notes: dict[str, str] = {}              # what edit_file had to guess, said in its result

    def plan_edit(path: str, old_string: str, new_string: str, replace_all: bool):
        """Work out the edit without writing anything. Returns (p, name, before, after, count)."""
        p = ws.path(path)
        name = ws.display(p)
        if old_string == new_string:
            there = p.is_file() and old_string.strip() in p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            to_change = " To change a function, send its new version with write_function." if p.suffix == ".py" else ""
            raise EditError("old_string and new_string are identical, so there is nothing to change"
                            + (f": {name} already says exactly that.{valid(p, p.read_bytes())}" if there else ".") + to_change)
        if not p.exists():
            raise EditError(f"no file named '{name}'.{ws.suggest(p)} To create a new file, use write_file")
        if p.is_dir():
            raise EditError(f"'{name}' is a folder")
        if old_string == "":
            raise EditError("old_string is empty. Copy the exact text to replace from read_file, "
                            "or use write_file to replace the whole file")
        data, text = load(p, name)

        old, new = old_string, new_string
        if "\r\n" in text and "\r\n" not in old:      # file uses Windows line endings, model sent \n
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        count = text.count(old)
        if count == 0 and LINE_PREFIX.search(old):    # model copied read_file's line numbers
            stripped_old = LINE_PREFIX.sub("", old)
            if text.count(stripped_old):
                old, new, count = stripped_old, LINE_PREFIX.sub("", new), text.count(stripped_old)
        if count == 0:                                # nearly right: the same lines, or the whole new version of a function (ADR 0068)
            near = same_lines(text, old_string, new_string) or (whole_function(text, old_string, new_string) if p.suffix == ".py" else None)
            if near:
                old, new, why = near
                notes[str(p)] = why
                if "\r\n" in text:
                    new = new.replace("\r\n", "\n").replace("\n", "\r\n")
                count = text.count(old)
        if count == 0:
            whole = " Or send a function's whole new version as new_string: it replaces the function of that name." if p.suffix == ".py" else ""
            raise EditError(f"old_string was not found in '{name}'. It must match the file exactly, "
                            f"including spaces and indentation, without read_file's line numbers.{whole}"
                            + closest_hint(text, old))
        if count > 1 and not replace_all:
            lines = [text.count("\n", 0, m.start()) + 1 for m in re.finditer(re.escape(old), text)]
            raise EditError(f"old_string appears {count} times in '{name}' (lines {', '.join(map(str, lines[:10]))}). "
                            "Include more surrounding lines so it matches exactly one place, "
                            "or set replace_all=true to change every occurrence")
        after = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        keeps_working(p, name, data, after.encode("utf-8"))
        return p, name, text, after, count if replace_all else 1

    def plan_function(path: str, code: str):
        """Work out a write_function without writing anything. Returns (p, name, old bytes, new bytes, old text, new text, notes), the texts with "\\n" line ends."""
        p = ws.path(path)
        name = ws.display(p)
        if not p.exists():
            raise EditError(f"no file named '{name}'.{ws.suggest(p)} To create a new file, use write_file")
        if p.is_dir():
            raise EditError(f"'{name}' is a folder")
        if p.suffix != ".py":
            raise EditError(f"'{name}' is not a Python file: use edit_file for it")
        data, text = load(p, name, "write_function")
        crlf = "\r\n" in text
        if crlf and text.count("\r\n") != text.count("\n"):
            raise EditError(f"'{name}' has mixed line endings (some Windows, some not), so write_function can't keep them. Use edit_file")
        before = text.replace("\r\n", "\n")
        fixed = unescaped(code, True)
        try:
            after, notes = merge(before, fixed or code)
        except MergeError as e:
            raise EditError(str(e)) from None
        if fixed:
            notes.append(ESCAPED)
        final = (codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b"") + (after.replace("\n", "\r\n") if crlf else after).encode("utf-8")
        return p, name, data, final, before, after, notes

    def check_function(path: str, code: str) -> str | None:
        try:
            plan_function(path, code)
        except EditError as e:
            return f"Error: {e}"
        return None

    def preview_function(path: str, code: str) -> str:
        _, name, _, _, before, after, _ = plan_function(path, code)
        return unified_diff(name, before, after)

    @tool(read_only=False, concurrency_safe=False)
    def write_function(path: str, code: str) -> str:
        """Add or replace whole functions, methods or classes in a Python file. Send the complete new code; the rest of the file stays. Read the file first.

        Args:
            code: Whole definitions, plus any import they need.
        """
        p, name, old_bytes, data, before, after, said = plan_function(path, code)
        if history is not None:
            history.record(p, old_bytes, data, "write_function")
        p.write_bytes(data)
        remember(p, data)
        done = [n for n in said if n.startswith(("replaced ", "added "))]
        warnings = "".join(f"\nNote: {n}" for n in said if n not in done)
        return f"Edited {name}: {', '.join(done)}.{valid(p, data)}{warnings}\n{unified_diff(name, before, after)}"

    write_function.check = check_function
    write_function.preview = preview_function

    def check_edit(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str | None:
        try:
            plan_edit(path, old_string, new_string, replace_all)
        except EditError as e:
            return f"Error: {e}"
        return None

    def preview_edit(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        _, name, before, after, _ = plan_edit(path, old_string, new_string, replace_all)
        return unified_diff(name, before, after)

    @tool(read_only=False, concurrency_safe=False)
    def edit_file(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        """Change part of a file. Read it with read_file first. For a new file, use write_file.

        Args:
            old_string: Exact text from the file (no line numbers); must be unique.
        """
        notes.clear()
        p, name, before, after, count = plan_edit(path, old_string, new_string, replace_all)
        old_bytes = p.read_bytes()
        data = (codecs.BOM_UTF8 if old_bytes.startswith(codecs.BOM_UTF8) else b"") + after.encode("utf-8")
        if history is not None:
            history.record(p, old_bytes, data, "edit_file")     # the copy is kept before the write, not after
        p.write_bytes(data)         # bytes: keep the file's own line endings exactly
        remember(p, data)
        noun = "replacement" if count == 1 else "replacements"
        return f"Edited {name}: {count} {noun}{notes.get(str(p), '')}.{valid(p, data)}{lost_names(p, before, after)}\n{unified_diff(name, before, after)}"

    edit_file.check = check_edit
    edit_file.preview = preview_edit

    def check_write(path: str, content: str) -> str | None:
        p = ws.path(path)
        content = unescaped(content, p.suffix == ".py") or content
        if p.is_dir():
            return f"Error: '{ws.display(p)}' is a folder"
        if p.exists():
            try:
                check_fresh(p, ws.display(p))
            except EditError as e:
                return f"Error: {e}. (write_file replaces the whole file; for small changes use edit_file)"
            try:
                keeps_working(p, ws.display(p), p.read_bytes(), content.encode("utf-8"))
            except EditError as e:
                return f"Error: {e}"
        return None

    def preview_write(path: str, content: str) -> str:
        p = ws.path(path)
        content = unescaped(content, p.suffix == ".py") or content
        name = ws.display(p)
        if not p.exists():
            lines = content.splitlines()
            shown = "\n".join(f"+{line}" for line in lines[:MAX_DIFF_LINES])
            more = f"\n... ({len(lines) - MAX_DIFF_LINES} more lines)" if len(lines) > MAX_DIFF_LINES else ""
            return f"new file {name} ({lines_word(len(lines))})\n{shown}{more}"
        return unified_diff(name, p.read_text(encoding="utf-8", errors="replace"), content)

    @tool(read_only=False, concurrency_safe=False,
          destructive=lambda args: ws.path(args["path"]).exists())
    def write_file(path: str, content: str) -> str:
        """Create a file, or replace one whole. Read an existing file first; for small changes use edit_file."""
        error = check_write(path, content)
        if error:
            raise EditError(error.removeprefix("Error: "))
        p = ws.path(path)
        name = ws.display(p)
        fixed = unescaped(content, p.suffix == ".py")
        content, said = fixed or content, f"\nNote: {ESCAPED}" if fixed else ""
        existed = p.exists()
        before = p.read_text(encoding="utf-8", errors="replace") if existed else ""
        data = content.encode("utf-8")
        if history is not None:
            made = []                                 # folders this write creates, so undoing it can remove them again
            for d in (p.parent, *p.parent.parents):
                if d.exists():
                    break
                made.append(d)
            history.record(p, p.read_bytes() if existed else None, data, "write_file", made)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        remember(p, data)
        n = len(content.splitlines())
        if not existed:
            return f"Created {name} ({lines_word(n)}).{valid(p, data)}{said}"
        gone = lost_names(p, before, content)
        return (f"Overwrote {name} ({lines_word(n)}, was {len(before.splitlines())}).{valid(p, data)}{gone}{said}\n"
                f"{unified_diff(name, before, content)}")

    write_file.check = check_write
    write_file.preview = preview_write
    return [edit_file, write_file, write_function]


def valid(p, data: bytes) -> str:
    """For a Python file: does it parse? Said after every change, since a small model sees errors that aren't there and misses those that are.
    ponytail: Python only, with the parser we run on; other languages need their own tool."""
    if p.suffix != ".py":
        return ""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(data)
    except SyntaxError as e:
        return f" SYNTAX ERROR in {p.name}, line {e.lineno}: {why(e)}. Fix this first."
    except ValueError:
        return ""
    return f" {p.name} has no syntax errors."


def keeps_working(p, name: str, before: bytes, after: bytes) -> None:
    """A change that turns a Python file that parses into one that doesn't is refused: a small model can't repair a file it broke (ADR 0068)."""
    broken = valid(p, after)
    if "SYNTAX ERROR" in broken and "SYNTAX ERROR" not in valid(p, before):
        raise EditError(f"this edit was NOT applied, because it would break {name}:{broken.removesuffix(' Fix this first.')} "
                        "The file is unchanged and still works. Send the edit again with that line corrected")


def lost_names(p, before: str, after: str) -> str:
    """After write_file or edit_file: the functions and classes the file had and hasn't any more (said in the result, since this is how code disappears:
    an edit whose old_string covers a whole function and whose new_string leaves it out). Python with its parser; JS/TS, Go, Rust, C/C++ and Java with
    the code map's patterns; other files say nothing."""
    from harness.graph import other
    if p.suffix == ".py":
        if "SYNTAX ERROR" in valid(p, before.encode("utf-8")):
            return ""
        from harness.graph.py import parse

        def names(text):
            return {s[0] for s in parse(text)[0] if s[1] != "module"}
    elif p.suffix.lower() in other.EXT:
        def names(text):
            return {s[0] for s in other.scan(text, other.EXT[p.suffix.lower()])[0]}
    else:
        return ""
    gone = sorted(names(before) - names(after))
    return (f" These definitions are gone: {', '.join(gone[:12])}{' ...' if len(gone) > 12 else ''}. If you didn't mean to remove them, put them back."
            if gone else "")


def indent_of(text: str) -> str:
    line = next((x for x in text.splitlines() if x.strip()), "")
    return line[:len(line) - len(line.lstrip())]


def reindent(text: str, indent: str) -> str:
    """`text` moved so that its first line starts at `indent`, the rest keeping its shape."""
    return textwrap.indent(textwrap.dedent(text), indent, lambda line: bool(line.strip()))


def same_lines(text: str, old: str, new: str) -> tuple[str, str, str] | None:
    """The one place whose lines are old's but for the spaces around them: (the text there, new at its indentation, what was guessed)."""
    lines, want = text.splitlines(keepends=True), [x.strip() for x in old.strip("\r\n").splitlines()]
    at = [i for i in range(len(lines) - len(want) + 1) if [x.strip() for x in lines[i:i + len(want)]] == want] if any(want) else []
    if len(at) != 1:
        return None
    there = "".join(lines[at[0]:at[0] + len(want)])
    end = there[len(there.rstrip("\r\n")):]
    there = there.rstrip("\r\n") if text.count(there.rstrip("\r\n")) == 1 else there
    return there, reindent(new.strip("\r\n"), indent_of(there)) + ("" if not there.endswith(("\n", "\r")) else end), " (the indentation was adjusted)"


def whole_function(text: str, old: str, new: str) -> tuple[str, str, str] | None:
    """`new` is the complete new version of one function or class that `old` names too: merged into the file whatever old's other lines say. Returns (the whole text, the merged text, why)."""
    from harness.graph.py import DECL, parse
    try:
        body = ast.parse(textwrap.dedent(new)).body
    except (SyntaxError, ValueError):
        return None
    if len(body) != 1 or not isinstance(body[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return None
    name = body[0].name
    if name not in [m[3] for line in old.splitlines() if (m := DECL.match(line))]:
        return None
    found = [s for s in parse(text)[0] if s[1] != "module" and s[0].rsplit(".", 1)[-1] == name]
    if len(found) != 1 or text.count("\r\n") not in (0, text.count("\n")):
        return None
    try:
        merged, done = merge(text.replace("\r\n", "\n"), new)       # in its place, keeping what it leaves out: a class sent with some of its methods keeps the others
    except MergeError:
        return None
    if not isinstance(body[0], ast.ClassDef) and not done[0].startswith("replaced"):       # a def that was added, not put in place of the one old names, isn't what was said
        return None
    return text, merged, f" (old_string wasn't there word for word, so the whole of {found[0][0]} was replaced)"


def closest_hint(text: str, old: str) -> str:
    """Show the line most similar to old_string's first line, to help the model retry."""
    first = next((line for line in old.splitlines() if line.strip()), "")
    if not first:
        return ""
    lines = text.splitlines()
    best = difflib.get_close_matches(first, lines, n=1, cutoff=0.6)
    if not best:
        return ""
    n = lines.index(best[0]) + 1
    return f"\nThe most similar line in the file is line {n}: {best[0]!r}"
