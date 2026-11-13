# 0063. Locks the operating system drops let several terminals share one folder

- **Status:** Accepted
- **Date:** 2026-11-13

## Context
The agent now opens in any folder, so people run it in several terminals at once, often in the same project (scale S5). Four things were shared without any coordination: a chat's log (two writers interleave lines), the monthly audit log (each process cached its last hash, so two forked the chain), the code graph index (a refresh held a write transaction for the whole walk, and the second terminal waited 10 s and failed with "database is locked") and port 8765. A lock that a crash can leave behind is worse than none: the next start refuses for ever.

## Options
1. **A PID in a lock file, checked for liveness.** Cross-platform in appearance, but `os.kill(pid, 0)` on Windows doesn't probe: it terminates the process. Stale PIDs get reused.
2. **A lock file made with `O_EXCL`, plus an age limit** (what the progress journal does). Fine for a short lock; for a chat that lasts hours, an age limit is a guess.
3. **An operating-system lock on an open file** (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere). The system releases it when the process ends, however it ends. Nothing to clean up, nothing to guess.

## Decision
Option 3, in `harness/lockfile.py`: `acquire(path, wait)`, `release(path)`, `is_locked(path)`. It locks the first byte without waiting (`LK_NBLCK`; `LK_LOCK` would retry for 10 s). Inside one process a lock is counted and shared, so a terminal that resumes its own chat is not "another terminal".

- **Chats**: `<chat>.lock` beside the log, taken when the chat is first written or opened and released when the `Chat` is dropped or the session closes. `-c` picks the newest chat that is not locked; asking for a locked one (`find`) raises `ChatLocked`, which says it is open in another terminal. Chat ids gain two hex digits (six, so 16 million a second instead of 65 thousand).
- **Audit log**: each write takes `<month>.lock` (waiting at most 5 s, then writing anyway: the log must never stop the agent), rotates if needed, reads the previous hash from the file's end, and appends. A process-wide thread lock covers writers in one process.
- **Graph**: `update` takes the write lock first (`BEGIN IMMEDIATE`, no wait). The loser returns `{"skipped": True}` and queries the index as it is; in WAL mode readers are never blocked.
- **Web port**: the default port falls back to a free one when taken; a port you chose is an error. (`--web 8765` is indistinguishable from `--web`, so it falls back too.)
- **MCP servers** are cached and started at their first call, so a terminal that never uses one doesn't start it (see the MCP guide).

## Consequences
- A crashed or killed terminal never blocks a chat. A chat open in a closed terminal is free at once.
- Locks are advisory: a program that ignores them (an editor writing the chat file) isn't stopped. They protect the harness from itself.
- A `.lock` file stays beside each chat until the chat is cleaned up; it is empty.
- Network file systems may not honour the locks. The user folder is local by default.
- Two terminals can still both write to one project folder; that is what [worktrees](0050-a-worktree-per-session-removed-only-if-nothing-is-lost.md) are for.
