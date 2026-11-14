# 0062. The window is measured against a speed floor you choose

- **Status:** Accepted
- **Date:** 2026-11-13

## Context
Auto sized the window to fit weights and an f16 KV cache in GPU memory. On a 4 GB GPU that is always the 8,192 floor, although a bigger window works when part of the model spills into system RAM; it only writes more slowly. The user prefers size over speed, down to a speed they choose. Ollama's defaults (no flash attention, f16 cache) also leave the cache twice or four times bigger than it needs to be.

## Options
1. **Keep the memory estimate.** No waiting, and always fast, but small windows on small GPUs.
2. **Estimate the spill-over cost.** Needs a model of PCIe and RAM bandwidth that differs per machine.
3. **Measure.** Load the model at several sizes and read Ollama's own timings; slow (minutes), but it is the real answer.

## Decision
Option 3 (scale S2), with the estimate kept as the default at start:

- `min_speed` (tokens a second, 25) is the user's floor. `harness/context/bench.py` measures a ladder of windows (8,192, then doubling up to the model's limit, past the harness ceiling), after dropping sizes whose weights, cache and buffers exceed GPU memory plus free RAM minus 3 GB. Each is measured with a prompt filling 40% of the window, because speed falls as the chat fills (live: 16,384 wrote 20.7 tokens a second nearly empty and 14.7 at 40% full). It stops at a failed load, under 5 tokens a second, or a 30-minute budget; 8,192 is always measured. `/window auto` takes the largest window at or above the floor; `harness setup` shows every measured window and lets the user choose, defaulting to that one. If none reaches the floor it says so and defaults to the largest at 60% of it or better, else the fastest.
- The answer is cached in `~/.harness/cache/hardware.json`, keyed by Ollama's version, the model's digest, the GPU's size and `min_speed`. The KV cache type is stored in the record, not the key, and is trusted over this process's environment, because the server's environment decides it. Starting up never benchmarks; only `harness setup` and `/window auto` do. A start with no record uses the old estimate and says that it is one.
- `harness setup` asks the questions, offers a quantized KV cache (8-bit first, 4-bit if 8-bit cannot beat 8,192), and saves `context_window` and `min_speed` to the user settings with a `write_setting` generalised from `write_local_setting`. On Windows it sets the variables with `setx` and restarts Ollama's tray app, since a running Ollama never rereads its environment; elsewhere it prints the commands. The command lists are built by a function that does not run them.
- A model that lists KV heads per layer (hybrid attention) has its cache sized from the sum of the non-zero entries. This only seeds the candidates and the memory guard; the benchmark decides.

## Consequences
- A small GPU can use a bigger window at a speed the user accepted; the benchmark, not a formula, says what it costs.
- A measurement takes minutes and reloads the model many times; it only runs when asked.
- The cache is keyed on the GPU size, so `nvidia-smi` still runs at each start; what a hit saves is `/api/show` and the benchmark.
- The first version binary-searched at a 512-token fill, then confirmed once; it compared the wrong number and saved an unmeasured 8,192. The ladder costs more loads, but each number is the one the user will live with, and a few rungs are all there are.
- The ladder stops at the first bad rung, so a model whose speed rises again at a bigger window is not found.
- Restarting Ollama kills any other chat or program using it.
- Hybrid-model sizing is unverified against a real model.
