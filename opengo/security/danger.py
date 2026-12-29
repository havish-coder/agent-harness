"""ADR 0085: what no mode allows, and what a question about a command should say.

`disaster` names the commands that erase a computer: the root, a drive, the home folder, a disk. They are refused in every mode, `bypass`
included, whatever the rules say. It reads text, so it is a seat belt against a model's mistake and not a wall against an attack: a script
that does the same isn't seen. The sandbox is the wall. You can still run such a command yourself with `!`.

`places_outside` finds the paths of a command that lie outside the project, for the note beside the question.
"""
import os
import re
from pathlib import Path

from opengo.security.shell import NOT_FILES, Analysis, Part, analyze, part_writes

DELETERS = {"rm", "remove-item", "ri", "del", "erase", "rd", "rmdir"}
DISK_TOOLS = {"wipefs", "diskpart", "format-volume", "clear-disk", "initialize-disk", "remove-partition", "fdisk", "parted", "sgdisk"}
POWER = {"shutdown", "reboot", "poweroff", "halt", "stop-computer", "restart-computer"}
PATTERN_FIRST = {"sed", "awk", "gawk", "mawk", "grep", "egrep", "rg", "jq", "perl"}      # their first plain word is a script or a pattern, not a path
DEVICE = re.compile(r"^(?:/dev/(?:sd|hd|vd|xvd|nvme|disk|rdisk|mmcblk|mapper/)|[\\/]{2}[.?][\\/]physicaldrive)", re.I)
HOME_NAMES = {"~", "$home", "${home}", "$env:userprofile", "%userprofile%", "$env:homepath", "%homepath%"}
SYSTEM = {"/", "/home", "/users", "/root", "/etc", "/usr", "/bin", "/sbin", "/lib", "/var", "/boot", "/opt", "/system", "/library", "/applications", "c:/users", "c:/windows",
          "c:/program files", "c:/program files (x86)", "c:/programdata", "$env:systemdrive", "%systemdrive%", "$env:systemroot", "%systemroot%", "%windir%"}
FORK_BOMB = re.compile(r":\s*\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")
# The first folder of an absolute path that can only be a path: `/foo/d` in a sed script and `/api` in a grep pattern are not.
ROOTS = {"bin", "boot", "dev", "etc", "home", "lib", "media", "mnt", "opt", "proc", "root", "run", "sbin", "srv", "sys", "tmp", "usr", "var", "users", "applications",
         "library", "system", "volumes", "ucrt64", "mingw64", "mingw32", "clang64"}
VARIABLES = re.compile(r"^(?:\$\{?(?:HOME|USERPROFILE|APPDATA|LOCALAPPDATA|TEMP|TMP|TMPDIR|PROGRAMDATA|PROGRAMFILES)\b|\$env:\w+|%\w+%)", re.I)
WRITERS = {*DELETERS, "touch", "mkdir", "cp", "mv", "tee", "ln", "install", "rsync", "chmod", "chown", "truncate", "unlink", "shred", "copy", "move", "copy-item", "move-item",
           "new-item", "set-content", "add-content", "out-file", "mklink"}


def drive_path(word: str) -> str:
    """Git Bash's `/c/Users` as Windows writes it (`c:/Users`); anything else as it is, with forward slashes."""
    flat = word.replace("\\", "/")
    m = re.match(r"^/([A-Za-z])(?=/|$)", flat)
    return f"{m[1]}:{flat[2:] or '/'}" if m and (os.name == "nt" or m[1].isupper()) else flat


def is_everything(word: str) -> bool:
    """The root, a whole drive, the home folder, a system folder; with or without `/*` behind it."""
    flat = drive_path(word.strip("\"'")).casefold()
    flat = re.sub(r"(?:/+(?:\*+(?:\.\*)?|\.)?)+$", "", flat) or "/"
    home = str(Path.home()).replace("\\", "/").casefold().rstrip("/")
    return flat in HOME_NAMES | SYSTEM or bool(re.fullmatch(r"[a-z]:(?:\*(?:\.\*)?)?", flat)) or flat == home


def recursive(part: Part) -> bool:
    return any(a.casefold() in ("/s", "--recursive", "--no-preserve-root") or re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", a) and part.program == "rm"
               or re.fullmatch(r"-r(?:e(?:c\w*)?)?", a.casefold()) for a in part.words[1:])


def targets(part: Part) -> list[str]:
    return [w for w in part.words[1:] if not w.startswith("-") and not re.fullmatch(r"/[a-zA-Z]", w) or re.fullmatch(r"/[a-zA-Z]", w) and part.program == "rm"]


def inner(part: Part) -> Analysis | None:
    """The command another Windows shell is given: `cmd /c "rd /s /q C:\\"`, `powershell -Command "..."`."""
    if part.program == "cmd":
        i = next((n for n, w in enumerate(part.words) if re.fullmatch(r"/{1,2}[ckCK]", w)), None)
    elif part.program in ("powershell", "pwsh"):
        i = next((n for n, w in enumerate(part.words) if re.fullmatch(r"-c(?:o\w*)?", w, re.I)), 0)
    else:
        return None
    return None if i is None else analyze(" ".join(part.words[i + 1:]), "powershell")


def disaster(analysis: Analysis, depth: int = 0) -> str | None:
    """What this command would destroy, or None."""
    if FORK_BOMB.search(analysis.command):
        return "start programs without end until the computer hangs"
    if depth == 0 and analysis.dialect == "posix" and any(o.startswith("can't read") for o in analysis.opaque):      # `"C:\"` closes no quote in bash
        if why := disaster(analyze(analysis.command, "powershell"), 1):
            return why
    at_everything = False                               # a `cd /` before `rm -rf *`
    for part in analysis.parts:
        program, args = part.program, part.words[1:]
        if program in ("cd", "pushd", "set-location") and args:
            at_everything = is_everything(args[-1])
        if program in DELETERS and recursive(part):
            hit = next((t for t in targets(part) if is_everything(t) or at_everything and t in ("*", ".", "./", "./*", "*.*")), None)
            if hit:
                return f"erase everything in {hit}"
        if program == "find" and args and is_everything(args[0]) and ("-delete" in args or "rm" in args):
            return f"delete files all over {args[0]}"
        if program in DISK_TOOLS or program.startswith("mkfs") or program == "format" and any(re.fullmatch(r"[a-zA-Z]:\\?", a) for a in args):
            return f"format or repartition a disk ({program})"
        if program == "dd" and any(a.startswith("of=") and DEVICE.match(a[3:]) for a in args) or program == "shred" and any(DEVICE.match(a) for a in args) \
                or any(DEVICE.match(t) for t in part_writes(part)):
            return "overwrite a disk"
        if depth < 3 and (deeper := inner(part)) and (why := disaster(deeper, depth + 1)):
            return why
    return None


def risky_guess(analysis: Analysis) -> str | None:
    """What always asks, in every mode: a delete that becomes `rm -rf /` when a variable is empty, and switching the computer off."""
    for part in analysis.parts:
        if part.program in POWER:
            return f"it would shut down or restart the computer ({part.program})"
        if part.program in DELETERS and recursive(part):
            loose = next((t for t in targets(part) if re.fullmatch(r"\$\{?\w+\}?/+\*?", t)), None)
            if loose:
                return f"if the variable in {loose} is empty, this erases the whole disk"
        if (deeper := inner(part)) and (why := risky_guess(deeper)):
            return why
    return None


def places_outside(analysis: Analysis, inside) -> tuple[list[str], bool]:
    """(the paths outside the project this command names, whether it changes something there). `inside(path)` is the workspace's check."""
    found, changes, moved = [], False, False                       # moved: a `cd` went outside, so what follows happens there
    for part in analysis.parts:
        args = part.words[1:]
        if part.program in PATTERN_FIRST and (first_word := next((i for i, w in enumerate(args) if not w.startswith("-")), None)) is not None:
            args = args[:first_word] + args[first_word + 1:]
        words = [(w, part.program in WRITERS) for w in args] + [(t, op.lstrip("0123456789") != "<") for op, t in part.redirects]
        for word, writes in words:
            path = word.split("=", 1)[1] if word.startswith("-") and "=" in word else word
            flat = path.replace("\\", "/")
            if not flat or flat.casefold() in NOT_FILES or flat.startswith("/dev/fd") or "://" in flat:
                continue
            first = flat.lstrip("/").split("/", 1)[0].casefold()
            drive = bool(re.match(r"^[A-Za-z]:(?:/|$)", flat)) or bool(re.match(r"^/[A-Za-z]/", flat)) and os.name == "nt"
            if flat.startswith("~") or VARIABLES.match(path):
                out = True
            elif drive or flat == "/" or flat.startswith("/") and first in ROOTS or flat.startswith("..") and re.match(r"\.\.(?:/|$)", flat):
                out = not inside(drive_path(path))
            else:
                out = False
            if out and path not in found:
                found.append(path)
            changes |= out and writes
            moved |= out and part.program in ("cd", "pushd", "set-location")
        changes |= moved and (part.program in WRITERS or bool(part_writes(part)) or part.program in ("curl", "wget") and any(re.match(r"-[a-zA-Z]*[oO]", w) for w in part.words[1:]))
    return found, changes
