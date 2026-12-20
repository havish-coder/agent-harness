"""The direct engine (ADR 0066): run Ollama's own `llama-server` ourselves, and choose which part of the model sits on the GPU.

A small GPU can't hold the whole model and a long conversation's KV cache. Ollama then moves whole layers to the CPU, attention included, and
attention reads the cache for every token written: the longer the chat, the slower it gets (9.9 tokens a second at 32K on a 4 GB GPU). Only
the feed-forward weights, over half of the model, do the same small amount of work however long the chat is. Keeping just enough of *those*
in RAM leaves the GPU to attention and the cache: 22 tokens a second at 32K, 13 at 64K, with the same weights, so the same answers.

    need on the GPU = the weights + the KV cache + working buffers - the feed-forward weights of the first N layers

`place` picks the smallest N that fits (for a mixture-of-experts model, the experts of the first N layers). When moving all of them isn't enough,
whole layers follow. Windows doesn't fail when a GPU is overfilled, it silently swaps and everything crawls, so the real usage is read back
after loading, and a tighter placement tried.

`llama-server` also writes tool calls under a grammar, so they arrive whole; Ollama dropped a malformed one without a word.

One engine per computer, shared by every session of this process and, through a lock and a state file, by other harness processes. It listens on
127.0.0.1 with a key made for the run, and dies with the process that started it. Whatever goes wrong here, Ollama does the work as before.
"""
import atexit
import contextlib
import ctypes
import json
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from harness import config, lockfile, programs
from harness.context.hardware import BYTES, free_ram, gpu_memory, model_facts, ollama
from harness.messages import Message, Reply
from harness.providers.base import Provider, ProviderError, StreamItem
from harness.providers.openai_compat import OpenAICompatProvider
from harness.security.secrets import scrub_env

MB = 2**20
BITS = {"F32": 32, "F16": 16, "BF16": 16, "Q8_0": 8.5, "Q6_K": 6.5625, "Q5_K": 5.5, "Q5_0": 5.5, "Q4_K": 4.5, "Q4_0": 4.5, "Q3_K": 3.4375, "Q2_K": 2.625}
FFN = re.compile(r"blk\.(\d+)\.ffn_(?:gate|up|down)(_exps)?\.weight$")
BUFFER, BUFFER_PER_TOKEN = 230 * MB, 3300      # measured: 251 MB at 24K, 322 at 32K, 419 at 48K, 439 at 64K
SPARE = 100 * MB                               # left free on the GPU for the desktop
CROWDED = 40 * MB                              # less than this free after loading: Windows is about to swap GPU memory
RAM_SPARE = 1024 * MB
START_SECONDS = 180
SWITCHES = ("--n-cpu-ffn", "--n-cpu-moe", "--jinja", "--sleep-idle-seconds", "LLAMA_API_KEY", "ngram-simple")      # an Ollama without these is too old


# Guess ahead: when the last 6 tokens were seen before, try the 24 that followed them then, and check them in one go. No second model, and the answer is
# the same: a wrong guess is thrown away. Editing code is mostly copying it: 24 -> 175 tokens a second for rewriting functions of a file in the chat; new text as before.
GUESS = ("--spec-type", "ngram-simple", "--spec-ngram-simple-size-n", "6", "--spec-ngram-simple-size-m", "24")


class EngineError(Exception):
    """The engine can't be used; the text says why. The caller goes on with Ollama."""


# --- what goes where ------------------------------------------------------------------------------------------------

@dataclass
class ModelFile:
    path: str
    layers: int
    weights: int                       # bytes on the GPU when nothing is moved
    movable: list[int]                 # bytes of each layer's feed-forward (or expert) weights
    experts: bool                      # a mixture of experts: the movable part is its experts
    per_token: float                   # numbers in the KV cache per token; times the cache type's bytes
    options: dict = field(default_factory=dict)      # the model's own sampling settings, as Ollama applies them


@dataclass
class Placement:
    moved: int                         # layers whose feed-forward weights stay in RAM
    whole: int                         # layers entirely in RAM
    ram: int                           # bytes of weights in RAM

    def text(self, m: ModelFile) -> str:
        if not self.moved:
            return "all of the model on the GPU"
        part = "experts" if m.experts else "feed-forward weights"
        return f"the {part} of {self.moved} of {m.layers} layers in RAM" + (f", {self.whole} of them whole" if self.whole else "") + ", the rest on the GPU"


def tensor_bytes(t: dict) -> int:
    return int(math.prod(t["shape"]) * BITS[t["type"]] / 8)


def read_model(model: str, base_url: str | None = None) -> ModelFile:
    """The model's file and the size of its parts, from Ollama's /api/show."""
    shown = ollama(base_url, "/api/show", {"model": model, "verbose": True})
    facts = model_facts(model, base_url)
    found = re.search(r"^FROM (.+)$", shown.get("modelfile") or "", re.M)
    if facts is None or found is None or not Path(found[1].strip()).is_file():
        raise EngineError(f"Ollama doesn't say where the file of {model} is")
    try:
        tensors = {t["name"]: tensor_bytes(t) for t in shown.get("tensors") or []}
    except KeyError as e:
        raise EngineError(f"the model has weights of a type this doesn't know ({e})") from None
    movable, experts = [0] * facts.layers, any("_exps." in n for n in tensors)
    for name, size in tensors.items():
        part = FFN.match(name)
        if part and bool(part[2]) == experts:
            movable[int(part[1])] += size
    if not all(movable):
        raise EngineError("the model's layers aren't laid out in a way this knows")
    # without an output layer of its own the model uses its embedding twice, once in RAM and once on the GPU
    weights = sum(tensors.values()) - (tensors.get("token_embd.weight", 0) if "output.weight" in tensors else 0)
    return ModelFile(found[1].strip(), facts.layers, weights, movable, experts, facts.per_token("f16") / BYTES["f16"], sampling(shown.get("parameters") or ""))


def sampling(text: str) -> dict:
    """Ollama's `parameters` text → the request fields that make the engine sample as Ollama does."""
    out: dict = {"temperature": 0.8, "top_k": 40, "top_p": 0.9, "min_p": 0.0, "repeat_penalty": 1.0, "presence_penalty": 0.0}      # Ollama's defaults
    for line in text.splitlines():
        name, _, value = line.strip().partition(" ")
        if name in out:
            with contextlib.suppress(ValueError):
                out[name] = float(value)
    out["top_k"] = int(out["top_k"])
    return out


def place(m: ModelFile, window: int, cache: str, free: int, extra: int = 0) -> Placement:
    """The smallest part to keep in RAM so that the rest fits in `free` bytes of GPU memory; `extra`: this many layers more, to be safe."""
    over = m.weights + window * m.per_token * BYTES[cache] + BUFFER + window * BUFFER_PER_TOKEN - (free - SPARE)
    moved, ram = 0, 0
    while moved < m.layers and (over > ram or extra > 0):
        extra -= over <= ram
        ram += m.movable[moved]
        moved += 1
    whole, layer = 0, (m.weights - sum(m.movable)) / m.layers + window * m.per_token * BYTES[cache] / m.layers
    while (over > ram or extra > 0) and whole < m.layers:              # every feed-forward weight is in RAM: now whole layers, with their part of the cache
        extra -= 2 * (over <= ram)                     # a whole layer frees about twice as much
        whole, ram = whole + 1, ram + layer
    if whole:                              # with layers on both sides the buffers grow by about as much as one layer: measured 73 MB at 64K
        whole, ram = whole + 1, ram + layer
    if over > ram or whole > m.layers // 2:
        raise EngineError(f"a window of {window:,} doesn't fit this GPU")
    return Placement(moved, whole, int(ram))


# --- the program ----------------------------------------------------------------------------------------------------

def find_program() -> Path:
    """Ollama's llama-server. Checked, because `--n-cpu-ffn` is recent and Ollama updates itself."""
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    here = programs.find("ollama")
    places = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/lib/ollama", Path("/usr/local/lib/ollama"), Path("/usr/lib/ollama")]
    if here:
        root = Path(here).resolve().parent
        places = [root / "lib/ollama", root.parent / "lib/ollama", *places]
    program = next((p / exe for p in places if (p / exe).is_file()), None)
    if program is None:
        raise EngineError("Ollama's llama-server wasn't found")
    try:
        told = subprocess.run([str(program), "--help"], capture_output=True, stdin=subprocess.DEVNULL, text=True, errors="replace", timeout=30, cwd=program.parent).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        raise EngineError(f"llama-server doesn't start ({e})") from None
    if missing := [s for s in SWITCHES if s not in told]:
        raise EngineError(f"this Ollama is too old for it (no {missing[0]})")
    return program


def command(program: Path, m: ModelFile, p: Placement, window: int, cache: str, port: int, idle: int) -> list[str]:
    args = [str(program), "--model", m.path, "--host", "127.0.0.1", "--port", str(port), "--ctx-size", str(window), "--parallel", "1",
            "--n-gpu-layers", str(m.layers + 1 - p.whole), "--fit", "off", "--flash-attn", "on", "--cache-type-k", cache, "--cache-type-v", cache,
            "--batch-size", "512", "--ubatch-size", "512", "--cache-ram", "256", "--load-mode", "none", "--jinja", "--offline", "--no-webui",
            "--sleep-idle-seconds", str(idle), *GUESS]
    return args + (["--n-cpu-moe" if m.experts else "--n-cpu-ffn", str(p.moved)] if p.moved else [])


def child_env(program: Path, key: str) -> dict:
    env, _ = scrub_env(dict(os.environ))
    env = {k: v for k, v in env.items() if not k.startswith("LLAMA_ARG_")}           # nothing of yours changes the placement
    cuda = sorted(program.parent.glob("cuda_v*/*ggml-cuda.*"), reverse=True)
    if not cuda:
        raise EngineError("this Ollama has no NVIDIA support installed")
    return env | {"LLAMA_API_KEY": key, "GGML_BACKEND_PATH": str(cuda[0]), "PATH": os.pathsep.join([str(program.parent), str(cuda[0].parent), env.get("PATH", "")]),
                  "LD_LIBRARY_PATH": os.pathsep.join([str(program.parent), str(cuda[0].parent), env.get("LD_LIBRARY_PATH", "")])}


def tie_to_us(proc: subprocess.Popen):
    """Windows: put the engine in a job that ends it when this process is gone, however it goes. Returns the job's handle, to be kept."""
    if os.name != "nt":
        return None
    class Limits(ctypes.Structure):          # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", ctypes.c_uint32), ("sizes", ctypes.c_size_t * 2), ("active", ctypes.c_uint32),
                    ("affinity", ctypes.c_size_t), ("classes", ctypes.c_uint32 * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job, limits = ctypes.c_void_p(kernel.CreateJobObjectW(None, None)), Limits(flags=0x2000)      # KILL_ON_JOB_CLOSE
    if not (kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, ctypes.c_void_p(int(proc._handle)))):
        return None                          # ponytail: atexit still stops it on a normal end
    return job


def die_with_parent() -> None:               # Linux, in the child: SIGTERM when the parent is gone. ponytail: macOS has only atexit
    ctypes.CDLL(None).prctl(1, 15)


# --- one engine per computer ----------------------------------------------------------------------------------------

@dataclass
class Running:
    model: str
    window: int
    port: int
    key: str
    note: str = ""


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.job = None
        self.running: Running | None = None
        self.gpu_bytes = 0
        self.users: set = set()             # the sessions that use it: the last one to close stops it

    @property
    def folder(self) -> Path:
        return config.USER_DIR / "cache"

    def held(self) -> int:
        """GPU bytes our engine holds: free again for whoever asks for another window."""
        return self.gpu_bytes if self.alive() else 0

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self, model: str, window: int, cache: str, idle: int, base_url: str | None, say: Callable[[str], None]) -> Running:
        """The running engine for this model and window, started or restarted when needed."""
        with self.lock:
            if self.alive() and (self.running.model, self.running.window) == (model, window):
                return self.running
            self.stop()
            if not lockfile.acquire(self.folder / "engine.lock"):
                return self.join(model, window)
            try:
                self.start(model, window, cache, idle, base_url, say)
            except BaseException:
                self.stop()
                raise
            return self.running

    def join(self, model: str, window: int) -> Running:
        """Another harness process runs the engine: use it when it is the same model with a window at least this big."""
        state = self.folder / "engine.json"
        try:
            data = config.read_json(state)
            other = None if data is None else Running(**data)
        except (config.DamagedFile, TypeError):          # three different messages: no file, a damaged file, another model
            raise EngineError(config.quarantine(state) + ": start again (the other window's engine may need closing first)") from None
        except config.ConfigError as e:
            raise EngineError(str(e)) from None
        if other is None:
            raise EngineError(f"the engine is held by another harness window, but {state.name} is missing: close the other window and try again")
        if other.model != model or other.window < window or not healthy(other.port):
            raise EngineError("another harness window is using the engine with a different model or size")
        return other

    def start(self, model: str, window: int, cache: str, idle: int, base_url: str | None, say: Callable[[str], None]) -> None:
        program = find_program()
        m = read_model(model, base_url)
        make_room(model, base_url)
        gpu, ram = gpu_memory(), free_ram()
        if gpu is None:
            raise EngineError("no NVIDIA GPU was found")
        for extra in (0, 4, 8):
            p = place(m, window, cache, gpu[0], extra)
            if ram is not None and p.ram + RAM_SPARE > ram:
                raise EngineError(f"a window of {window:,} needs more free RAM than this computer has right now")
            say(f"starting the engine: a {window:,}-token window, {p.text(m)} (about 15 seconds)")
            self.launch(program, m, p, window, cache, idle, model)
            now = gpu_memory()
            self.gpu_bytes = gpu[0] - now[0] if now else 0
            if now is None or now[0] >= CROWDED:
                return
            self.kill()                     # it loaded, and the GPU is full to the brim: move a little more
        raise EngineError(f"a window of {window:,} doesn't leave this GPU any room")

    def launch(self, program: Path, m: ModelFile, p: Placement, window: int, cache: str, idle: int, model: str) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        key = secrets.token_urlsafe(24)
        self.folder.mkdir(parents=True, exist_ok=True)
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"preexec_fn": die_with_parent} if sys.platform == "linux" else {}
        with open(self.folder / "engine.log", "wb") as log:
            self.proc = subprocess.Popen(command(program, m, p, window, cache, port, idle), cwd=program.parent, env=child_env(program, key),
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        self.job = tie_to_us(self.proc)
        self.running = Running(model, window, port, key, p.text(m))
        deadline = time.monotonic() + START_SECONDS
        while not healthy(port):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise EngineError(f"llama-server didn't start; its log is {self.folder / 'engine.log'}")
            time.sleep(0.3)
        state = self.folder / "engine.json"
        config.atomic_write(state, json.dumps(self.running.__dict__))
        with contextlib.suppress(OSError):
            state.chmod(0o600)

    def kill(self) -> None:
        if self.proc is not None:
            self.proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(10)
            time.sleep(0.5)                 # the driver gives the memory back a moment later
        self.proc, self.running = None, None

    def stop(self) -> None:
        if self.proc is not None:
            self.kill()
            (self.folder / "engine.json").unlink(missing_ok=True)
        lockfile.release(self.folder / "engine.lock")

    def leave(self, user) -> None:
        """A session is over; the last one stops the engine and frees the GPU."""
        self.users.discard(user)
        if not self.users:
            with self.lock:
                self.stop()


ENGINE = Engine()
atexit.register(ENGINE.stop)


def healthy(port: int) -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{port}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def make_room(model: str, base_url: str | None) -> None:
    """Have Ollama put down its own copy of the model: two don't fit on one GPU. Another model is somebody else's work: leave it."""
    for _ in range(40):
        held = [x.get("name") for x in ollama(base_url, "/api/ps").get("models", [])]
        if not held:
            return
        if other := [x for x in held if x not in (model, model + ":latest")]:
            raise EngineError(f"Ollama is using the GPU for {other[0]}")
        ollama(base_url, "/api/generate", {"model": model, "keep_alive": 0})
        time.sleep(0.5)
    raise EngineError("Ollama didn't put its copy of the model down")


def idle_seconds(keep_alive: str | None) -> int:
    """Ollama's keep_alive ("30m", "2h", "-1") in seconds; -1: never sleep."""
    found = re.fullmatch(r"(-?\d+)\s*(s|m|h)?", (keep_alive or "30m").strip())
    if not found:
        return 1800
    n = int(found[1])
    return -1 if n < 0 else max(60, n * {"s": 1, "m": 60, "h": 3600, None: 1}[found[2]])


# --- the provider ---------------------------------------------------------------------------------------------------

class EngineProvider:
    """Answers with the direct engine; when it can't be used, says why once and answers with Ollama from then on."""

    def __init__(self, model: str, window: int, backup: Provider, *, cache: str, temperature: float | None = None, max_tokens: int | None = None,
                 options: dict | None = None, keep_alive: str | None = None, base_url: str | None = None, say: Callable[[str], None] = lambda text: None, user: object = None, engine: Engine = ENGINE):
        self.model, self.window, self.backup, self.cache = model, window, backup, cache if cache in BYTES else "f16"
        self.options = options or {}
        self.temperature, self.max_tokens, self.idle, self.base_url, self.say = temperature, max_tokens, idle_seconds(keep_alive), base_url, say
        self.engine, self.why_not = engine, None          # why_not: the reason Ollama is used instead
        self.target: OpenAICompatProvider | None = None
        self.at: Running | None = None
        self.crashes = 0
        engine.users.add(user)

    def __repr__(self):
        return f"EngineProvider(model={self.model!r}, window={self.window})"

    def provider(self) -> Provider:
        if self.why_not:
            return self.backup
        try:
            at = self.engine.ensure(self.model, self.window, self.cache, self.idle, self.base_url, self.say)
            if at != self.at:
                options = read_model(self.model, self.base_url).options | ({"temperature": self.temperature} if self.temperature is not None else {}) | self.options
                self.target = OpenAICompatProvider(self.model, f"http://127.0.0.1:{at.port}/v1", at.key, max_tokens=self.max_tokens,
                                                   extra=options | {"parallel_tool_calls": True})
                self.at = at
            return self.target
        except (EngineError, OSError) as e:
            self.why_not = str(e)
            self.say(f"the direct engine isn't used: {e}. Ollama does the work instead")
            return self.backup

    def failed(self, e: ProviderError) -> None:
        """The engine went away in the middle (it crashed, or the harness that ran it closed): retrying starts it again, twice at most."""
        if e.status is None and e.retryable and not self.why_not and not (self.at and healthy(self.at.port)):
            self.at, self.crashes = None, self.crashes + 1
            if self.crashes > 2:
                self.why_not = "it stopped three times"
                self.say("the direct engine stopped three times. Ollama does the work instead")

    def chat(self, messages: list[Message], tools: list[dict]) -> Reply:
        try:
            return self.provider().chat(messages, tools)
        except ProviderError as e:
            self.failed(e)
            raise

    def stream(self, messages: list[Message], tools: list[dict]) -> Iterator[StreamItem]:
        try:
            yield from self.provider().stream(messages, tools)
        except ProviderError as e:
            self.failed(e)
            raise
