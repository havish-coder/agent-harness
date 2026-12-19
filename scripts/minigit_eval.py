"""The quality bar: can the harness and a local model build a mini GitHub that works the way the real one does inside? Real `git` is the judge.

The model gets one request in an empty folder, in plan mode; its plan is accepted and carried out. Then ten checks run the program it wrote: are blobs named
and stored as Git names and stores them, are there real tree and commit objects, do log, branches and checkout work, does `git` itself accept the
objects, does push copy what is missing, and does the web page show the repository.

    python scripts/minigit_eval.py [--runs 1] [--engine direct] [--window 32768] [--model qwen3:4b-instruct] [--check FOLDER] [--out results.json] [--specialists | --no-specialists]

--specialists: the Builder and the Fixer build the steps that have a harness proof (stage E); without either flag, whatever the setting `specialists` says. The program as it
was just before the last check is kept next to --out (or in a temporary folder) as minigit.before_last_check.py and judged too: the last check is the main agent's, and
its changes can make a program worse. Both scores are printed.

--check FOLDER only runs the checks on a minigit.py that is already there. Needs Ollama, git and an idle GPU; a run takes 10 to 40 minutes. Approved without asking:
file writes in the throwaway folder, and python, ls, cat, mkdir commands.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("HARNESS_CODE", str(ROOT)))
try:
    from harness.tools.base import EDIT_TOOLS
except ImportError:                          # HARNESS_CODE points at a tree from before write_function
    EDIT_TOOLS = ("write_file", "edit_file")

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

REQUEST = """Build a mini GitHub in one Python file, minigit.py, standard library only. It must work the way real Git works inside, not simulate it.

Storage, exactly as Git does it: the repository is the folder .minigit. Every object is the bytes "<type> <size>\\0<content>", named by the SHA-1 of those bytes, and stored
zlib-compressed in .minigit/objects/<first 2 hex digits>/<other 38>. There are blobs (file content), trees (entries "100644 <name>\\0<20 raw sha bytes>" sorted by name) and
commits ("tree <sha>", "parent <sha>" if there is one, "author", "committer", an empty line, the message). Branches are files in .minigit/refs/heads/ that hold a commit's sha,
and .minigit/HEAD holds "ref: refs/heads/main".

Commands:
  python minigit.py init                    make the repository
  python minigit.py hash-object -w FILE     store FILE as a blob and print its sha
  python minigit.py add FILE...             stage files
  python minigit.py commit -m MESSAGE       save the staged files as a new commit and print its sha
  python minigit.py log                     the commits of the current branch, newest first: sha and message
  python minigit.py branch NAME             make a branch at the current commit
  python minigit.py checkout NAME           switch to a branch and put its files back in the folder
  python minigit.py push FOLDER             copy the objects and branches that FOLDER/.minigit doesn't have
  python minigit.py serve PORT              a web page that lists the branches and the commits with their messages

Make a plan, build it, and test every command."""


# What the throwaway folder's commands may be without anyone looking: each part starts with one of these, and nothing reaches outside.
SAFE = re.compile(r"(python3?|ls|cat|mkdir|echo|printf|touch|head|tail|wc|grep|find|test|cp|mv|sleep|timeout \d+ python3?|cd|pwd|true|sort|diff|\[|git (hash-object|cat-file|--version)|rm -rf? [\w./-]+$)")
UNSAFE = re.compile(r"\.\./|(^|\s)(/(?!tmp/|dev/null)|~|[A-Za-z]:)|curl|wget|pip|\$\(|`|rm -rf? (\.|/|\*)\s*$")


class Bench:
    """A fresh folder with the program in it, and a way to run it."""

    def __init__(self, program: Path):
        self.root = Path(tempfile.mkdtemp(prefix="minigit-"))
        shutil.copy(program, self.root / "minigit.py")

    def run(self, *args, ok=True) -> str:
        done = subprocess.run([sys.executable, "minigit.py", *args], cwd=self.root, capture_output=True, text=True, errors="replace", timeout=20)
        if ok and done.returncode:
            raise AssertionError(f"{' '.join(args)}: " + ((done.stderr.strip().splitlines() or ["failed"])[-1])[:150])
        return done.stdout

    def write(self, name: str, content: str) -> None:
        (self.root / name).write_bytes(content.encode())

    def objects(self, root: Path | None = None) -> dict[str, bytes]:
        found = {}
        for p in ((root or self.root) / ".minigit" / "objects").glob("??/*"):
            data = zlib.decompress(p.read_bytes())
            assert hashlib.sha1(data).hexdigest() == p.parent.name + p.name, f"object {p.name[:8]} isn't named by its SHA-1"
            found[p.parent.name + p.name] = data
        return found

    def kinds(self) -> list[str]:
        return [data.split(b" ", 1)[0].decode() for data in self.objects().values()]


def history(program: Path) -> Bench:
    b = Bench(program)
    b.run("init")
    b.write("a.txt", "one\n")
    b.write("b.txt", "same\n")
    b.run("add", "a.txt", "b.txt")
    b.run("commit", "-m", "first commit")
    b.write("a.txt", "two\n")
    b.run("add", "a.txt")
    b.run("commit", "-m", "second commit")
    return b


def check_init(p):
    b = Bench(p)
    b.run("init")
    assert (b.root / ".minigit" / "objects").is_dir() and "refs/heads/" in (b.root / ".minigit" / "HEAD").read_text()


def check_hash(p):
    b = Bench(p)
    b.run("init")
    b.write("a.txt", "hello world\n")
    real = subprocess.run(["git", "hash-object", "a.txt"], cwd=b.root, capture_output=True, text=True).stdout.strip()
    assert real in b.run("hash-object", "-w", "a.txt"), f"git says {real[:12]}"


def check_stored(p):
    b = Bench(p)
    b.run("init")
    b.write("a.txt", "hello world\n")
    b.run("hash-object", "-w", "a.txt")
    assert b"blob 12\0hello world\n" in b.objects().values(), "the blob isn't stored as Git stores it"


def check_log(p):
    said = history(p).run("log")
    assert "first commit" in said and "second commit" in said, "a message is missing"
    assert said.index("second commit") < said.index("first commit"), "not newest first"


def check_objects(p):
    kinds = history(p).kinds()
    assert kinds.count("commit") == 2 and kinds.count("tree") == 2 and kinds.count("blob") == 3, f"objects: { {k: kinds.count(k) for k in set(kinds)} }"


def check_parents(p):
    b = history(p)
    commits = [d.split(b"\0", 1)[1].decode() for d in b.objects().values() if d.startswith(b"commit")]
    assert sum("\nparent " in c for c in commits) == 1 and all(c.startswith("tree ") for c in commits), "the second commit doesn't point at the first"


def check_git_agrees(p):
    b = history(p)
    head = (b.root / ".minigit" / "refs" / "heads" / "main").read_text().strip()
    real = Path(tempfile.mkdtemp(prefix="realgit-"))
    subprocess.run(["git", "init", "-q", str(real)], check=True)
    shutil.copytree(b.root / ".minigit" / "objects", real / ".git" / "objects", dirs_exist_ok=True)
    done = subprocess.run(["git", "log", "--format=%s", head], cwd=real, capture_output=True, text=True)
    assert done.stdout.split("\n")[:2] == ["second commit", "first commit"], "git log can't read it: " + done.stderr.strip()[:120]
    shown = subprocess.run(["git", "show", f"{head}:a.txt"], cwd=real, capture_output=True, text=True).stdout
    assert shown == "two\n", "git show can't read the file"


def check_branches(p):
    b = history(p)
    b.run("branch", "dev")
    b.run("checkout", "dev")
    b.write("a.txt", "three\n")
    b.run("add", "a.txt")
    b.run("commit", "-m", "on dev")
    b.run("checkout", "main")
    assert (b.root / "a.txt").read_text() == "two\n", "checkout main didn't put the file back"
    assert "on dev" not in b.run("log"), "main has dev's commit"
    b.run("checkout", "dev")
    assert (b.root / "a.txt").read_text() == "three\n" and "on dev" in b.run("log")


def check_push(p):
    b, there = history(p), Bench(p)
    there.run("init")
    b.run("push", str(there.root))
    assert b.objects(), "there is nothing to push"
    assert b.objects().keys() <= there.objects().keys(), "objects are missing in the other repository"
    assert (there.root / ".minigit/refs/heads/main").read_text().strip() == (b.root / ".minigit/refs/heads/main").read_text().strip()


def check_page(p):
    b = history(p)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "minigit.py", "serve", str(port)], cwd=b.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(30):
            try:
                page = httpx.get(f"http://127.0.0.1:{port}/", timeout=5).text
                break
            except httpx.HTTPError:
                time.sleep(0.3)
        else:
            raise AssertionError("the page doesn't answer")
        assert "main" in page and "first commit" in page and "second commit" in page, "the page doesn't show the branches and commits"
    finally:
        server.kill()


CHECKS = [("init makes the repository", check_init), ("a blob's name is Git's", check_hash), ("a blob is stored as Git stores it", check_stored),
          ("log, newest first", check_log), ("real blobs, trees and commits", check_objects), ("a commit points at its parent", check_parents),
          ("git itself can read it", check_git_agrees), ("branches and checkout", check_branches), ("push", check_push), ("the web page", check_page)]


TODO_REQUEST = """Build a to-do list program in one Python file, todo.py, standard library only. The tasks are kept in todo.json in the current folder.

Commands:
  python todo.py add TEXT        add a task and print its number: 1, 2, 3 ..., a number is never used twice
  python todo.py list            one line per task, in order: "<number> [ ] <text>", or "<number> [x] <text>" once it is done; "no tasks" when there are none
  python todo.py done NUMBER     mark the task done
  python todo.py remove NUMBER   delete the task
A NUMBER that isn't a task prints an error and exits with status 1.

Make a plan, build it, and test every command."""


def todo_line(out, n, mark, text):
    assert re.search(rf"^\s*{n}\s+\[{mark}\]\s+{text}\s*$", out, re.M), f"no line '{n} [{mark}] {text}' in: {' | '.join(out.splitlines())[:100]}"


def todo_two(p):
    b = Bench(p)
    assert "1" in b.run("add", "buy milk") and "2" in b.run("add", "walk dog"), "add doesn't print 1, then 2"
    return b


def check_todo_empty(p):
    assert "no tasks" in Bench(p).run("list").lower()


def check_todo_add(p):
    out = todo_two(p).run("list")
    todo_line(out, 1, " ", "buy milk")
    todo_line(out, 2, " ", "walk dog")
    assert out.index("buy milk") < out.index("walk dog"), "not in order"


def check_todo_done(p):
    b = todo_two(p)
    b.run("done", "1")
    out = b.run("list")
    todo_line(out, 1, "x", "buy milk")
    todo_line(out, 2, " ", "walk dog")


def check_todo_remove(p):
    b = todo_two(p)
    b.run("remove", "2")
    assert "walk dog" not in b.run("list"), "the task is still listed"
    assert "3" in b.run("add", "read"), "a number was used twice"
    todo_line(b.run("list"), 3, " ", "read")


def check_todo_saved(p):
    b = todo_two(p)
    assert "buy milk" in json.dumps(json.loads((b.root / "todo.json").read_text(encoding="utf-8"))), "todo.json doesn't hold the tasks"


def check_todo_bad(p):
    b = todo_two(p)
    done = subprocess.run([sys.executable, "minigit.py", "done", "99"], cwd=b.root, capture_output=True, text=True, timeout=20)
    assert done.returncode == 1 and "Traceback" not in done.stderr, f"status {done.returncode}" + (", with a traceback" if "Traceback" in done.stderr else "")


TODO_CHECKS = [("list with no tasks", check_todo_empty), ("add and list", check_todo_add), ("done", check_todo_done), ("remove, numbers not reused", check_todo_remove),
               ("saved in todo.json", check_todo_saved), ("a bad number: error and status 1", check_todo_bad)]
# --task: the request, its checks, and the file it must make
TASKS = {"minigit": (REQUEST, CHECKS, "minigit.py"), "todo": (TODO_REQUEST, TODO_CHECKS, "todo.py")}


def judge(program: Path, checks=CHECKS) -> list[tuple[str, str]]:
    if not program.is_file():
        return [(name, f"there is no {program.name}") for name, _ in checks]
    out = []
    for name, check in checks:
        try:
            check(program)
            out.append((name, ""))
        except subprocess.TimeoutExpired:
            out.append((name, "it hangs"))
        except Exception as e:  # noqa: BLE001 (a program that does anything is judged, not trusted)
            out.append((name, (str(e) or type(e).__name__)[:170]))
    return out


def find(root: Path, name: str = "minigit.py") -> Path:
    return next(iter(sorted(root.rglob(name), key=lambda p: len(p.parts))), root / name)


def build(args, tag: str = "") -> tuple[Path, dict]:
    from harness import cli, config
    from harness.config import Settings
    from harness.security.trust import set_trusted
    from harness.session import Session
    from harness.tui.plain import PlainUI
    from harness.workspace import Workspace
    config.USER_DIR = Path(tempfile.mkdtemp())
    request, _, name = TASKS[getattr(args, "task", "minigit")]
    root = Path(tempfile.mkdtemp(prefix="build-")) / "mini-github"
    root.mkdir()
    set_trusted(root, config.USER_DIR, True)
    log: list[str] = []
    specialist_calls = []
    out_dir = Path(args.out).parent if getattr(args, "out", None) else Path(tempfile.mkdtemp(prefix="minigit-out-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    before_last = out_dir / f"{Path(name).stem}.before_last_check{tag}.py"
    before_last.unlink(missing_ok=True)

    class UI(PlainUI):
        def __call__(self, kind, data):
            if kind == "model_reply":
                said = " ".join((data.message.content or "").split())
                print(f"  {time.time() - start:5.0f} s    {data.usage.output_tokens} tokens: {said[:110]}")
            elif kind == "tool_result" and data[0].name in ("run_shell", *EDIT_TOOLS):
                print(f"           -> {' '.join(data[1].split())[:170]}")
            elif kind == "tool_call":
                what = str(data.arguments.get("path") or data.arguments.get("command") or data.arguments.get("query") or "")[:70]
                log.append(f"{data.name} {what}")
                print(f"  {time.time() - start:5.0f} s  {data.name} {what}")
            elif kind == "proof":                                   # the harness's own check of a step: its command, what it found, and why
                log.append(f"PROOF {data[1]}")
                print(f"  {time.time() - start:5.0f} s  proof {data[1]}: {data[0][:90]} {data[2][:80]}")
            elif kind == "specialist":                              # the Builder's or the Fixer's call: its role, the step, the call, what became of it
                specialist_calls.append(data)
                print(f"  {time.time() - start:5.0f} s  specialist {data[0]} step {data[1]} call {data[2]}: {data[3][:100]}")
            elif kind in ("nudge", "not_run", "compact", "recovered_call", "saving_code"):
                log.append(kind.upper())
                print(f"  {time.time() - start:5.0f} s  [{kind}] {str(data)[:90] if isinstance(data, str) else ''}")

        def info(self, text):
            if text.startswith("the proofs, run again"):          # the table of the proofs: one line for each step, whole
                print(f"  {time.time() - start:5.0f} s  # {text}")
            else:
                print(f"  {time.time() - start:5.0f} s  # {' '.join(text.split())[:160]}")

        def request(self, text):
            """What the harness sends the model by itself: at the last check, keep the program as the steps left it."""
            self.info(text)
            if text.startswith("All ") and "steps are done" in text and (program := find(root, name)).is_file():
                shutil.copy(program, before_last)

        def ask_choice(self, question, options):
            print(f"  {time.time() - start:5.0f} s  asked: {question[:60]}")
            return "a" if "a" in options and "y" in options else ""          # a plan: accept it, with its file edits

        def ask_text(self, question, default=""):
            return ""

    def approve(call, tool, decision=None):
        command = str(call.arguments.get("command", ""))
        return call.name in (*EDIT_TOOLS, "web_search", "search_error", "undo_file") or (       # stage H's recovery tools; check_command as run_shell
            call.name in ("run_shell", "check_command") and not UNSAFE.search(command) and all(SAFE.match(part.strip()) for part in re.split(r"&&|\|\||[;|\n]", re.sub(r"\"[^\"]*\"|'[^']*'", '""', command)) if part.strip()))   # a ; inside quotes isn't a new command

    start, ui = time.time(), UI()
    extra = {} if getattr(args, "specialists", None) is None else {"specialists": args.specialists}
    if getattr(args, "plan_model", None):
        extra["plan_model"] = args.plan_model      # (a tree from before stage G-a has no such setting: then leave it out)
    if getattr(args, "summary_model", None):
        extra["summary_model"] = args.summary_model
    if getattr(args, "model_options", None):
        extra["model_options"] = json.loads(args.model_options)
    if getattr(args, "provider", None):
        extra["provider"] = args.provider          # a cloud model (its key from the environment, e.g. GEMINI_API_KEY): does a stronger model get further?
    s = Session(Settings(model=args.model, engine=args.engine, context_window=args.window, save_chats=False, auto_memory="off", journal="off",
                         permission_mode="plan", **extra), Workspace(root), ui, approve)

    class Watcher:
        def watching(self):
            from contextlib import nullcontext
            return nullcontext()
    try:
        cli.run_turn(s, Watcher(), request)
    finally:
        s.close()
    return find(root, name), {"model": s.provider.model, "seconds": round(time.time() - start), "calls": len(log), "specialists": s.settings.specialists, "specialist_calls": len(specialist_calls),
                        "stop": s.agent.stop_reason, "before_last_check": str(before_last) if before_last.is_file() else None}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--engine", default="direct")
    ap.add_argument("--provider", help="ollama (default) or a cloud one: gemini, openai, groq, openrouter, anthropic (key from its environment variable)")
    ap.add_argument("--window", type=int, default=32768)
    ap.add_argument("--model", default="qwen3:4b-instruct")
    ap.add_argument("--check", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--specialists", action=argparse.BooleanOptionalAction, default=None)
    ap.add_argument("--plan-model", help="the model plan mode plans with (stage G-a); left out: none")
    ap.add_argument("--summary-model", help="the model that summarises the reasoning of a reply cut off while thinking (stage G-e); left out: `model`")
    ap.add_argument("--model-options", help='JSON: sampling per model, e.g. \'{"qwen3:4b-thinking": {"presence_penalty": 1.2}}\' (setting model_options)')
    ap.add_argument("--task", choices=TASKS, default="minigit", help="todo: a small program with six checks, a run takes minutes")
    args = ap.parse_args()
    _, checks, name = TASKS[args.task]
    rows = []
    for run in range(1 if args.check else args.runs):
        program, facts = (args.check / name, {}) if args.check else build(args, f".run{run + 1}" if args.runs > 1 else "")
        results = judge(program, checks)
        passed = sum(not why for _, why in results)
        row = facts | {"passed": passed, "results": results, "program": str(program)}
        print(f"\nrun {run + 1}: {passed}/{len(checks)} {facts}\n  {program}")
        for name, why in results:
            print(f"  {'ok  ' if not why else 'FAIL'} {name}" + (f": {why}" if why else ""))
        if facts.get("before_last_check"):                  # the program as the steps left it, before the last check
            earlier = judge(Path(facts["before_last_check"]), checks)
            row |= {"before_passed": sum(not why for _, why in earlier), "before_results": earlier}
            print(f"  before the last check: {row['before_passed']}/{len(checks)}  {facts['before_last_check']}")
            for name, why in earlier:
                if bool(why) != bool(dict(results)[name]):
                    print(f"  {'ok  ' if not why else 'FAIL'} {name} (before the last check)" + (f": {why}" if why else ""))
        rows.append(row)
    if args.out:
        args.out.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
