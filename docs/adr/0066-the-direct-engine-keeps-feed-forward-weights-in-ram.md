# 0066. A direct engine that keeps feed-forward weights, not whole layers, in RAM

- **Status:** Accepted
- **Date:** 2026-12-17

## Context
On a 4 GB GPU, `qwen3:4b-instruct` (2.4 GB of weights) and a 32,768-token window (1.3 GB of 4-bit KV cache) don't quite fit together. Ollama then
runs whole layers on the CPU, and leaves 1 GB of the GPU free as a margin: 18 of 37 layers on the GPU, 9.9 tokens a second with 12,000 tokens in
the chat, slower as it grows.

The user's question: must all the weights be on the GPU? Can only part of them be, to make room for the cache?

A dense model needs every weight for every token, so none can be left out. But the parts of a layer differ. Attention reads the KV cache of the
whole chat for each token; the feed-forward weights (1.55 of the 2.4 GB here) do the same small work however long the chat is. Measured with
`llama-server`, 12,000 tokens in the chat:

| window | placement | writes |
|---|---|---|
| 32K | whole layers in RAM (Ollama's way) | 9.9 tok/s |
| 32K | everything on the GPU | hangs: Windows swaps GPU memory instead of failing |
| 32K | feed-forward weights of 4 / 8 / 12 layers in RAM | 22.7 / 21.6 / 20.3 tok/s |
| 48K | of 28 layers | 15.5 tok/s |
| 64K | of all 36 layers | 13.1 tok/s |
| 64K | whole layers in RAM | 8.5 tok/s |

Ollama's API can force every layer onto the GPU (`num_gpu`) but can't place the parts of a layer. The `llama-server` it ships can (`--n-cpu-ffn`,
and `--n-cpu-moe` for the experts of a mixture-of-experts model).

A second finding on the way: a tool call that a small model got slightly wrong came back from Ollama as an empty reply, with no error (3 of 5 with
`granite4:tiny-h`). `llama-server` writes tool calls under a grammar, so they arrive whole.

## Options
1. **`num_gpu: 99` and a 24K window.** A one-line change and 25 tok/s, but a smaller window, and nothing for anyone whose GPU is smaller still.
2. **Set `LLAMA_ARG_N_CPU_FFN` for the Ollama server.** Global: it would change every model and program that uses that Ollama, and needs a restart.
3. **Run Ollama's `llama-server` ourselves.** Full control of the placement and whole tool calls, for a process to look after.
4. **Ship our own llama.cpp.** A large binary per system to build, sign and update.

## Decision
Option 3, as a setting: `engine`, `"ollama"` (default) or `"direct"`. `harness/providers/engine.py`:

- **Placement is calculated, then checked.** The size of every part comes from Ollama's `/api/show` (names, types and shapes of the tensors). `place` keeps
  the fewest feed-forward layers in RAM that make the rest fit in the free GPU memory, less 100 MB; past that, whole layers. The estimate is within 60 MB
  of what the GPU really held at six sizes. After loading the real use is read back, and with under 40 MB free the engine starts again with 4 layers
  more in RAM, because an overfilled GPU doesn't fail on Windows: it crawls.
- **Nothing to download.** The program and the model file are the ones Ollama already has. `--help` is checked for the switches first, since they are recent
  and Ollama updates itself.
- **The existing OpenAI adapter talks to it**, with the model's own sampling settings (Ollama's `parameters`) sent along, or the model would sample differently.
- **One engine per computer.** Sessions of one process share it and the last to close stops it. Another harness process uses it if the model is the same and the
  window big enough, and Ollama otherwise; an operating-system lock decides who runs it. Ollama is asked to unload its copy of the model first; if it holds
  *another* model, somebody is using that, and the engine steps back.
- **It can't be left behind.** On Windows it is in a job object that ends it when the harness is gone, even killed; on Linux it gets the parent-death signal;
  everywhere it is stopped at exit. Idle for `keep_alive`, it unloads the model itself.
- **It listens on 127.0.0.1 with a random key**, handed over in an environment variable (a command line is readable by other users).
- **Anything wrong means Ollama.** No NVIDIA GPU, an old Ollama, too little RAM, an unknown weight type, three crashes: the reason is said once and Ollama answers.
- Only the conversation's model runs in it. A sub-agent's own model and the fallback model stay with Ollama.
- A project's settings can't turn it on: it starts a program.

## Consequences
- The same weights, prompt and sampling run in both, so answers don't change in kind; only where the arithmetic happens does. Checked, with `qwen3:4b-instruct`
  and a 32K window with a 4-bit cache: the prompts differ only in where `required` stands in a tool's schema, and the samplers not at all. "Look in the code" led to
  looking in 30 of 30 replies, 28 of 30 with Ollama. A Dijkstra in C++ compiled in 3 of 10, and in 3 of 10 with Ollama. Five coding tasks three times each through
  the whole harness: 10 of 15 right in 48 s a task, against 13 of 15 in 159 s (one ran 19 minutes). The first two explain the difference as chance; the samples are small.
- The 4-bit cache itself seems to cost accuracy: with an 8-bit one 6 of 10 of those programs compiled, at 14 tokens a second instead of 29. Not decided here.
- NVIDIA only for now. On Apple silicon the GPU and RAM are one pool, so there is nothing to move.
- `harness setup` and `/window auto` measure Ollama, not this engine; with it on, `auto` is the largest window that keeps the whole model on the GPU.
- The flags belong to Ollama's build of llama.cpp. An update that renames one turns the engine off, with the reason shown, until this is updated.
- Dropped connections are now retryable errors for every provider (they escaped as raw `httpx` errors), which the engine's restart depends on.
