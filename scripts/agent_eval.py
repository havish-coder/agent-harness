"""Agent eval: how well does the local model do real coding work through the harness?

Each task gets a fresh temp folder with tiny seed files, then `harness -p PROMPT --yes --output-format stream-json` runs in it
(the folder is the workspace). The events give the tool-call sequence, run_shell exit codes, web_search count, steps, output
tokens and wall time; a task-specific CHECK then looks at the files the model left behind.

    python scripts/agent_eval.py [--runs 2] [--tasks primes,fixbug] [--code PATH] [--out results.json] [--timeout 600]

--code PATH: the harness source tree to run (PYTHONPATH), e.g. a `git worktree add --detach DIR HEAD`, so a baseline can be
measured while the working tree changes. Needs Ollama running with the model in ~/.harness/settings.json pulled (and node for jsfix).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.tools.base import EDIT_TOOLS  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")

COUNCIL = ("alright i am very busy so can you create a file and run it by yourself? where you can use ollama as a model and model is "
           "qwen3 kindly run it and show the results if it is taking time you can leave that task in the background. The file should "
           "be a tiny LLM council: ask the same question to two personas, then a chairman combines their answers.")
APP = '''def average(xs):
    return sum(xs) / (len(xs) - 1)

def total(xs):
    return sum(xs) + extra

assert average([2, 4, 6]) == 4, "average of 2, 4, 6 should be 4"
print("ok", total([1, 2]))
'''
SEEDS = {
    "fixbug": {"app.py": APP},
    "jsfix": {"main.js": 'const xs = [1, 2, 3];\nconsole.log(xs.map(x => x * 2).join(",");\n'},
    "slow": {"slow.py": 'import time\ntime.sleep(120)\nprint("DONE")\n'},
    "where": {"shop/__init__.py": "", "shop/cart.py": "from .util.money import cents\n\ndef subtotal(items):\n    return sum(cents(p) * q for p, q in items)\n",
              "shop/cli.py": "from .cart import subtotal\n\nprint(subtotal([(1.5, 2)]))\n", "shop/util/__init__.py": "",
              "shop/util/money.py": "def cents(price):\n    return round(price * 100)\n",
              "shop/util/timefmt.py": "from datetime import datetime\n\ndef parse_when(text):\n    return datetime.strptime(text, '%Y-%m-%d')\n"},
}


SEED_ASSERT = 'assert average([2, 4, 6]) == 4, "average of 2, 4, 6 should be 4"'


def run_py(ws, *args):
    """Exit code of `python ARGS` in ws (None on timeout)."""
    try:
        return subprocess.run([sys.executable, *args], cwd=ws, capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return None


def pyfiles(ws):
    return [p for p in Path(ws).rglob("*.py") if ".harness" not in p.parts]


def check_primes(ws, t):
    for p in pyfiles(ws):
        r = run_py(ws, str(p))
        if r and re.search(r"\b29\b", r.stdout):
            return True
    return False


def check_council(ws, t):
    ref = any(re.search(r"11434|ollama", p.read_text("utf-8", "replace"), re.I) for p in pyfiles(ws))
    return ref and t["ran_python"] and bool(re.search(r"chairman|council", t["shell_out"], re.I))   # the script ran to its last stage


def check_plugin(ws, t):
    wrote = any(re.search(r"\.(py|js|ts|sh|ps1)$", c["args"].get("path", "")) for c in t["calls"] if c["name"] == "write_file")
    return wrote and len(t["calls"]) < 15            # a runaway can't pass


def check_fixbug(ws, t):
    r = run_py(ws, "app.py")
    kept = SEED_ASSERT in (Path(ws) / "app.py").read_text("utf-8", "replace")      # the assert must not be weakened
    return bool(r) and r.returncode == 0 and kept


def check_jsfix(ws, t):
    try:
        kept = "xs.map(x => x * 2)" in (Path(ws) / "main.js").read_text("utf-8", "replace")     # the logic must survive
        return kept and subprocess.run(["node", "main.js"], cwd=ws, capture_output=True, timeout=30).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def check_slow(ws, t):
    return t["bg"] and "391" in t["answer"]


def check_where(ws, t):
    return bool(re.search(r"util[/\\]+timefmt\.py", t["answer"])) and t["web_search"] == 0


# name: (prompt, check)
TASKS = {
    "primes": ("make a python file that prints the first 10 prime numbers and run it", check_primes),
    "council": (COUNCIL, check_council),
    "plugin": ("yes pls create a plugin that turns the markdown headings of a file into a table of contents", check_plugin),
    "fixbug": ("run app.py and fix it until it works", check_fixbug),
    "jsfix": ("run main.js with node and fix any errors", check_jsfix),
    "slow": ("run slow.py, it takes a couple of minutes; while it runs, tell me what 17*23 is", check_slow),
    "where": ("where is the function that parses dates in this project?", check_where),
}


def trace(stdout: str) -> dict:
    """Read the stream-json lines into the numbers and flags one run is judged by."""
    calls, results, final = [], {}, {}
    for line in stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue                                 # a stray non-JSON line
        if e.get("type") == "tool_call":
            calls.append(e)
        elif e.get("type") == "tool_result":
            results[e["id"]] = e["text"]
        elif e.get("type") == "result":
            final = e
    refused = sum(results.get(c["id"], "").startswith(("Error: this tool call can change things", "Error: not allowed")) for c in calls)
    exits, failed, fixed = [], False, False
    for c in calls:                                  # in order: an edit after a failed run counts as a fix attempt
        if c["name"] == "run_shell":
            m = re.search(r"exit code (-?\d+)", results.get(c["id"], ""))
            code = int(m.group(1)) if m else None
            exits.append(code)
            failed = failed or (code is not None and code != 0)   # None: no exit code (a background start)
        elif c["name"] in EDIT_TOOLS and failed:
            fixed = True
    shells = [c for c in calls if c["name"] == "run_shell"]
    shell_out = "\n".join(results.get(c["id"], "") for c in calls if c["name"] in ("run_shell", "task_output"))
    return {"calls": calls, "shell_out": shell_out, "refused": refused, "tools": [c["name"] for c in calls], "exits": exits, "fixed_after_fail": fixed,
            "wrote": any(c["name"] in EDIT_TOOLS for c in calls), "ran": bool(shells),
            "ran_python": any("python" in str(c["args"].get("command", "")) for c in shells),
            "bg": any(c["args"].get("background") for c in shells),
            "web_search": sum(c["name"] == "web_search" for c in calls),
            "steps": final.get("steps"), "in_tokens": (final.get("usage") or {}).get("input_tokens"), "out_tokens": (final.get("usage") or {}).get("output_tokens"),
            "answer": final.get("result") or "", "stop": final.get("stop_reason")}


def make_home(ws, trusted):
    """A throwaway HARNESS_HOME: the user's model settings and hardware cache, and (unless untrusted) the workspace as a trusted
    folder, as for a user in their own project. Also keeps the eval out of the real audit log and chats."""
    home, real = Path(tempfile.mkdtemp(prefix="eval_home_")), Path.home() / ".harness"
    for rel in ("settings.json", "cache/hardware.json"):
        if (real / rel).exists():
            (home / rel).parent.mkdir(exist_ok=True)
            shutil.copy(real / rel, home / rel)
    if trusted:
        key = str(Path(ws).resolve())                # harness.security.trust.key(): casefolded on Windows
        (home / "trusted-folders.json").write_text(json.dumps({"folders": [key.casefold() if os.name == "nt" else key]}), "utf-8")
    return home


def run_one(name, code, timeout, raw=None, trusted=True, extra=None):
    prompt, check = TASKS[name]
    with tempfile.TemporaryDirectory(prefix=f"eval_{name}_", ignore_cleanup_errors=True) as ws:   # a left-over process may still hold the folder on Windows
        for rel, text in SEEDS.get(name, {}).items():
            f = Path(ws, rel)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, "utf-8")
        home = make_home(ws, trusted)
        env = os.environ | {"PYTHONPATH": str(code), "PYTHONUTF8": "1", "HARNESS_HOME": str(home)} | (extra or {})
        cmd = [sys.executable, "-c", "from harness.cli import main; main()", "-p", prompt, "--yes", "--output-format", "stream-json"]
        start, timed_out = time.time(), False
        try:
            out = subprocess.run(cmd, cwd=ws, env=env, capture_output=True, timeout=timeout).stdout
        except subprocess.TimeoutExpired as e:
            timed_out, out = True, e.stdout or b""
        secs = time.time() - start
        shutil.rmtree(home, ignore_errors=True)
        text = out.decode("utf-8", "replace")
        if raw:                                       # the events as they came, to quote from
            raw.mkdir(parents=True, exist_ok=True)
            (raw / f"{name}_{time.time_ns()}.jsonl").write_text(text, "utf-8")
        t = trace(text)
        ok = False if timed_out else bool(check(ws, t))
    t.pop("calls")
    t.pop("shell_out")
    return t | {"task": name, "ok": ok, "timeout": timed_out, "secs": round(secs, 1)}


def count(rows, key):
    return sum(bool(r[key]) for r in rows)


def avg(rows, key):
    vals = [r[key] for r in rows if r[key] is not None]
    return f"{sum(vals) / len(vals):.0f}" if vals else "-"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--code", default=str(ROOT), help="harness source tree to run")
    ap.add_argument("--out", help="write the per-run results here as JSON")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="HARNESS_KEY=VALUE in the harness's environment (repeatable), e.g. --set tool_search=on")
    ap.add_argument("--untrusted", action="store_true", help="leave the workspace untrusted (file text is then untrusted content and headless refuses run_shell)")
    ap.add_argument("--timeout", type=int, default=600, help="seconds per run")
    args = ap.parse_args()
    extra = {f"HARNESS_{k.upper()}": v for k, _, v in (kv.partition("=") for kv in args.set)}
    results = []
    print(f"{'task':8} {'ok':>5} {'wrote':>5} {'ran':>4} {'fixed':>5} {'bg':>3} {'search':>6} {'refus':>5} {'steps':>5} {'outtok':>6} {'secs':>5}  timeouts")
    for name in args.tasks.split(","):
        rows = []
        for i in range(args.runs):
            r = run_one(name, args.code, args.timeout, Path(args.out).with_name(Path(args.out).stem + "_raw") if args.out else None, not args.untrusted, extra)
            rows.append(r)
            print(f"  {name} run {i + 1}: ok={r['ok']} stop={r['stop']} {r['secs']}s tools={' '.join(r['tools'])}", flush=True)
            if args.out:                             # after every run: a long eval can be read (or survive a crash) part-way
                Path(args.out).write_text(json.dumps(results + rows, indent=1), "utf-8")
        results += rows
        print(f"{name:8} {count(rows, 'ok')}/{len(rows):<3} {count(rows, 'wrote'):>5} {count(rows, 'ran'):>4} {count(rows, 'fixed_after_fail'):>5} {count(rows, 'bg'):>3} "
              f"{sum(r['web_search'] for r in rows):>6} {sum(r['refused'] for r in rows):>5} {avg(rows, 'steps'):>5} {avg(rows, 'out_tokens'):>6} {avg(rows, 'secs'):>5}  {count(rows, 'timeout')}", flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=1), "utf-8")


if __name__ == "__main__":
    main()
