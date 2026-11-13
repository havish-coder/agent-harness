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

- `min_speed` (tokens a second, 25) is the user's floor. `harness/context/bench.py` binary-searches window sizes in steps of 8,192 (up to the model's limit, past the harness ceiling) for the largest that keeps it, after dropping sizes whose weights, cache and buffers exceed GPU memory plus free RAM minus 3 GB. It confirms the winner with a prompt filling 40% of the window and steps down while that is too slow. Never below 8,192; a failed load counts as too slow.
- The answer is cached in `~/.harness/cache/hardware.json`, keyed by Ollama's version, the model's digest, the GPU's size and `min_speed`. The KV cache type is stored in the record, not the key, and is trusted over this process's environment, because the server's environment decides it. Starting up never benchmarks; only `harness setup` and `/window auto` do. A start with no record uses the old estimate and says that it is one.
- `harness setup` asks the questions, offers a quantized KV cache (8-bit first, 4-bit if 8-bit cannot beat 8,192), and saves `context_window` and `min_speed` to the user settings with a `write_setting` generalised from `write_local_setting`. On Windows it sets the variables with `setx` and restarts Ollama's tray app, since a running Ollama never rereads its environment; elsewhere it prints the commands. The command lists are built by a function that does not run them.
- A model that lists KV heads per layer (hybrid attention) has its cache sized from the sum of the non-zero entries. This only seeds the candidates and the memory guard; the benchmark decides.

## Consequences
- A small GPU can use a bigger window at a speed the user accepted; the benchmark, not a formula, says what it costs.
- A measurement takes minutes and reloads the model many times; it only runs when asked.
- The cache is keyed on the GPU size, so `nvidia-smi` still runs at each start; what a hit saves is `/api/show` and the benchmark.
- Speed is assumed to fall as the window grows (that is what makes a binary search valid); a model that breaks this may get a smaller window than it could run.
- Restarting Ollama kills any other chat or program using it.
- Hybrid-model sizing is unverified against a real model.
