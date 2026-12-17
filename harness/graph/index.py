"""Scale S3: the code graph's index, a SQLite file in `.harness/graph/` that is updated, never rebuilt.

Four tables: `files` (what was seen, to tell what changed), `symbols` (every function, class and method with its lines),
`imports` (what each file imports, and which workspace file that is when we can tell) and `refs` (how often each name
is used in each file). `update` is incremental: it looks at every file's size and modification time (cheap), reads and
hashes only the ones that changed, parses only those whose content really changed, and forgets files that are gone.
All in one transaction, so a crash leaves the old index, not half of a new one. WAL mode lets a reader (the agent) and
a writer (`harness graph build`, or an MCP server) work at the same time.
"""
import hashlib
import sqlite3
from pathlib import Path

from harness.graph import other, py
from harness.tools.search import walk_files
from harness.workspace import Workspace

MAX_BYTES = 1_000_000          # bigger files (bundles, dumps) aren't indexed
SKIPPED = "binary"          # the `lang` of a file we only remember (binary or too big): no symbols, and queries don't list it
SNIFF = 8_192                  # a NUL in the first 8 KB means binary, like read_file
SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER, sha1 TEXT, lang TEXT);
CREATE TABLE IF NOT EXISTS symbols(path TEXT, qualname TEXT, kind TEXT, line INTEGER, end_line INTEGER, signature TEXT, doc TEXT);
CREATE TABLE IF NOT EXISTS imports(path TEXT, module TEXT, resolved TEXT);
CREATE TABLE IF NOT EXISTS refs(path TEXT, name TEXT, count INTEGER);
CREATE INDEX IF NOT EXISTS symbols_path ON symbols(path);
CREATE INDEX IF NOT EXISTS imports_path ON imports(path);
CREATE INDEX IF NOT EXISTS imports_resolved ON imports(resolved);
CREATE INDEX IF NOT EXISTS refs_name ON refs(name);
CREATE INDEX IF NOT EXISTS refs_path ON refs(path);
"""


def connect(root: Path) -> sqlite3.Connection:
    folder = Path(root) / ".harness" / "graph"
    if any(Workspace(root).leads_outside(p) for p in (folder.parent, folder)):       # a link that leads out of the workspace: nothing is written there
        raise ValueError(f"{folder} leads outside the workspace, so there is no code graph here. Remove the link if it isn't yours.")
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_text("*\n", encoding="utf-8")   # scale S5: generated data stays out of the project's git status
    con = sqlite3.connect(folder / "index.sqlite", timeout=10)     # waits up to 10 s for another writer (busy_timeout)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def language(rel: str) -> str:
    return "py" if rel.endswith(".py") else other.EXT.get(Path(rel).suffix.lower(), "")


def too_broad(root: Path) -> bool:
    """The home folder or a drive root: too much to walk on every question (scale S5)."""
    root = Path(root).resolve()
    return root == Path.home().resolve() or root == Path(root.anchor)


def update(root: Path) -> dict:
    """Bring the index up to date with the files under `root`. Returns counts: files, parsed, removed, symbols.
    When another process is already refreshing it (scale S5), does nothing and returns {"skipped": True}: the old index is still good
    to query. Raises ValueError for the home folder or a drive root, before anything is created there."""
    root = Path(root).resolve()
    if too_broad(root):
        raise ValueError(f"{root} is the home folder or a drive root: too big to index. Start in a project folder.")
    ws = Workspace(root)
    con = connect(root)
    try:
        con.execute("PRAGMA busy_timeout=0")                    # not the 10 s of `connect`: the loser of a race leaves at once
        try:
            con.execute("BEGIN IMMEDIATE")                      # the write lock, taken before the walk, not half way through it
        except sqlite3.OperationalError as e:
            if "locked" not in str(e):
                raise
            return {"skipped": True}
        with con:
            known = {r[0]: r[1:] for r in con.execute("SELECT path, mtime, size, sha1 FROM files")}
            seen, parsed = set(), set()
            for p in walk_files(root, ws):                      # the same walk as grep: .gitignore'd folders are never entered
                rel = p.relative_to(root).as_posix()
                try:
                    st = p.stat()
                    old = known.get(rel)
                    if old and old[0] == st.st_mtime_ns and old[1] == st.st_size:
                        seen.add(rel)                           # same size and time: not even read (skipped files too)
                        continue
                    data = b"" if st.st_size > MAX_BYTES else p.read_bytes()
                except OSError:
                    continue
                seen.add(rel)
                if st.st_size > MAX_BYTES or b"\0" in data[:SNIFF]:   # remembered as "binary" (too big counts too), so the next refresh skips it
                    forget(con, rel)
                    con.execute("INSERT INTO files VALUES(?,?,?,'',?)", (rel, st.st_mtime_ns, st.st_size, SKIPPED))
                    continue
                sha = hashlib.sha1(data).hexdigest()
                if old and old[2] == sha:                       # touched, not changed
                    con.execute("UPDATE files SET mtime=?, size=? WHERE path=?", (st.st_mtime_ns, st.st_size, rel))
                    continue
                lang = language(rel)
                text = data.decode("utf-8", errors="replace")
                symbols, imports, refs = py.parse(text) if lang == "py" else other.parse(text, lang) if lang else ([], [], {})
                forget(con, rel)
                con.execute("INSERT INTO files VALUES(?,?,?,?,?)", (rel, st.st_mtime_ns, st.st_size, sha, lang))
                con.executemany("INSERT INTO symbols VALUES(?,?,?,?,?,?,?)", [(rel, *s) for s in symbols])
                con.executemany("INSERT INTO imports VALUES(?,?,NULL)", [(rel, m) for m in dict.fromkeys(imports)])
                con.executemany("INSERT INTO refs VALUES(?,?,?)", [(rel, k, v) for k, v in refs.items()])
                parsed.add(rel)
            gone = set(known) - seen
            for rel in gone:
                forget(con, rel)
            # A new or deleted file can change what an old import points at; a plain edit only changes that file's own imports.
            resolve_imports(con, seen, None if gone or any(r not in known for r in parsed) else parsed)
            symbols_total = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    finally:
        con.close()
    return {"files": len(seen), "parsed": len(parsed), "removed": len(gone), "symbols": symbols_total}


def forget(con: sqlite3.Connection, rel: str) -> None:
    for table in ("files", "symbols", "imports", "refs"):
        con.execute(f"DELETE FROM {table} WHERE path=?", (rel,))


def resolve_imports(con: sqlite3.Connection, files: set[str], only: set[str] | None) -> None:
    """Fill `imports.resolved` for every import (or just those of the files in `only`)."""
    langs = dict(con.execute("SELECT path, lang FROM files"))
    ends = other.tails({f for f in files if langs.get(f) not in ("py", "", None)})   # only other-language files can be named by an end of a path
    rows = []
    for path, module in con.execute("SELECT DISTINCT path, module FROM imports").fetchall():
        if only is not None and path not in only:
            continue
        lang = langs.get(path, "")
        found = py.resolve(path, module, files) if lang == "py" else other.resolve(path, module, files, ends) if lang else None
        rows.append((found if found != path else None, path, module))
    con.executemany("UPDATE imports SET resolved=? WHERE path=? AND module=?", rows)
