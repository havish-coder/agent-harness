"""Scale S5: any folder, several terminals at once. Locks, the shared audit chain, the shared graph index, the web port."""
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness import cli, lockfile
from harness.audit import AuditLog, verify
from harness.chats import ChatLocked, ChatStore
from harness.graph import index
from harness.graph.index import connect, update
from harness.tools.registry import ToolRegistry
from harness.web import server as web_server

ROOT = str(Path(__file__).resolve().parent.parent)


def hold(path):
    """A second process that holds the lock on `path` until it is killed."""
    code = "import os, sys, time; from pathlib import Path; from harness import lockfile; assert lockfile.acquire(Path(sys.argv[1])); print('ready', os.getpid(), flush=True); time.sleep(60)"
    child = subprocess.Popen([sys.executable, "-c", code, str(path)], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    ready, child.pid_inside = child.stdout.readline().split()           # (a venv's python.exe on Windows starts the real one: kill that)
    assert ready == "ready"
    return child


def kill(child):
    os.kill(int(child.pid_inside), signal.SIGTERM)                         # on Windows this is a hard kill: no cleanup runs
    child.wait()


# --- the lock ----------------------------------------------------------------------------------

def test_a_lock_held_by_another_process_is_seen_and_dies_with_it(tmp_path):
    path = tmp_path / "a.lock"
    child = hold(path)
    try:
        assert lockfile.is_locked(path) and not lockfile.acquire(path)
    finally:
        kill(child)
    assert not lockfile.is_locked(path) and lockfile.acquire(path)
    lockfile.release(path)


def test_a_lock_is_shared_inside_one_process_and_exclusive_to_others(tmp_path):
    path = tmp_path / "a.lock"
    assert lockfile.acquire(path) and lockfile.acquire(path) and not lockfile.is_locked(path)
    probe = [sys.executable, "-c", "import sys; from pathlib import Path; from harness import lockfile; sys.exit(lockfile.is_locked(Path(sys.argv[1])))", str(path)]
    lockfile.release(path)
    assert subprocess.run(probe, cwd=ROOT).returncode == 1          # still held once
    lockfile.release(path)
    assert subprocess.run(probe, cwd=ROOT).returncode == 0


# --- chats -------------------------------------------------------------------------------------

def saved_chat(store, text):
    chat = store.new("m")
    chat.write({"t": "title", "title": text})
    chat.release()
    return chat


def test_resume_picks_the_newest_chat_that_is_not_open_elsewhere(tmp_path):
    store = ChatStore(tmp_path / "home", tmp_path / "proj")
    older, newer = saved_chat(store, "older"), saved_chat(store, "newer")
    os.utime(older.path, (time.time() + 10,) * 2)                                               # older is now the most recently used ...
    child = hold(older.path.with_suffix(".lock"))                    # ... but another terminal has it
    try:
        assert store.latest().id == newer.id
        with pytest.raises(ChatLocked, match="open in another terminal"):
            store.find(older.id)
    finally:
        kill(child)
    assert store.latest().id == older.id and store.find(older.id).id == older.id


def test_a_chat_being_written_is_locked_for_other_terminals_and_not_for_this_one(tmp_path):
    store = ChatStore(tmp_path / "home", tmp_path / "proj")
    chat = store.new("m")
    chat.write({"t": "title", "title": "x"})
    probe = [sys.executable, "-c", "import sys; from pathlib import Path; from harness import lockfile; sys.exit(lockfile.is_locked(Path(sys.argv[1])))",
             str(chat.path.with_suffix(".lock"))]
    assert subprocess.run(probe, cwd=ROOT).returncode == 1
    assert store.find(chat.id).id == chat.id                         # our own chat: /resume of it is fine
    chat.release()
    assert subprocess.run(probe, cwd=ROOT).returncode == 0


def test_cleanup_keeps_a_chat_open_elsewhere_and_removes_the_others_locks(tmp_path):
    store = ChatStore(tmp_path / "home", tmp_path / "proj")
    free, busy = saved_chat(store, "free"), saved_chat(store, "busy")
    child = hold(busy.path.with_suffix(".lock"))
    try:
        old = time.time() - 40 * 86_400
        for c in (free, busy):
            os.utime(c.path, (old, old))
        assert store.cleanup(30) == 1
    finally:
        kill(child)
    assert busy.path.exists() and not free.path.exists() and not free.path.with_suffix(".lock").exists()


def test_chat_ids_are_long_enough_to_not_collide_in_one_second(tmp_path):
    store = ChatStore(tmp_path / "home", tmp_path / "proj")
    assert len({store.new("m").id for _ in range(300)}) == 300
    assert len(store.new("m").id.split("-")[-1]) == 6


# --- the audit chain ---------------------------------------------------------------------------

def test_two_logs_on_one_file_write_one_chain(tmp_path):
    path = tmp_path / "audit" / "2026-11.jsonl"
    a, b = AuditLog(path, "a"), AuditLog(path, "b")
    for log in (a, b, a, b, a):
        log.write("decision", tool="x")
    assert verify(path) == (True, 5, None)


def test_two_processes_writing_the_audit_log_do_not_fork_the_chain(tmp_path):
    path = tmp_path / "audit" / "2026-11.jsonl"
    code = ("import sys; from pathlib import Path; from harness.audit import AuditLog\n"
            "log = AuditLog(Path(sys.argv[1]), sys.argv[2])\n"
            "for i in range(40): log.write('decision', n=i)\n")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(path), name], cwd=ROOT) for name in "ab"]
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    assert verify(path) == (True, 80, None)


# --- the graph ---------------------------------------------------------------------------------

@pytest.fixture
def repo(tmp_path):
    (tmp_path / "a.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    return tmp_path


def test_the_loser_of_a_refresh_race_skips_and_queries_the_old_index(repo):
    assert update(repo)["files"] == 1
    (repo / "b.py").write_text("def other():\n    pass\n", encoding="utf-8")
    other = connect(repo)
    other.execute("BEGIN IMMEDIATE")                                  # another terminal is in the middle of its refresh
    try:
        start = time.perf_counter()
        stats = update(repo)
        assert time.perf_counter() - start < 2 and stats["skipped"]
        with sqlite3.connect(repo / ".harness" / "graph" / "index.sqlite") as reader:
            assert [r[0] for r in reader.execute("SELECT path FROM files")] == ["a.py"]
    finally:
        other.rollback()
        other.close()
    assert update(repo)["files"] == 2 and "skipped" not in update(repo)


def test_the_generated_folders_ignore_themselves_but_not_the_settings_folder(repo):
    connect(repo).close()
    assert (repo / ".harness" / "graph" / ".gitignore").read_text() == "*\n"
    assert not (repo / ".harness" / ".gitignore").exists()
    registry = ToolRegistry(results_dir=repo / ".harness" / "tool-results")
    registry.spill("long result")
    assert (repo / ".harness" / "tool-results" / ".gitignore").read_text() == "*\n"


def test_the_home_folder_and_a_drive_root_are_not_indexed(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(ValueError, match="too big to index"):
        update(tmp_path)
    assert not (tmp_path / ".harness").exists()                      # refused before the index was made
    with pytest.raises(ValueError, match="too big to index"):
        update(Path(tmp_path.anchor))
    assert index.too_broad(Path(tmp_path.anchor)) and not index.too_broad(tmp_path / "proj")


# --- any folder --------------------------------------------------------------------------------

def test_the_workspace_defaults_to_the_current_folder(tmp_path, monkeypatch, capsys):
    assert cli.parse_args([]).workspace == "."
    monkeypatch.chdir(tmp_path)
    cli.main(["--show-config", "--plain"])
    assert "provider" in capsys.readouterr().out


def test_starting_in_the_home_folder_warns(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path.resolve()))
    monkeypatch.chdir(tmp_path)
    cli.main(["--show-config", "--plain"])
    assert "home folder" in capsys.readouterr().out


def test_graph_build_defaults_to_the_current_folder(repo, monkeypatch, capsys):
    from harness.graph.cli import main
    monkeypatch.chdir(repo)
    assert main(["build"]) == 0 and "1 files" in capsys.readouterr().out
    assert main(["build"]) == 0                                       # a second run is fine too


# --- the web port ------------------------------------------------------------------------------

def test_a_taken_default_port_falls_back_to_a_free_one_but_a_chosen_port_is_an_error(tmp_path, monkeypatch):
    from harness import config
    from harness.config import Settings
    from harness.session import Session
    from harness.tui.plain import PlainUI
    from harness.workspace import Workspace
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    (tmp_path / "proj").mkdir()
    session = Session(Settings(save_chats=False, auto_memory="off", journal="off", file_history=False), Workspace(tmp_path / "proj"), PlainUI(), None)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    taken = blocker.getsockname()[1]
    try:
        monkeypatch.setattr(web_server, "DEFAULT_PORT", taken)
        server = web_server.listen(session, None, taken, None)         # the usual port, taken: any free one
        assert server.server_port != taken
        server.server_close()
        monkeypatch.setattr(web_server, "DEFAULT_PORT", 1)
        with pytest.raises(OSError):                                   # a port you chose, taken: an error
            web_server.listen(session, None, taken, None)
    finally:
        blocker.close()
        session.close()
