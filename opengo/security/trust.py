"""Lesson 31: which folders the user trusts.

Opening a repository you cloned is not the same as opening your own project: its files, including
the ones the agent will read, were written by its author. `/trust` records that you vouch for a
folder. The list lives in the *user's* config folder, never in the project, so a repository can't
declare itself trusted. In a folder that isn't trusted, file text and command output count as
untrusted content (opengo/security/taint.py).
"""
import json
import os
from pathlib import Path

FILE = "trusted-folders.json"
PROJECT_FILES = (".git", "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml", "CMakeLists.txt", ".env")
CATCH_ALLS = {"desktop", "documents", "downloads"}


def projects_in(folder: Path) -> list[str]:
    """The projects side by side in this folder, when it is a place that holds projects and not one of them; else []. The agent reads everything
    in the folder it starts in without asking, so `C:\\Desktop` gives it all of them."""
    folder = Path(folder)
    try:
        if any((folder / name).exists() for name in PROJECT_FILES):
            return []
        kids = sorted(d for d in folder.iterdir() if d.is_dir() and not d.name.startswith("."))[:200]
        found = [d.name for d in kids if any((d / name).exists() for name in PROJECT_FILES)]
    except OSError:
        return []
    return found if len(found) >= (1 if folder.name.casefold() in CATCH_ALLS else 3) else []


def key(folder: Path) -> str:
    resolved = str(Path(folder).resolve())
    return resolved.casefold() if os.name == "nt" else resolved


def _read(user_dir: Path) -> dict:
    from opengo.config import read_json  # config imports this module: looked up when called
    return read_json(Path(user_dir) / FILE) or {}


def _load(user_dir: Path, name: str = "folders") -> list[str]:
    """The saved list. A damaged or locked file raises (a ConfigError), so a write never replaces it; the readers below catch it."""
    folders = _read(user_dir).get(name, [])
    return [k for k in folders if isinstance(k, str)] if isinstance(folders, list) else []


def _closed(user_dir: Path, name: str = "folders") -> list[str]:
    from opengo.config import ConfigError
    try:
        return _load(user_dir, name)
    except ConfigError:                            # fail closed: nothing is trusted, nothing is answered (status() says why)
        return []


def status(user_dir: Path) -> str:
    """"" when the file is fine or missing, else the problem, for the start-up warnings."""
    from opengo.config import ConfigError
    try:
        _read(user_dir)
    except ConfigError as e:
        return f"{e}: no folder counts as trusted until it is fixed"
    return ""


def is_trusted(folder: Path, user_dir: Path) -> bool:
    """True when this folder, or a folder above it, was trusted."""
    here = key(folder)
    return any(here == t or here.startswith(t.rstrip("\\/") + os.sep) for t in _closed(user_dir))


def is_answered(folder: Path, user_dir: Path) -> bool:
    """True when the user said "not mine" for exactly this folder: it isn't asked about again. A file without the list means none."""
    return key(folder) in _closed(user_dir, "untrusted")


def set_trusted(folder: Path, user_dir: Path, trusted: bool) -> None:
    """Both answers are remembered: `folders` are yours, `untrusted` were answered "no" (so the start-up question isn't repeated)."""
    me = key(folder)
    folders = [t for t in _load(user_dir) if t != me] + ([me] if trusted else [])
    untrusted = [t for t in _load(user_dir, "untrusted") if t != me] + ([] if trusted else [me])
    from opengo.config import atomic_write
    data = {"folders": sorted(folders), "untrusted": sorted(untrusted)}
    atomic_write(Path(user_dir) / FILE, json.dumps(data, indent=2) + "\n")
