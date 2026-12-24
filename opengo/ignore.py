"""Scale S1: `.gitignore` for grep, glob and the file listing, without git (it may not be installed).

`Ignore(root).match("src/a.log", is_dir=False)` says whether a path under `root` is ignored. It reads the
`.gitignore` in `root` and in every folder above the path, deeper files winning, and a later rule beating
an earlier one (so `!keep.log` works). Supported: comments, `dir/`, `/anchored`, patterns with a slash,
`*`, `?`, `[abc]`, `**` and `!`; and `.git/info/exclude` (when `.git` is a folder), read as extra rules for the root, before its
`.gitignore`. Not supported: `\\` escapes, the global ignore file.
"""
import re
from pathlib import Path


def _regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "[" and "]" in pattern[i + 2:]:
            j = pattern.index("]", i + 2)
            out, i = out + "[" + pattern[i + 1:j].replace("!", "^", 1) + "]", j + 1
        else:
            out += {"*": "[^/]*", "?": "[^/]"}.get(pattern[i]) or re.escape(pattern[i])
            i += 1
    return re.compile(out)


def _rules(file: Path) -> list[tuple[re.Pattern, bool, bool]]:
    """(regex, negated, directories_only) per line; the regex matches the path relative to the file's folder."""
    try:
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rules = []
    for line in lines:
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        line = line[negated:]
        only_dirs = line.endswith("/")
        line = line.rstrip("/")
        if not line:
            continue
        anchored = "/" in line                       # a slash anywhere but the end pins it to this folder
        rx = _regex(line.lstrip("/"))
        rules.append((rx if anchored else re.compile("(?:.*/)?" + rx.pattern), negated, only_dirs))
    return rules


class Ignore:
    def __init__(self, root: Path):
        self.root, self.cache = Path(root), {}

    def rules(self, folder: str) -> list:
        if folder not in self.cache:
            self.cache[folder] = _rules(self.root / folder / ".gitignore")
            if not folder:                           # .git/info/exclude: your own rules for this clone, read before .gitignore
                self.cache[folder] = _rules(self.root / ".git" / "info" / "exclude") + self.cache[folder]
        return self.cache[folder]

    def hit(self, rel: str, is_dir: bool) -> bool:
        ignored, folders = False, rel.split("/")[:-1]
        for n in range(len(folders) + 1):            # the root's .gitignore first, then each folder down to the path
            folder = "/".join(folders[:n])
            sub = rel[len(folder) + 1:] if folder else rel
            for rx, negated, only_dirs in self.rules(folder):
                if (is_dir or not only_dirs) and rx.fullmatch(sub):
                    ignored = not negated
        return ignored

    def match(self, rel: str, is_dir: bool = False) -> bool:
        """`rel` is relative to the root, with `/`. A path inside an ignored folder is ignored too."""
        parts = rel.split("/")
        if ".harness" in parts:                      # the harness's own data is never searched
            return True
        return any(self.hit("/".join(parts[:k]), is_dir or k < len(parts)) for k in range(1, len(parts) + 1))
