"""Scale S1: .gitignore rules for grep and glob, with no git involved."""
import pytest

from harness.ignore import Ignore
from harness.tools.search import make_search_tools
from harness.workspace import Workspace


def make(tmp_path, files):
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return Ignore(tmp_path)


@pytest.mark.parametrize("rules, rel, is_dir, expected", [
    ("# note\n\n*.log", "a/b.log", False, True),               # comments and blanks skipped; no slash = any depth
    ("*.log", "a/b.txt", False, False),
    ("build/", "build", True, True),                           # trailing slash: folders only
    ("build/", "build", False, False),
    ("build/", "build/out.txt", False, True),                  # inside an ignored folder
    ("/todo.txt", "todo.txt", False, True),                    # anchored to the .gitignore's folder
    ("/todo.txt", "sub/todo.txt", False, False),
    ("docs/*.md", "docs/a.md", False, True),                   # a slash anchors it too
    ("docs/*.md", "x/docs/a.md", False, False),
    ("docs/*.md", "docs/deep/a.md", False, False),             # * doesn't cross folders
    ("a/**/z.txt", "a/z.txt", False, True),                    # ** matches zero or more folders
    ("a/**/z.txt", "a/b/c/z.txt", False, True),
    ("**/cache", "x/y/cache", True, True),
    ("*.log\n!keep.log", "keep.log", False, False),            # negation, later rule wins
    ("*.log\n!keep.log", "other.log", False, True),
    ("*.py[co]", "m.pyc", False, True),
    ("", ".harness/state.json", False, True),                  # always
])
def test_root_rules(tmp_path, rules, rel, is_dir, expected):
    assert make(tmp_path, {".gitignore": rules}).match(rel, is_dir) is expected


def test_a_nested_gitignore_applies_to_its_own_subtree(tmp_path):
    ign = make(tmp_path, {"sub/.gitignore": "*.tmp\n/only-here.txt"})
    assert ign.match("sub/a.tmp") and ign.match("sub/deep/a.tmp") and ign.match("sub/only-here.txt")
    assert not ign.match("a.tmp") and not ign.match("sub/deep/only-here.txt")


def test_grep_and_glob_skip_ignored_files(tmp_path):
    make(tmp_path, {".gitignore": "*.log\ndist/\n", "app.py": "TODO a\n", "run.log": "TODO b\n",
                    "dist/bundle.js": "TODO c\n", "src/.gitignore": "gen.py\n", "src/gen.py": "TODO d\n",
                    "src/real.py": "TODO e\n"})
    glob, grep = make_search_tools(Workspace(tmp_path))
    found = grep.fn("TODO", output="files")
    assert "app.py" in found and "real.py" in found
    assert "run.log" not in found and "bundle.js" not in found and "gen.py" not in found
    assert "run.log" not in glob.fn("**/*") and "gen.py" not in glob.fn("*.py")


def test_the_workspace_listing_honours_gitignore(tmp_path):
    from harness.tools.fs import workspace_snapshot
    make(tmp_path, {".gitignore": "*.log\ndist/\n", "a.py": "", "run.log": "", "dist/b.js": ""})
    snap = workspace_snapshot(tmp_path)
    assert "a.py" in snap and "run.log" not in snap and "dist" not in snap


def test_git_info_exclude_is_read_as_root_rules(tmp_path):
    ig = make(tmp_path, {".git/info/exclude": "# mine\ncode-x/\n", ".gitignore": "*.log\n"})
    assert ig.match("code-x", True) and ig.match("code-x/a.py") and ig.match("a.log") and not ig.match("src/a.py")
    assert not make(tmp_path / "other", {"x.txt": ""}).match("code-x/a.py")           # no .git folder: nothing extra
