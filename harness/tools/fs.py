"""Lessons 07-10: tools for looking at files in the workspace.

Every path goes through Workspace.path (Lesson 28), which keeps it inside the workspace.
"""
import codecs
import hashlib
from itertools import islice
from pathlib import Path

from harness.ignore import Ignore
from harness.tools.base import Tool, scaled, tool
from harness.workspace import IGNORED_DIRS, Workspace

READ_LIMIT = 300          # lines per read_file call by default
MAX_LINE_CHARS = 500      # longer lines are cut (minified files, data blobs)
READ_BUDGET_CHARS = 7_000 # stop adding lines past this, just under the registry's 8,000 cap (both grow with the window, scale S1)
BINARY_SNIFF = 8_192      # a NUL byte in the first 8 KB means "binary"
MAX_READ_BYTES = 10_000_000   # bigger files are read line by line, never loaded whole

UNCHANGED = ("(file unchanged since you read these lines earlier in this conversation; "
             "use that earlier result)")


def as_workspace(ws: Path | Workspace) -> Workspace:
    return ws if isinstance(ws, Workspace) else Workspace(ws)


def workspace_snapshot(workspace: Path | Workspace, depth: int = 2, limit: int = 50) -> str:
    """An indented file tree for the system prompt, so the model knows what exists up front."""
    ws = as_workspace(workspace)
    root = ws.root
    lines = []
    ignore = Ignore(root)

    def walk(folder: Path, indent: str, level: int):
        for p in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
            if len(lines) >= limit:
                return
            if p.is_dir() and p.name in IGNORED_DIRS or ignore.match(p.relative_to(root).as_posix(), p.is_dir()):
                continue
            if ws.leads_outside(p):            # a link out of the workspace: name it, don't enter
                lines.append(f"{indent}{p.name}  (link outside the workspace)")
                continue
            lines.append(f"{indent}{p.name}/" if p.is_dir() else f"{indent}{p.name}")
            if p.is_dir() and level < depth:
                walk(p, indent + "  ", level + 1)

    walk(root, "", 1)
    if len(lines) >= limit:
        lines.append("... (more files not shown; use list_dir)")
    return "\n".join(lines) or "(empty)"


def decode_text(data: bytes, name: str = "the file") -> tuple[str, str]:
    """Bytes → (text, note). A BOM names the encoding; otherwise a NUL means binary, then UTF-8."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return data.decode("utf-16"), ""
        except UnicodeDecodeError:
            return data.decode("utf-16", errors="replace"), " (not valid UTF-16; bad bytes shown as �)"
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace"), ""
    if b"\0" in data[:BINARY_SNIFF]:
        raise ValueError(f"'{name}' is a binary file ({len(data):,} bytes); it can't be shown as text")
    try:
        return data.decode("utf-8"), ""
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), " (not valid UTF-8; bad bytes shown as �)"


def count_lines(p: Path) -> int:
    with open(p, "rb") as f:
        return sum(1 for _ in f)


def file_digest(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def read_lines(ws: Workspace, path: str, offset: int = 1, limit: int | None = None) -> str:
    """The body of read_file, shared with other tools that show files."""
    p = ws.path(path)
    name = ws.display(p)
    if not p.exists():
        raise FileNotFoundError(f"no file named '{name}'.{ws.suggest(p)}")
    if p.is_dir():
        raise IsADirectoryError(f"'{name}' is a folder; use list_dir to see what's inside")
    limit = scaled(READ_LIMIT) if limit is None else limit
    if limit < 1:
        raise ValueError("limit must be at least 1")

    size = p.stat().st_size
    big = size > MAX_READ_BYTES
    if big:
        lines = None
        with open(p, "rb") as f:
            head = f.read(BINARY_SNIFF)
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            raise ValueError(f"'{name}' is a UTF-16 file of {size / 1e6:.1f} MB, too large to read; "
                             f"files over {MAX_READ_BYTES // 1_000_000} MB must be UTF-8")
        decode_text(head, name)                      # raises the binary error; the text is not needed
        data, note = None, ""
    else:
        data = p.read_bytes()
        text, note = decode_text(data, name)
        lines = text.splitlines()
    # Models often count from 0, and "the last lines" is a common question: accept both.
    if offset == 0:
        offset = 1
    elif offset < 0:
        # ponytail: a big file's line count comes from one streaming pass (nothing is kept)
        count = len(lines) if lines is not None else count_lines(p)
        offset = max(1, count + offset + 1)         # -1 = the last line
    if ws.unchanged_since_read(p, offset, limit):
        return UNCHANGED
    ws.record_read(p, offset, limit, data)
    if big:
        stamp = ws.reads[p]
        if stamp.digest is None:                    # record_read digests only bytes in hand
            stamp.digest = file_digest(p)
        # ponytail: split on \n only (str.splitlines also splits on \r, \x0b...); fine for big logs
        with open(p, "rb") as f:
            rows = list(islice(f, offset - 1, offset + limit))      # one extra row: tells us if more follows
        lines = [r.decode("utf-8", errors="replace").rstrip("\r\n") for r in rows]
        if offset == 1 and lines and lines[0].startswith("\ufeff"):
            lines[0] = lines[0][1:]
        if any("\ufffd" in line for line in lines):
            note = " (not valid UTF-8; bad bytes shown as �)"
        if not lines:
            if offset == 1:
                return f"({name} is empty)"
            return f"(offset {offset} is past the end of {name}; use offset=-1 for the last line)"
        base = offset
    else:
        if not lines:
            return f"({name} is empty)"
        if offset > len(lines):
            return (f"(offset {offset} is past the end: {name} has {len(lines)} lines; "
                    f"the last line is offset={len(lines)}, or use offset=-1)")
        base = 1

    out, used, last = [], 0, offset - 1
    for n in range(offset, min(offset + limit, base + len(lines))):
        line = lines[n - base]
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + f"… [line cut: {len(line):,} chars]"
        row = f"{n:>6}\t{line}"
        if out and used + len(row) > scaled(READ_BUDGET_CHARS):
            break
        out.append(row)
        used += len(row) + 1
        last = n
    header = f"{name}: lines {offset}-{last} of " + (f"a {size / 1e6:.1f} MB file" if big else str(len(lines))) + note
    if last < base + len(lines) - 1:
        header += f". More below: read_file(path={name!r}, offset={last + 1})"
    return header + "\n" + "\n".join(out)


def make_fs_tools(workspace: Path | Workspace) -> list[Tool]:
    """Build the read-only file tools bound to one workspace."""
    ws = as_workspace(workspace)

    @tool(read_only=True, concurrency_safe=True, clearable=True)
    def list_dir(path: str = ".") -> str:
        """List the files and folders inside a workspace folder. Folders end with '/'.

        Args:
            path: Folder relative to the workspace root, e.g. "." or "recipes/".
        """
        target = ws.path(path)
        if not target.exists():
            raise FileNotFoundError(f"no folder named '{ws.display(target)}'.{ws.suggest(target)}")
        if target.is_file():
            raise NotADirectoryError(f"'{ws.display(target)}' is a file; use read_file to read it")
        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))  # folders first
        lines = [f"{p.name}  (link outside the workspace)" if ws.leads_outside(p)
                 else f"{p.name}/" if p.is_dir() else f"{p.name}  ({p.stat().st_size:,} bytes)" for p in entries]
        return "\n".join(lines) or "(empty folder)"

    @tool(read_only=True, concurrency_safe=True, content_kind="file", clearable=True)
    def read_file(path: str, offset: int = 1, limit: int | None = None) -> str:
        """Read a text file from the workspace. Lines come back numbered, like `cat -n`.

        Long files are returned in parts: the first line of the result says which lines you
        got and how to read the next part. To see a specific place, pass offset (and limit).
        The line numbers are for reference only; they are not part of the file.

        Args:
            path: File path relative to the workspace root, e.g. "notes.txt".
            offset: First line to return. 1 is the first line; negative counts from the end (-1 is the last line).
            limit: Maximum number of lines to return (300 in a small window, more in a big one).
        """
        return read_lines(ws, path, offset, limit)

    return [list_dir, read_file]
