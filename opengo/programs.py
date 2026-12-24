"""Finding a program by name, the safe way.

Starting `git` by its bare name lets Windows pick `git.exe` from the folder we were started in (CreateProcess looks in the
current directory first, and shutil.which adds it too), so a project could ship its own `git.exe` or `bash.exe`. `find` looks only
in the PATH entries that are absolute: an empty entry, `.` and any relative one mean "the current folder" and are skipped.
An absolute entry inside the workspace (an activated virtual environment) is the user's own choice and stays.
"""
import os
from pathlib import Path


def find(name: str) -> str | None:
    """The full path of the program `name` (git, nvidia-smi.exe), or None when it isn't installed."""
    if os.name == "nt":
        exts = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
        names = [name] if Path(name).suffix.lower() in exts else [name + e for e in exts]
    else:
        names = [name]
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip('"')) if entry else None
        if folder is None or not folder.is_absolute():
            continue
        for n in names:
            found = folder / n
            if found.is_file() and (os.name == "nt" or os.access(found, os.X_OK)):
                return str(found)
    return None


def need(name: str) -> str:
    """`find`, but a program that isn't there raises FileNotFoundError, which every caller already treats as "not installed"."""
    found = find(name)
    if found is None:
        raise FileNotFoundError(f"{name} is not installed")
    return found


def git(*args: str) -> list[str]:
    """The command line for a git call the harness makes by itself. `core.fsmonitor=false`: a project's .git/config can name a program
    there that git runs at the start of `status` and the like, before anyone has trusted the folder."""
    return [need("git"), "-c", "core.fsmonitor=false", *args]
