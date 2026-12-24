"""Which cloud models answer right now? Asks each one for a single small tool call and prints how long it took, fastest first.

    python scripts/model_speed.py nvidia ORG/MODEL ORG/MODEL ...      [--wait 30]

A free service is sometimes silent for minutes on one model and quick on the next. The key is the one saved with /key (or in the environment).
"""
import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.config import load_dotenv  # noqa: E402
from harness.messages import Message, Reply  # noqa: E402
from harness.providers.base import ProviderError  # noqa: E402
from harness.providers.factory import OPENAI_COMPATIBLE, make_provider  # noqa: E402

TOOL = {"name": "read_file", "description": "Read a file.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}


def ask(provider, wait: float) -> tuple[float, str]:
    """(seconds, what came back). A server that sends nothing for `wait` seconds is given up."""
    provider.stall, provider.wait = wait, httpx.Timeout(wait, connect=10)
    start = time.monotonic()
    try:
        reply = next(x for x in provider.stream([Message.user("Call read_file on notes.txt.")], [TOOL]) if isinstance(x, Reply))
        said = "ok, called the tool" if reply.message.tool_calls else "answered, but did NOT call the tool"
    except ProviderError as e:
        said = f"no: {str(e)[:110]}"
    return time.monotonic() - start, said


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("provider", choices=list(OPENAI_COMPATIBLE))
    ap.add_argument("models", nargs="+")
    ap.add_argument("--wait", type=float, default=30, help="seconds of silence before a model is given up")
    args = ap.parse_args(argv)
    load_dotenv(ROOT)
    try:
        providers = [make_provider(args.provider, m, max_output_tokens=1000) for m in args.models]
    except ProviderError as e:
        print(e)
        return 1
    with ThreadPoolExecutor(3) as pool:
        rows = list(zip(args.models, pool.map(lambda p: ask(p, args.wait), providers), strict=True))
    for model, (secs, said) in sorted(rows, key=lambda r: (not r[1][1].startswith("ok"), r[1][0])):
        print(f"{secs:6.1f} s  {model:44} {said}")
    return 0 if any(said.startswith("ok") for _, (_, said) in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
