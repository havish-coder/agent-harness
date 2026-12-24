"""Scale S5: a lock the operating system drops when the process dies, so a crashed terminal never leaves one behind.

`acquire(path)` opens the file and locks its first byte (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere); the lock lasts until
`release(path)` or until the process ends, however it ends. Never test "is that process alive" with `os.kill(pid, 0)`: on Windows it
doesn't probe, it terminates the process. Inside one process a lock is shared (counted), so a chat can be opened twice by the same
terminal (`/resume` of the chat you are in) without being "open in another terminal".
"""
import os
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def _lock(f) -> None:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)       # LK_NBLCK fails at once; LK_LOCK would retry for 10 s
else:
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

_held: dict[str, list] = {}        # path -> [open file, how many times this process took it]


def acquire(path: Path, wait: float = 0.0) -> bool:
    """Take the lock on `path` (made if missing), waiting up to `wait` seconds. False: another process has it."""
    key = str(Path(path).resolve())
    if key in _held:
        _held[key][1] += 1
        return True
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")                                    # noqa: SIM115 (kept open: closing it is what unlocks)
    deadline = time.monotonic() + wait
    while True:
        try:
            f.seek(0)                                        # always the same byte, whatever the file holds
            _lock(f)
            _held[key] = [f, 1]
            return True
        except OSError:
            if time.monotonic() >= deadline:
                f.close()
                return False
            time.sleep(0.02)


def release(path: Path) -> None:
    key = str(Path(path).resolve())
    entry = _held.get(key)
    if entry is not None:
        entry[1] -= 1
        if entry[1] <= 0:
            del _held[key]
            entry[0].close()


def is_locked(path: Path) -> bool:
    """Does another process hold it? (This process holding it doesn't count.)"""
    if not Path(path).exists() or str(Path(path).resolve()) in _held:
        return False
    if not acquire(path):
        return True
    release(path)
    return False
