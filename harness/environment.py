"""Facts about this machine for the prompt's Environment section (upgrade U17): Python, node, git, ollama and the models Ollama has.

A model that doesn't know what is installed searches the web for it. These few lines are probed once a day (cached), never raise,
and leave out what isn't there.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

from harness import config, programs

TOOLS = ("node", "git", "ollama")
TTL = 24 * 3600
DEFAULT_URL = "http://localhost:11434"
VERSION = re.compile(r"\d+(?:\.\d+)+")


def version(name: str) -> str | None:
    """The tool's version, or None when it isn't installed or won't say (3 s)."""
    found = programs.find(name)
    if not found:
        return None
    try:
        done = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=3)
        found = VERSION.search(done.stdout + done.stderr)
        return found[0] if found else "installed"
    except Exception:
        return None


def models(base_url: str) -> list[str]:
    """The model names an Ollama server at base_url has (1 s); [] when it doesn't answer."""
    try:
        with urlopen(base_url.rstrip("/") + "/api/tags", timeout=1) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except Exception:
        return []


def gather(base_url: str, provider: str) -> dict:
    with ThreadPoolExecutor(max_workers=len(TOOLS) + 1) as pool:
        found = {n: pool.submit(version, n) for n in TOOLS}
        tags = pool.submit(models, base_url) if provider == "ollama" or programs.find("ollama") else None
        return {"tools": {n: f.result() for n, f in found.items() if f.result()}, "models": tags.result() if tags else []}


def probe(base_url: str | None, model: str, provider: str = "ollama", cache: Path | None = None) -> str:
    """Lines for the Environment section; "" when there is nothing to say. Never raises."""
    try:
        base_url = base_url or DEFAULT_URL
        cache = cache or config.USER_DIR / "cache" / "environment.json"
        key = hashlib.sha256(f"{os.environ.get('PATH', '')}|{base_url}|{provider}".encode()).hexdigest()[:16]
        facts = None
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved["key"] == key and time.time() - saved["time"] < TTL:
                facts = saved["facts"]
        except Exception:
            pass
        if facts is None:
            facts = gather(base_url, provider)
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps({"key": key, "time": time.time(), "facts": facts}), encoding="utf-8")
            except OSError:
                pass
        lines = [f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"]
        lines += [f"{n} {v}" for n, v in facts["tools"].items()]
        out = ["Installed: " + ", ".join(lines)]
        if facts["models"]:
            names = [m + (" (you are running on it)" if m == model else "") for m in facts["models"]]
            out.append("Ollama models: " + ", ".join(names))
        return "\n".join(out)
    except Exception:
        return ""
