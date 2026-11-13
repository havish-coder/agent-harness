"""Scale S3: `harness graph build | query "<text>" | serve`, run without starting the agent."""
import argparse
import sys
import time
from contextlib import closing
from pathlib import Path

from harness.graph import query
from harness.graph.index import connect, update


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="harness graph", description="The code graph: an index of the workspace's files and symbols.")
    common = argparse.ArgumentParser(add_help=False)             # --workspace goes after the action: `graph serve --workspace PATH`
    common.add_argument("--workspace", default="workspace", help="folder to index (default: the same as harness)")
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("build", parents=[common], help="create or update the index (incremental: only changed files are read again)")
    q = sub.add_parser("query", parents=[common], help="the files and line ranges most relevant to a task")
    q.add_argument("text")
    q.add_argument("-n", type=int, default=8, help="how many files")
    sub.add_parser("serve", parents=[common], help="answer graph questions over MCP (stdio), for another agent or editor")
    args = p.parse_args(argv)
    root = Path(args.workspace).resolve()
    if not root.is_dir():
        sys.exit(f"workspace folder not found: {root}")
    if args.action == "serve":
        from harness.graph.server import serve
        serve(root)
        return 0
    sys.stdout.reconfigure(encoding="utf-8")
    start = time.perf_counter()
    stats = update(root)
    if args.action == "build":
        print(f"{stats['files']} files, {stats['symbols']} symbols; read again {stats['parsed']}, removed {stats['removed']}; "
              f"{time.perf_counter() - start:.2f} s")
    else:
        with closing(connect(root)) as con:
            print(query.context_for(con, args.text, args.n))
    return 0
