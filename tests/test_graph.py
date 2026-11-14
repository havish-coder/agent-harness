"""Scale S3: the code graph. A small repository in a temp folder, indexed, queried, and asked about over MCP."""
import os
import sqlite3
import sys

import pytest

from harness.context.tokens import estimate_tokens
from harness.graph import query
from harness.graph.index import connect, update
from harness.graph.py import parse
from harness.mcp import connect as mcp_connect
from harness.mcp import make_tools
from harness.tools import default_tools
from harness.workspace import Workspace

FILES = {
    ".gitignore": "secret/\n*.log\n",
    "secret/keys.py": "def leaked_key():\n    pass\n",
    "debug.log": "def not_code():\n",
    "app/__init__.py": "",
    "app/tokens.py": '"""Estimate how many tokens a text uses."""\n\n\ndef estimate_tokens(text):\n    """Guess the token count."""\n'
                     "    return len(text) // 4\n\n\nclass Counter:\n    def add(self, n):\n        return n\n",
    "app/cache.py": '"""Remember estimates so the same text is not counted twice."""\nfrom app.tokens import estimate_tokens\n\n\n'
                    "def cached_estimate(text):\n    return estimate_tokens(text)\n",
    "app/main.py": "from . import cache\nfrom app import tokens\n\n\ndef run():\n    return cache.cached_estimate('x') + tokens.Counter().add(1)\n",
    "app/broken.py": "import os\n\ndef half_done(x:\n    return x\n\nclass Thing:\n    def go(self):\n        pass\n",
    "web/util.js": "export function helper() {\n  return 1\n}\n",
    "web/page.js": "import { helper } from './util.js'\n\nexport function render(a) {\n  return helper()\n}\n",
}


@pytest.fixture
def repo(tmp_path):
    for rel, text in FILES.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def sql(root, statement, *args):
    con = connect(root)
    try:
        return con.execute(statement, args).fetchall()
    finally:
        con.close()


def paths(root):
    return {r[0] for r in sql(root, "SELECT path FROM files")}


def ask(root, function, *args):
    con = connect(root)
    try:
        return function(con, *args)
    finally:
        con.close()


# --- the index -------------------------------------------------------------------------------------------------------------------

def test_the_index_has_every_file_but_the_ignored_ones(repo):
    stats = update(repo)
    assert paths(repo) == {".gitignore", "app/__init__.py", "app/tokens.py", "app/cache.py", "app/main.py", "app/broken.py",
                           "web/util.js", "web/page.js"}
    assert stats["files"] == 8 and stats["parsed"] == 8 and stats["removed"] == 0 and stats["symbols"] > 8
    assert not sql(repo, "SELECT * FROM symbols WHERE path LIKE 'secret/%'")


def test_a_second_update_reads_nothing_and_an_edit_reads_one_file(repo):
    update(repo)
    assert update(repo)["parsed"] == 0
    (repo / "app/cache.py").write_text(FILES["app/cache.py"] + "\n\ndef clear():\n    pass\n", encoding="utf-8")
    assert update(repo)["parsed"] == 1
    assert sql(repo, "SELECT line FROM symbols WHERE qualname='clear'")


def test_a_touched_file_with_the_same_content_is_not_parsed_again(repo):
    update(repo)
    os.utime(repo / "app/tokens.py", (1, 1))
    assert update(repo)["parsed"] == 0
    assert sql(repo, "SELECT mtime FROM files WHERE path='app/tokens.py'")[0][0] == 1_000_000_000


def test_a_deleted_file_loses_all_its_rows(repo):
    update(repo)
    (repo / "app/cache.py").unlink()
    assert update(repo)["removed"] == 1
    for table in ("files", "symbols", "imports", "refs"):
        assert not sql(repo, f"SELECT * FROM {table} WHERE path='app/cache.py'")
    assert sql(repo, "SELECT resolved FROM imports WHERE path='app/main.py' AND module='.cache'")[0][0] is None


def test_binary_and_big_files_are_recorded_so_they_are_not_read_again(repo, monkeypatch):
    (repo / "blob.bin").write_bytes(b"\0\1\2" * 100)
    update(repo)
    assert sql(repo, "SELECT lang FROM files WHERE path='blob.bin'") == [("binary",)]
    assert not sql(repo, "SELECT * FROM symbols WHERE path='blob.bin'")
    reads = []
    real = type(repo).read_bytes
    monkeypatch.setattr(type(repo), "read_bytes", lambda self: reads.append(self.name) or real(self))
    update(repo)
    assert "blob.bin" not in reads


def test_big_and_binary_files_are_skipped(repo):
    (repo / "blob.bin").write_bytes(b"\0\1\2" * 100)
    (repo / "big.py").write_text("x = 1\n" * 200_000, encoding="utf-8")
    update(repo)
    assert sql(repo, "SELECT lang FROM files WHERE path='big.py'") == [("binary",)] and not sql(repo, "SELECT * FROM symbols WHERE path IN ('blob.bin', 'big.py')")


def test_imports_are_resolved_to_workspace_files(repo):
    update(repo)
    got = {(p, m): r for p, m, r in sql(repo, "SELECT path, module, resolved FROM imports")}
    assert got[("app/cache.py", "app.tokens")] == "app/tokens.py"
    assert got[("app/main.py", ".cache")] == "app/cache.py"             # a relative import
    assert got[("app/main.py", "app.tokens")] == "app/tokens.py"
    assert got[("app/broken.py", "os")] is None                         # not in the workspace
    assert got[("web/page.js", "./util.js")] == "web/util.js"


def test_python_symbols_carry_lines_signature_and_first_doc_line():
    symbols, imports, refs = parse(FILES["app/tokens.py"])
    by_name = {s[0]: s for s in symbols}
    assert by_name["estimate_tokens"][1:] == ("function", 4, 6, "def estimate_tokens(text)", "Guess the token count.")
    assert by_name["Counter.add"][1] == "method" and by_name["Counter"][1:4] == ("class", 9, 11)
    assert by_name["<module>"][5] == "Estimate how many tokens a text uses." and imports == [] and refs["len"] == 1


def test_a_file_with_a_syntax_error_still_gets_its_symbols(repo):
    update(repo)
    got = {q: (kind, line) for q, kind, line in sql(repo, "SELECT qualname, kind, line FROM symbols WHERE path='app/broken.py'")}
    assert got == {"half_done": ("function", 3), "Thing": ("class", 6), "Thing.go": ("method", 7)}
    assert sql(repo, "SELECT module FROM imports WHERE path='app/broken.py'") == [("os",)]


def test_other_languages_get_regex_symbols(repo):
    update(repo)
    got = {q: (kind, line, end) for q, kind, line, end in sql(repo, "SELECT qualname, kind, line, end_line FROM symbols WHERE path='web/page.js'")}
    assert got == {"render": ("function", 3, 5)}


def test_the_index_is_a_wal_database_under_the_workspace(repo):
    update(repo)
    assert (repo / ".harness/graph/index.sqlite").is_file()
    con = sqlite3.connect(repo / ".harness/graph/index.sqlite")
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    con.close()


# --- the questions ---------------------------------------------------------------------------------------------------------------

def test_find_symbol_lists_exact_matches_before_partial_ones(repo):
    update(repo)
    lines = ask(repo, query.find_symbol, "estimate_tokens").splitlines()
    assert lines[0] == "app/tokens.py:4  function  def estimate_tokens(text)"
    assert "app/cache.py:5  function  def cached_estimate(text)" not in lines       # "estimate_tokens" is not inside "cached_estimate"
    partial = ask(repo, query.find_symbol, "estimate").splitlines()
    assert partial[0].startswith("app/cache.py:5") and any("estimate_tokens" in line for line in partial)
    assert ask(repo, query.find_symbol, "Counter.add").startswith("app/tokens.py:10")
    assert "no symbol" in ask(repo, query.find_symbol, "nothing_like_this")


def test_read_symbol_returns_only_that_definition_numbered(repo):
    update(repo)
    ws = Workspace(repo)
    text = ask(repo, query.read_symbol, ws, "estimate_tokens")
    assert text.splitlines()[0].startswith("app/tokens.py: lines 4-6")
    assert text.splitlines()[1:] == ['     4\tdef estimate_tokens(text):', '     5\t    """Guess the token count."""',
                                     '     6\t    return len(text) // 4']
    assert "Counter" not in text


def test_read_symbol_stays_inside_the_workspace(repo):
    update(repo)
    con = connect(repo)
    con.execute("INSERT INTO symbols VALUES('../outside.py', 'evil', 'function', 1, 1, 'def evil()', '')")
    con.commit()
    con.close()
    with pytest.raises(Exception, match="outside the workspace"):
        ask(repo, query.read_symbol, Workspace(repo), "evil")


def test_related_shows_imports_importers_and_users(repo):
    update(repo)
    text = ask(repo, query.related, "app\\tokens.py")                  # a backslash path is understood
    assert "imports: (nothing in the workspace)" in text
    assert "imported by: app/cache.py, app/main.py" in text
    assert "app/cache.py" in text.split("uses its names:")[1]
    assert "imports: app/tokens.py" in ask(repo, query.related, "./app/cache.py")
    assert "isn't in the index" in ask(repo, query.related, "nope.py")


def test_repo_map_ranks_by_use_and_stays_within_the_budget(repo):
    update(repo)
    full = ask(repo, query.repo_map, 1500)
    assert full.splitlines()[0].startswith("app/tokens.py  (used by 2 files)")
    assert "  def estimate_tokens(text)" in full and "Counter.add" not in full       # top-level symbols only
    small = ask(repo, query.repo_map, 40)
    assert estimate_tokens(small) <= 40 + 40 and "more files" in small           # the notice about what was left out is extra
    assert full.count("\n") > small.count("\n")


def test_context_for_ranks_the_right_file_first_with_line_ranges(repo):
    update(repo)
    text = ask(repo, query.context_for, "where are tokens estimated")
    first = text.splitlines()
    assert first[0].startswith("app/tokens.py  - ") and "name: estimat, token" in first[0]
    assert "  4-6 estimate_tokens" in first
    assert ask(repo, query.context_for, "render the page").splitlines()[0].startswith("web/page.js")


def test_context_for_puts_source_before_tests_unless_asked_for_tests(repo):
    (repo / "tests").mkdir()
    (repo / "tests/test_tokens.py").write_text("def test_estimate_tokens_counts_tokens():\n    pass\n", encoding="utf-8")
    update(repo)
    assert ask(repo, query.context_for, "estimate tokens").splitlines()[0].startswith("app/tokens.py")
    assert ask(repo, query.context_for, "test estimate tokens").splitlines()[0].startswith("tests/test_tokens.py")


def test_a_question_in_plain_words_finds_the_file_not_the_ones_with_the_common_words(repo):
    for i in range(4):                                  # distractors: names and docs made of the question's common words
        (repo / f"app/misc{i}.py").write_text(
            f'def where_is_the_count_{i}(it):\n    """Where is the count of the thing that it is."""\n', encoding="utf-8")
    update(repo)
    text = ask(repo, query.context_for, "where is the token count estimated")
    assert text.splitlines()[0].startswith("app/tokens.py")
    assert "the" not in text.splitlines()[0].split("name:")[1] and "estimat" in text.splitlines()[0]


def test_context_for_adds_the_files_its_best_hits_import(repo):
    update(repo)
    text = ask(repo, query.context_for, "cached estimate")
    lines = text.splitlines()
    assert lines[0].startswith("app/cache.py")
    assert any(line.startswith("app/tokens.py") and "imported by: app/cache.py" in line for line in lines)


def test_context_for_with_no_match_or_no_words(repo):
    update(repo)
    assert "nothing in the index matches" in ask(repo, query.context_for, "zebra giraffe")
    assert "give a few words" in ask(repo, query.context_for, "?!")


# --- the tools -------------------------------------------------------------------------------------------------------------------

def test_the_tools_exist_only_when_asked_for(repo):
    names = {"context_for", "find_symbol", "read_symbol", "related", "repo_map"}
    on = {t.name: t for t in default_tools(Workspace(repo), graph=True)}
    assert names <= set(on) and not names & {t.name for t in default_tools(Workspace(repo))}
    assert all(on[n].read_only and on[n].concurrency_safe and on[n].clearable for n in names)
    assert {n for n in names if on[n].deferrable} == {"read_symbol", "related", "repo_map"}


def test_a_tool_refreshes_the_index_for_a_file_made_after_the_last_question(repo):
    tools = {t.name: t for t in default_tools(Workspace(repo), graph=True)}
    assert "no symbol" in tools["find_symbol"].fn("late_arrival")                      # builds the index
    (repo / "late.py").write_text("def late_arrival():\n    pass\n", encoding="utf-8")
    assert "no symbol" in tools["find_symbol"].fn("late_arrival")                      # within two seconds: not refreshed yet
    import harness.graph.tools as graph_tools
    graph_tools.REFRESH_SECONDS = -1
    try:
        assert "late.py:1" in tools["find_symbol"].fn("late_arrival")
    finally:
        graph_tools.REFRESH_SECONDS = 2


def test_the_session_offers_the_tools_and_the_prompt_sentence_only_with_the_setting(tmp_path, monkeypatch):
    from harness.session import GRAPH_RULE
    from tests.test_toolsearch import make_session, names
    on = make_session(tmp_path / "a", monkeypatch, graph=True, tool_search="off")
    off = make_session(tmp_path / "b", monkeypatch, graph=False, tool_search="off")
    assert {"context_for", "find_symbol"} <= set(names(on)) and GRAPH_RULE in on.agent.messages[0].content
    assert not {"context_for", "find_symbol"} & set(names(off)) and GRAPH_RULE not in off.agent.messages[0].content


# --- MCP -------------------------------------------------------------------------------------------------------------------------

def test_the_graph_server_answers_a_real_mcp_client(repo):
    spec = {"command": sys.executable, "args": ["-m", "harness.cli", "graph", "serve", "--workspace", str(repo)]}
    server = mcp_connect("graph", spec, repo, repo / "logs")
    try:
        assert {t["name"] for t in server.tools} == {"context_for", "find_symbol", "read_symbol", "related", "repo_map"}
        assert server.info["protocolVersion"] == "2025-06-18"
        tools = {t.name: t for t in make_tools(server)}
        answer = tools["mcp__graph__context_for"].fn(task="where are tokens estimated")
        assert answer.startswith("app/tokens.py  - ") and "4-6 estimate_tokens" in answer
        assert "Unknown tool: nope" in server.call("nope", {})
        assert "TypeError" in server.call("find_symbol", {"wrong": 1})
    finally:
        server.close()


def test_a_test_file_that_mentions_the_concept_more_still_ranks_below_the_source(repo):
    (repo / "app/permissions.py").write_text('def approve_call(call):\n    """Approve or refuse a call."""\n', encoding="utf-8")
    for name in ("tests/test_perm.py", "app/perm_test.py", "conftest.py"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text("".join(f'def approve_call_{i}():\n    """Approve a call, approve it again."""\n' for i in range(5)), encoding="utf-8")
    update(repo)
    lines = ask(repo, query.context_for, "where is a call approved").splitlines()
    assert lines[0].startswith("app/permissions.py")
    assert ask(repo, query.context_for, "test approve call").splitlines()[0].split("  ")[0] in ("tests/test_perm.py", "app/perm_test.py", "conftest.py")


def test_a_rare_word_beats_a_common_one_that_piles_up_in_a_big_file(repo):
    for i in range(6):                                  # "call" is everywhere, "approve" is in one place
        (repo / f"app/c{i}.py").write_text("".join(f"def call_{j}():\n    '''Make a call.'''\n" for j in range(8)), encoding="utf-8")
    (repo / "app/gate.py").write_text('def approve(x):\n    """Let it through."""\n', encoding="utf-8")
    update(repo)
    assert ask(repo, query.context_for, "approve call").splitlines()[0].startswith("app/gate.py")
