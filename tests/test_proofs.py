"""Stage D: the harness runs the proof of each step itself (harness/proofs.py), with the real programs the model wrote and a reference one."""
import shutil
import socket
from pathlib import Path

import pytest

from harness.plan import proven_steps
from harness.proofs import Bench, Declined, judge, parse_proof
from harness.security.taint import Taint
from harness.workspace import Workspace

HERE = Path(__file__).parent
REFERENCE = HERE / "fixtures" / "minigit_reference.py"
ATTEMPTS = HERE.parent / "workspace" / "mini-github-attempts"
FILES = ["minigit.py"]

# What a person would write for the minigit request: a command and what it must show.
STEPS = [("python minigit.py init", "creates .minigit/HEAD"),
         ("python minigit.py hash-object -w file.txt", "prints an id"),
         ("python minigit.py add a.txt b.txt", "creates .minigit/index"),
         ("python minigit.py commit -m first", "prints an id"),
         ("python minigit.py log", "prints first"),
         ("python minigit.py branch dev", "creates .minigit/refs/heads/dev"),
         ("python minigit.py checkout dev", "nothing we can check"),
         ("python minigit.py push remote", "creates remote/.minigit/refs/heads/main"),
         ("python minigit.py serve {port}", "page shows first")]


def project(tmp_path, program):
    root = tmp_path / "proj"
    root.mkdir()
    shutil.copy(program, root / "minigit.py")
    return Workspace(root)


def run_steps(ws, steps=STEPS):
    with Bench(ws, FILES) as bench:
        return [bench.check(parse_proof("minigit.py", cmd, expected, FILES)).verdict for cmd, expected in steps]


# --- the command form: python FILE.py ARG..., chained with && ---------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "python minigit.py init", "python3 minigit.py commit -m 'first commit'", 'python minigit.py commit -m "a b"',
    "python minigit.py init && python minigit.py add a.txt b.txt", "python minigit.py push remote/x", "python minigit.py add ./a.txt",
    "python minigit.py add --path=dir/a.txt", "python minigit.py commit -m 'a#3'",
])
def test_the_allowed_forms(command):
    assert parse_proof("minigit.py", command, "prints x", FILES) is not None


@pytest.mark.parametrize("command", [
    "python other.py init", "python -c 'print(1)'", "python minigit.py a | head -1", "python minigit.py a || true", "python minigit.py a ; ls", "python minigit.py a & ls",
    "python minigit.py a > out.txt", "python minigit.py a < a.txt", "python minigit.py $HOME", "python minigit.py `ls`", "python minigit.py $(ls)", "ls",
    "python minigit.py /etc/passwd", "python minigit.py ../a.txt", "python minigit.py ~", "python minigit.py c:x", "python minigit.py a:b",
    "env A=1 python minigit.py a", "./python minigit.py a", "python minigit.py 'a | b'", "python minigit.py a &&", "&& python minigit.py a", "python minigit.py a\npython minigit.py b",
    "for f in a; do python minigit.py $f; done", "python minigit.py \"unbalanced", "", "python ../minigit.py a", "python /minigit.py a",
    "python minigit.py init #c && rm x", "python minigit.py commit -m 'fix #3' #c && rm x", "python minigit.py -o/etc/x", "python minigit.py --out=/etc/x", "python minigit.py --out=\\\\host\\x",
])
def test_everything_else_has_no_harness_proof(command):
    assert parse_proof("minigit.py", command, "prints x", FILES) is None


def test_the_file_must_be_one_of_the_plans():
    assert parse_proof("-cx.py", "python -cx.py init", "prints x", ["-cx.py"]) is None                       # python would take it for an option
    assert parse_proof("minigit.py", "python store/db.py init", "prints x", ["store/db.py"]) is not None
    assert parse_proof("minigit.py", "python store.py init", "prints x", ["store/db.py"]) is None


@pytest.mark.parametrize("expected, kind, text", [
    ("prints an id", "id", ""), ("prints hello world", "prints", "hello world"), ('prints "hello"', "prints", "hello"), ("PRINTS `x`", "prints", "x"),
    ("creates .minigit/HEAD", "creates", ".minigit/HEAD"),
    ("it works", "", ""), ("", "", ""), ("prints", "", ""), ("creates ../x", "", ""), ("creates /etc/x", "", ""),
    ("prints init", "", ""),                                        # the text is in the command: it would pass for any program that echoes its arguments
])
def test_what_is_expected(expected, kind, text):
    p = parse_proof("minigit.py", "python minigit.py init", expected, FILES)
    assert (p.kind, p.text) == (kind, text)


def test_a_page_proof_needs_a_port_to_replace():
    assert parse_proof("minigit.py", "python minigit.py serve 8000", "page shows x", FILES) is not None
    assert parse_proof("minigit.py", "python minigit.py serve {port}", "page shows x", FILES) is not None
    assert parse_proof("minigit.py", "python minigit.py serve", "page shows x", FILES) is None                # nothing to put a port in: it would only hang
    assert parse_proof("minigit.py", "python minigit.py serve 8000 9000", "page shows x", FILES) is None
    assert parse_proof("minigit.py", "python minigit.py serve {port}", "prints x", FILES) is None             # a placeholder is for a page only
    assert parse_proof("minigit.py", "python minigit.py serve 8000", "prints x", FILES).port == ""            # a number is only a port for a page


def test_the_fourth_column_is_what_to_expect_and_a_pipe_in_the_command_still_works():
    got = proven_steps("minigit.py | add init | python minigit.py init | creates .minigit/HEAD\n"
                       "minigit.py | add log | python minigit.py log | head -1\n"
                       "minigit.py | add x | python minigit.py x | it should work\n"
                       "minigit.py | add y | python minigit.py y")
    assert got[0][1] == "File: minigit.py\nAdd: add init\nProve it with: python minigit.py init\nExpect: creates .minigit/HEAD"
    assert got[1][1].endswith("Prove it with: python minigit.py log | head -1") and "Expect" not in got[1][1]        # not an expectation: part of the command
    assert got[2][1].endswith("python minigit.py x | it should work") and got[3][1].endswith("python minigit.py y")


def test_a_long_step_keeps_its_proof_and_cuts_the_description():
    got = proven_steps("minigit.py | " + "add a lot. " * 200 + "| python minigit.py init | prints an id")
    assert len(got[0][1]) <= 1_600 and got[0][1].endswith("Prove it with: python minigit.py init\nExpect: prints an id")


# --- verdicts, on what programs really print -------------------------------------------------------------------------------------

def proof(command="python minigit.py hash-object -w file.txt", expected="prints an id"):
    return parse_proof("minigit.py", command, expected, FILES)


def test_exit_0_with_a_message_that_says_it_failed_is_a_failure(tmp_path):
    """Attempt 6: `hash-object` printed "File file.txt not found" and exited 0; the step counted as proved."""
    r = judge(proof(expected="prints File file.txt"), 0, "File file.txt not found\n", "", tmp_path)
    assert r.verdict == "failed" and "not found" in r.why
    assert judge(proof(expected="prints an id"), 0, "File file.txt not found\n", "", tmp_path).verdict == "failed"


@pytest.mark.parametrize("out", ["Usage: python minigit.py hash-object -w FILE\n", "Unknown command: hash-object\n", "Invalid argument\n", "Error: x\n"])
def test_the_words_of_a_program_that_refused(tmp_path, out):
    assert judge(proof(expected="prints x"), 0, out + "x", "", tmp_path).verdict == "failed"


def test_those_words_are_fine_when_they_are_what_was_expected(tmp_path):
    p = proof("python minigit.py checkout nope", "prints Branch nope not found")
    assert judge(p, 0, "Branch nope not found\n", "", tmp_path).verdict == "proved"


def test_exit_code_timeout_and_traceback_fail_whatever_is_expected(tmp_path):
    assert judge(proof(), 1, "x" * 40, "", tmp_path).verdict == "failed"
    assert judge(proof(), None, "", "", tmp_path).why.startswith("timed out")
    assert judge(proof(expected="nothing we can check"), 0, "", 'Traceback (most recent call last):\n  File "x"\n', tmp_path).verdict == "failed"


def test_what_it_must_print(tmp_path):
    sha = "a" * 40
    assert judge(proof(), 0, sha + "\n", "", tmp_path).verdict == "proved"
    assert judge(proof(), 0, "a" * 39 + "\n", "", tmp_path).verdict == "failed"                      # not a 40-character id
    assert judge(proof(), 0, "", "", tmp_path).verdict == "failed"                                   # "no output" is not a pass: real `git add` prints nothing, which is why a step says what to expect
    p = proof("python minigit.py log", "prints First Commit")
    assert judge(p, 0, "abc first commit\n", "", tmp_path).verdict == "proved"                        # not case-sensitive
    assert judge(p, 0, "abc second\n", "", tmp_path).verdict == "failed"
    assert judge(proof("python minigit.py add a.txt", "prints Staged 1 file"), 0, "Staged 0 files\n", "", tmp_path).verdict == "failed"      # attempt 6's print


def test_creates_looks_in_the_folder_it_ran_in(tmp_path):
    p = proof("python minigit.py init", "creates .minigit/HEAD")
    assert judge(p, 0, "", "", tmp_path).verdict == "failed"
    (tmp_path / ".minigit").mkdir()
    (tmp_path / ".minigit" / "HEAD").write_text("x")
    assert judge(p, 0, "", "", tmp_path).verdict == "proved"


def test_an_expectation_we_cannot_check_is_not_checkable_but_still_fails_on_the_basics(tmp_path):
    p = proof("python minigit.py log", "it shows the log")
    assert judge(p, 0, "x\n", "", tmp_path).verdict == "unchecked" and judge(p, 2, "x\n", "", tmp_path).verdict == "failed"


# --- real runs ----------------------------------------------------------------------------------------------------------------------

def test_the_reference_program_is_proved_step_by_step_with_no_false_failure(tmp_path):
    verdicts = run_steps(project(tmp_path, REFERENCE))
    assert verdicts == ["proved"] * 6 + ["unchecked", "proved", "proved"], verdicts


@pytest.mark.skipif(not ATTEMPTS.is_dir(), reason="the kept attempts are not in this checkout")
@pytest.mark.parametrize("attempt", ["attempt-1", "attempt-2", "attempt-6"])
def test_what_the_model_really_wrote_fails(tmp_path, attempt):
    verdicts = run_steps(project(tmp_path, ATTEMPTS / attempt / "minigit.py"))
    assert "failed" in verdicts and verdicts != ["proved"] * 6 + ["unchecked", "proved", "proved"], verdicts


def test_a_run_happens_in_a_folder_of_its_own_with_fixtures_and_a_home(tmp_path):
    ws = project(tmp_path, REFERENCE)
    (ws.root / ".env").write_text("KEY=1")
    with Bench(ws, FILES + [".env", "../x.py"]) as bench:
        names = {p.name for p in bench.root.iterdir()}
        assert {"minigit.py", "a.txt", "b.txt", "file.txt", "remote"} <= names and ".env" not in names and "x.py" not in names
        assert bench.root != ws.root and not (ws.root / ".minigit").exists()
        out = bench.run(["-c", "import os; print(os.environ['HOME'], os.environ['USERPROFILE'], os.environ['TEMP'], os.environ['TMP'])"])
        assert all(str(bench.root.parent) in word for word in out[1].split())
    assert not bench.root.exists()                                                                 # tidied up


def test_a_program_that_never_ends_is_stopped_and_so_is_its_whole_tree(tmp_path, monkeypatch):
    ws = project(tmp_path, REFERENCE)
    (ws.root / "minigit.py").write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setattr("harness.proofs.TIMEOUT", 1)
    with Bench(ws, FILES) as bench:
        r = bench.check(parse_proof("minigit.py", "python minigit.py init", "prints x", FILES))
    assert r.verdict == "failed" and r.why.startswith("timed out")


def test_a_page_is_fetched_with_a_port_the_harness_picked(tmp_path):
    ws = project(tmp_path, REFERENCE)
    seen = []
    with Bench(ws, FILES) as bench:
        for cmd, expected in STEPS[:4]:
            bench.check(parse_proof("minigit.py", cmd, expected, FILES))
        good = bench.check(parse_proof("minigit.py", "python minigit.py serve 8000", "page shows first", FILES), lambda p, filled: seen.append(filled) or True)
        bad = bench.check(parse_proof("minigit.py", "python minigit.py serve {port}", "page shows nonsense", FILES))
    assert good.verdict == "proved" and bad.verdict == "failed" and "nonsense" in bad.why
    port = int(seen[0].rsplit(" ", 1)[1])
    assert port != 8000 and seen[0].startswith("python minigit.py serve ") and 1024 < port < 65536               # the model's number was replaced; the shown text has the real one
    with socket.socket() as s:                                                                      # and the server is gone
        assert s.connect_ex(("127.0.0.1", port)) != 0


def test_a_port_that_something_already_answers_on_is_not_the_programs_fault(tmp_path):
    ws = project(tmp_path, REFERENCE)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        with Bench(ws, FILES, pick_port=lambda: busy.getsockname()[1]) as bench:
            r = bench.check(parse_proof("minigit.py", "python minigit.py serve {port}", "page shows x", FILES))
    assert r.verdict == "unchecked" and "answers" in r.why


def test_a_page_program_that_dies_at_once_fails_with_what_it_said(tmp_path):
    ws = project(tmp_path, REFERENCE)
    (ws.root / "minigit.py").write_text("raise SystemExit('no port for you')\n")
    with Bench(ws, FILES) as bench:
        r = bench.check(parse_proof("minigit.py", "python minigit.py serve {port}", "page shows x", FILES))
    assert r.verdict == "failed" and "no port for you" in r.output


def test_a_page_that_answers_with_an_error_fails_at_once_and_says_so(tmp_path):
    """Attempt 6's handler sends 404 for every path it doesn't know; waiting 15 s and saying "nothing answered" would be false."""
    ws = project(tmp_path, REFERENCE)
    (ws.root / "minigit.py").write_text("import sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n\n\nclass H(BaseHTTPRequestHandler):\n"
                                        "    def do_GET(self):\n        self.send_error(404, 'Not Found')\n\n\nHTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()\n")
    with Bench(ws, FILES) as bench:
        r = bench.check(parse_proof("minigit.py", "python minigit.py serve {port}", "page shows x", FILES))
    assert r.verdict == "failed" and "404" in r.why


def test_a_folder_is_not_proof_that_this_command_made_it(tmp_path):
    p = proof("python minigit.py init", "creates .minigit")
    (tmp_path / ".minigit").mkdir()
    assert judge(p, 0, "", "", tmp_path).verdict == "unchecked"


def test_a_chain_in_one_command_stops_at_its_first_failure(tmp_path):
    ws = project(tmp_path, REFERENCE)
    with Bench(ws, FILES) as bench:
        r = bench.check(parse_proof("minigit.py", "python minigit.py log && python minigit.py init", "creates .minigit/HEAD", FILES))
        assert r.verdict == "failed"                                                                # log without a repository is a traceback
        assert not (bench.root / ".minigit").exists()


def test_asking_first_and_being_told_no(tmp_path):
    ws = project(tmp_path, REFERENCE)
    with Bench(ws, FILES) as bench, pytest.raises(Declined):
        bench.check(parse_proof("minigit.py", "python minigit.py init", "creates .minigit/HEAD", FILES), lambda p, filled: False)


# --- the web and the external count, for "ask again after a web read" -----------------------------------------------------------------

def test_taint_counts_every_web_or_external_read_even_of_the_same_page():
    t = Taint(trusted=True)
    t.add("web", "web_fetch x")
    t.add("web", "web_fetch x")
    t.add("external", "mcp__a__b")
    t.add("file", "read_file a.py")
    t.add("command", "run_shell ls")
    assert t.reads == 3 and t.sources == ["web_fetch x", "mcp__a__b"]
