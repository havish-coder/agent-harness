"""Scale S3: the offline HTML map of the code graph."""
import json
import re
import webbrowser

import pytest

from harness.commands import load_commands
from harness.graph.cli import main
from harness.graph.view import make_map, map_data

FILES = {
    "app/tokens.py": '"""Count tokens </script><b>x</b>."""\n\n\ndef estimate(text):\n    return len(text)\n',
    "app/main.py": "from app import tokens\n\n\ndef run():\n    return tokens.estimate('x')\n",
    "tests/test_main.py": "from app import main\n\n\ndef test_run():\n    main.run()\n",
    "web/a&b'c.js": "export function helper() {}\n",
}


OPENED = []                                                      # what the browser was asked to open


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(webbrowser, "open", OPENED.append)
    OPENED.clear()
    for rel, text in FILES.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def embedded(html):
    return json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1))


def test_map_has_files_and_edges_and_is_safe(repo):
    out = make_map(repo, open_browser=False)
    html = out.read_text(encoding="utf-8")
    assert out == repo / ".harness" / "graph" / "map.html" and OPENED == []
    data = embedded(html)                                          # still valid JSON after "</" was escaped
    files = {f["p"]: f for f in data["files"]}
    assert set(files) >= {"app/tokens.py", "app/main.py", "tests/test_main.py", "web/a&b'c.js"}
    assert files["app/main.py"]["imp"] == ["app/tokens.py"] and files["tests/test_main.py"]["t"] == 1 and files["app/main.py"]["t"] == 0
    assert files["app/tokens.py"]["doc"].startswith("Count tokens </script>")      # the hostile text survives as data ...
    assert "</script><b>" not in html and html.count("</script>") == 2             # ... but never as markup: only our own two closing tags
    assert data["links"] == 2 and data["symbols"] >= 3
    assert "http://" not in html and "https://" not in html and "<script src" not in html and "innerHTML" not in html
    assert "return tokens.estimate" not in html                                    # no file contents


def test_view_command_opens_unless_told_not_to(repo, capsys):
    assert main(["view", "--workspace", str(repo), "--no-open"]) == 0 and OPENED == []
    assert str(repo / ".harness" / "graph" / "map.html") in capsys.readouterr().out
    assert main(["view", "--workspace", str(repo)]) == 0 and len(OPENED) == 1 and OPENED[0].startswith("file:")


def test_graph_chat_command_returns_the_path(repo):
    class Session:
        ws = type("W", (), {"root": repo})
    command, args = load_commands(repo).parse("/graph")
    reply = command.run(Session, args)
    assert reply == f"map: {repo / '.harness' / 'graph' / 'map.html'}" and len(OPENED) == 1
    assert map_data(repo)["name"] == repo.name
