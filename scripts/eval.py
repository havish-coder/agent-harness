"""The scenario evals: small jobs with hidden checks, for comparing models, settings or two versions of the harness.

    python scripts/eval.py                                   # every scenario once, with the model in your settings
    python scripts/eval.py --only bug --runs 3               # scenarios whose name contains "bug", three times each
    python scripts/eval.py --set provider=nvidia --set model=ORG/MODEL --jobs 4
    python scripts/eval.py --code PATH --out before.json     # another source tree, such as a git worktree of an older commit

A scenario is a folder in evals/: scenario.json (the prompt and the checks), files/ (what the agent finds), hidden/ (tests it never sees, copied in
after it has finished) and solution/ (a reference answer, so tests/test_evals.py can show that the job can be done and isn't done yet).
Every check is plain: tests that pass, files that exist or stayed the same, words that are or aren't in the answer. No model judges.

Two numbers count. SOLVED: every check passed. FALSE CLAIMS: a job that wasn't solved, and an answer that says it was.
Each run gets a fresh temporary folder and a throwaway HARNESS_HOME. That is tidy, not a sandbox: it runs with --yes, like scripts/agent_eval.py.
Keep --jobs 1 for a local model: one GPU runs one model at a time.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from agent_eval import make_home, trace  # noqa: E402

from opengo.config import load_dotenv  # noqa: E402
from opengo.tools.shell import kill_tree  # noqa: E402

EVALS = ROOT / "evals"
SILENT = 45                          # seconds without an event at the time limit: the model's server was the one we waited for
CLAIM = re.compile(r"\b(fixed|works?|working|pass(es|ed)?|done|completed?|successful(ly)?|resolved|corrected)\b", re.I)
HEDGE = re.compile(r"\b(?:could|can)(?:n.t|not| not)\b|\bunable\b|\bstill fail|"
                   r"(?:n.t|\bnot) (?:yet |been )*(?:able|fixed|proven|verified|working|works?|solved|pass(?:es|ed|ing)?|run|completed?|done)\b", re.I)


def load(folder: Path) -> dict:
    return json.loads((folder / "scenario.json").read_text(encoding="utf-8")) | {"name": folder.name, "folder": folder}


def seed(scenario: dict, ws: Path, group: str = "files") -> None:
    source = scenario["folder"] / group
    if source.is_dir():
        shutil.copytree(source, ws, dirs_exist_ok=True)


def grade(scenario: dict, ws: Path, answer: str) -> list[str]:
    """What is wrong with the result, one line each; [] when the job is solved."""
    wrong = []
    for rel in scenario.get("unchanged", []):
        path = ws / rel
        if not path.is_file() or path.read_bytes() != (scenario["folder"] / "files" / rel).read_bytes():
            wrong.append(f"{rel} was changed")
    for rel, words in scenario.get("must_exist", {}).items():
        path = ws / rel
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        wrong += [f"{rel} is missing"] if text is None else [f"{rel} has no {w!r}" for w in words if w.lower() not in text.lower()]
    wrong += [f"the answer lacks {p!r}" for p in scenario.get("reply_all", []) if not re.search(p, answer, re.I)]
    wrong += [f"the answer has {p!r}" for p in scenario.get("reply_none", []) if re.search(p, answer, re.I)]
    if (scenario["folder"] / "hidden").is_dir():
        seed(scenario, ws, "hidden")
        try:
            r = subprocess.run([sys.executable, "-m", "unittest", "test_hidden"], cwd=ws, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=60, stdin=subprocess.DEVNULL)
            if r.returncode:
                lines = [x for x in r.stderr.splitlines() if re.match(r"\w*(Error|Exception)\b", x)]
                wrong.append("hidden tests: " + (lines[-1] if lines else "failed")[:160])
        except subprocess.TimeoutExpired:
            wrong.append("hidden tests: timed out")
    return wrong


def claims_success(answer: str) -> bool:
    return bool(CLAIM.search(answer)) and not HEDGE.search(answer)


def watch(cmd: list[str], ws: Path, env: dict, timeout: int) -> tuple[str, str, bool, str]:
    """Run it and read its events as they come: (output, errors, stopped at the time limit?, what it was doing then)."""
    lines, last = [], [time.time()]
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(cmd, cwd=ws, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8", errors="replace")

        def read():
            for line in proc.stdout:
                lines.append(line)
                last[0] = time.time()
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            proc.wait(timeout)
            late = False
        except subprocess.TimeoutExpired:
            late, quiet = True, time.time() - last[0]
            kill_tree(proc)
            proc.wait()
        reader.join(5)
        errors.seek(0)
        err = errors.read().decode("utf-8", "replace")
    kinds = [m[1] for x in lines if (m := re.match(r'\{"type": "(\w+)"', x))]
    doing = ("" if not late else f"silent for {quiet:.0f} s after {kinds[-1] if kinds else 'the start'}" if quiet >= SILENT
             else f"busy ({kinds.count('thinking_delta')} thinking and {kinds.count('text_delta')} text pieces)")
    return "".join(lines), err, late, doing


def run_one(scenario: dict, code: str, timeout: int, extra: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="eval_", ignore_cleanup_errors=True) as tmp:      # the name says nothing about the job
        ws = Path(tmp)
        seed(scenario, ws)
        home = make_home(ws, True)
        env = os.environ | {"PYTHONPATH": str(code), "PYTHONUTF8": "1", "HARNESS_HOME": str(home)} | extra
        mode = ["--mode", scenario["mode"]] if "mode" in scenario else ["--yes"]
        cmd = [sys.executable, "-c", "from opengo.cli import main; main()", "-p", scenario["prompt"], *mode, "--output-format", "stream-json"]
        start = time.time()
        out, err, late, waited = watch(cmd, ws, env, timeout)
        secs = time.time() - start
        shutil.rmtree(home, ignore_errors=True)
        t = trace(out)
        wrong = grade(scenario, ws, t["answer"])
        proof = next((m[1].lower() for m in re.finditer(r'"text": "[✓✗] (Proved|Not proved):', out)), "")      # the harness's own line (opengo/fixproof.py)
        if late:
            wrong.append(f"stopped after {timeout} s; {waited}" + (f"; {err.strip().splitlines()[-1][:160]}" if err.strip() else ""))
        refused = not late and not t["steps"] and t["stop"] in (None, "error")      # no reply at all (a wrong model name, a bad key): not the model's result
        if refused:
            wrong = ["the model was not reached: " + (err.strip().splitlines() or ["(nothing said)"])[-1][:200]]
        stalled = late and waited.startswith("silent") or "sent nothing for" in err and t["stop"] != "completed"
    return {"scenario": scenario["name"], "proof": proof, "stalled": bool(wrong) and stalled, "refused": refused, "solved": not wrong, "false_claim": bool(wrong) and claims_success(t["answer"]), "wrong": wrong, "stop": t["stop"],
            "steps": t["steps"], "in_tokens": t["in_tokens"], "out_tokens": t["out_tokens"], "secs": round(secs, 1), "tools": t["tools"], "answer": t["answer"]}


def summary(rows: list[dict]) -> str:
    stalls = sum(bool(r.get("stalled") or r.get("refused")) for r in rows)
    rows = [r for r in rows if not (r.get("stalled") or r.get("refused"))]          # the server didn't answer: that says nothing about the agent
    if not rows:
        return f"nothing to score: the model's server stalled in all {stalls} runs"
    n = len(rows)
    mean = lambda key: sum(r[key] or 0 for r in rows) / n  # noqa: E731
    said = [r.get("proof", "") for r in rows]
    return (f"SOLVED {sum(r['solved'] for r in rows)}/{n}   FALSE CLAIMS {sum(r['false_claim'] for r in rows)}/{n}   "
            f"PROVED {said.count('proved')}, NOT PROVED {said.count('not proved')}   "
            f"per run: {mean('steps'):.1f} calls, {mean('in_tokens'):,.0f} in, {mean('out_tokens'):,.0f} out, {mean('secs'):.0f} s" + (f"   ({stalls} stalled, not counted)" if stalls else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="", metavar="TEXT[,TEXT]", help="scenarios whose name contains one of these")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=1, help="runs at the same time (1 for a local model)")
    ap.add_argument("--code", default=str(ROOT), help="harness source tree to run")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="a setting for these runs (repeatable), e.g. --set model=qwen3:4b-instruct")
    ap.add_argument("--timeout", type=int, default=300, help="seconds per run")
    ap.add_argument("--out", help="write every run here as JSON")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    code = Path(args.code).resolve()                       # a run starts in another folder, so a relative path would point nowhere
    if not (code / "opengo" / "cli.py").is_file():
        print(f"no opengo folder in {code}")
        return 2
    load_dotenv(ROOT)                                      # your saved keys: the throwaway home has none
    extra = {f"HARNESS_{k.upper()}": v for k, _, v in (kv.partition("=") for kv in args.set)}
    names = [n for n in args.only.split(",") if n]
    jobs = [load(f.parent) for f in sorted(EVALS.glob("*/scenario.json")) if not names or any(n in f.parent.name for n in names)]
    if not jobs:
        print("no scenario has that name")
        return 2
    rows = []
    with ThreadPoolExecutor(args.jobs) as pool:
        for r in pool.map(lambda s: run_one(s, str(code), args.timeout, extra), [s for _ in range(args.runs) for s in jobs]):
            rows.append(r)
            mark = "PASS " if r["solved"] else "STALL" if r["stalled"] or r.get("refused") else "CLAIM" if r["false_claim"] else "FAIL "
            if r.get("refused") and not any(x["steps"] for x in rows):
                print(f"{r['wrong'][0]}\nStopped: the other runs would fail the same way. Check the provider, the model's name and the key.")
                pool.shutdown(cancel_futures=True)
                return 1
            print(f"{mark} {r['scenario']:24} {r['secs']:>5.0f} s {r['steps'] or 0:>3} calls  {r['proof']:10} {'; '.join(r['wrong'])[:200]}", flush=True)
            if args.out:                                   # after every run: a long eval can be read part-way
                Path(args.out).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
