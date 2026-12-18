# The harness's reference program for scripts/minigit_eval.py and the stage D proofs: a correct mini GitHub
# that passes all ten checks. It is a yardstick for testing our own checks, not a product (flat folders only).
import hashlib
import html
import json
import shutil
import sys
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

R = Path(".minigit")


def put(kind, body):
    data = f"{kind} {len(body)}".encode() + b"\0" + body
    sha = hashlib.sha1(data).hexdigest()
    path = R / "objects" / sha[:2] / sha[2:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(zlib.compress(data))
    return sha


def get(sha):
    data = zlib.decompress((R / "objects" / sha[:2] / sha[2:]).read_bytes())
    return data.split(b"\0", 1)[1]


def branch_file(name):
    return R / "refs" / "heads" / name


def current():  # the current branch's name
    return (R / "HEAD").read_text().strip().rsplit("/", 1)[1]


def tip(name):
    f = branch_file(name)
    return f.read_text().strip() if f.exists() else None


def message(sha):
    return get(sha).decode().split("\n\n", 1)[1].strip()


def history(sha):  # newest first, following the first line "parent <sha>"
    while sha:
        yield sha
        parent = [x[7:] for x in get(sha).decode().split("\n\n")[0].split("\n") if x.startswith("parent ")]
        sha = parent[0] if parent else None


def files_of(commit):  # {name: blob bytes} of a commit's tree
    tree = get(get(commit).decode().split("\n")[0][5:])
    out = {}
    while tree:
        head, rest = tree.split(b"\0", 1)
        out[head.split(b" ", 1)[1].decode()] = get(rest[:20].hex())
        tree = rest[20:]
    return out


def index():
    f = R / "index"
    return json.loads(f.read_text()) if f.exists() else {}


def page():
    rows = ""
    for f in sorted(branch_file("x").parent.iterdir()):
        rows += f"<h2>{html.escape(f.name)}</h2><ul>" + "".join(f"<li>{s[:7]} {html.escape(message(s))}</li>" for s in history(tip(f.name))) + "</ul>"
    return f"<html><body><h1>minigit</h1>{rows}</body></html>".encode()


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = page()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


cmd, args = sys.argv[1], sys.argv[2:]
if cmd == "init":
    (R / "objects").mkdir(parents=True, exist_ok=True)
    branch_file("main").parent.mkdir(parents=True, exist_ok=True)
    (R / "HEAD").write_text("ref: refs/heads/main\n")
elif cmd == "hash-object":
    print(put("blob", Path(args[1]).read_bytes()))
elif cmd == "add":
    staged = index()
    staged.update({name: put("blob", Path(name).read_bytes()) for name in args})
    (R / "index").write_text(json.dumps(staged))
elif cmd == "commit":
    tree = put("tree", b"".join(b"100644 " + n.encode() + b"\0" + bytes.fromhex(s) for n, s in sorted(index().items())))
    parent, who = tip(current()), f"minigit <minigit@example.com> {int(time.time())} +0000"
    lines = [f"tree {tree}"] + ([f"parent {parent}"] if parent else []) + [f"author {who}", f"committer {who}", "", args[1]]
    sha = put("commit", "\n".join(lines).encode() + b"\n")
    branch_file(current()).write_text(sha + "\n")
    print(sha)
elif cmd == "log":
    for sha in history(tip(current())):
        print(sha, message(sha))
elif cmd == "branch":
    branch_file(args[0]).write_text(tip(current()) + "\n")
elif cmd == "checkout":
    for old in index():
        Path(old).unlink(missing_ok=True)
    files = files_of(tip(args[0]))
    for name, data in files.items():
        Path(name).write_bytes(data)
    (R / "index").write_text(json.dumps({n: put("blob", d) for n, d in files.items()}))
    (R / "HEAD").write_text(f"ref: refs/heads/{args[0]}\n")
elif cmd == "push":
    there = Path(args[0]) / ".minigit"
    for src in R.rglob("*"):
        dest = there / src.relative_to(R)
        if src.is_file() and src.parts[1] in ("objects", "refs") and (src.parts[1] == "refs" or not dest.exists()):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
elif cmd == "serve":
    server = HTTPServer(("127.0.0.1", int(args[0])), Page)
    print(f"serving on http://127.0.0.1:{args[0]}/", flush=True)
    server.serve_forever()
