# 0080. A batch of sub-agent jobs runs in turn, and each answer is checked against its schema

- **Status:** Accepted (the jobs of a batch work side by side on a cloud model since [0084](0084-sub-agents-work-side-by-side-on-a-cloud-model.md))
- **Date:** 2026-12-20

## Context
`delegate` (ADR 0045) gives one job to one sub-agent and returns free text. Openclaw's "swarm" runs many child agents from a script, in
parallel, and each child must return JSON that matches a schema or it counts as failed. It caps children per group, results per child and
spawns over a group's lifetime. We studied it on 2026-12-19 (`OPENCLAW-RESEARCH.md`, a local file).

Running children in parallel here would break three things that exist on purpose:
- **The model lock.** A request holds `gpu_lock` (`Session.exclusive`). A worker thread that needs it while the main thread waits for the
  workers deadlocks.
- **The read record.** `delegate` swaps `ws.reads`, so a sub-agent's reads don't count as the parent's. Its comment says the swap is safe
  because delegation never runs in parallel.
- **Approvals.** The terminal reads one answer at a time, and the web page has one question slot.

A local 4 GB GPU also runs one model at a time, so threads would buy nothing there.

## Options
1. **Parallel threads, with per-thread reads, a lock-free model path and an approval queue.** Real speed on cloud models, but it changes
   three mechanisms that work today.
2. **One call, jobs run in turn, answers checked.** It keeps everything as it is, and adds what doesn't need parallelism: several jobs per
   call, structured answers and caps.
3. **Nothing new.** The model can already call `delegate` several times.

## Decision
Option 2: `delegate_batch(jobs)`.
- **Jobs:** each is `{agent, task, schema?}`, at most 6 per call. They run one after another through the same path as `delegate`, so
  permissions, hooks, limits, cost and taint are unchanged.
- **Schemas:** a job with a schema is asked to end with only a JSON object. The harness takes it from a ```json block or the first object
  that parses, and checks it with a small stdlib validator: types, required, properties, items, enum, nested. A mismatch gets one retry
  with the error; after that the job is an error entry. The others are kept, and nothing is re-run automatically.
- **No `structured_output` tool:** small models rarely call tools that only report, so the answer's own JSON is the one path.
- **Caps:** 12 sub-agent runs per request (a retry counts), each schema within 500 characters, and results within 6,000 characters in all.
  The tool registry moves results over 8,000 characters to a file, which would break the JSON.
- **Depth:** stays one. Sub-agents get neither `delegate` nor `delegate_batch`.
- **Fencing:** if any child read untrusted content, the whole list is fenced.

## Consequences
- The model gets structured answers it can rely on for *shape*. On 2026-12-20, qwen3:4b-instruct gave schema-valid objects for 2 of 3
  jobs in each of two runs, but the function names were invented. A check of shape is not a check of truth.
- A batch takes as long as its jobs one after another. On a cloud model, option 1 would be faster. It stays possible if the model lock,
  the read record and approvals are made thread-safe first.
- One fence for the whole list also marks the clean answers in it as untrusted. That is safe in the direction that matters, but coarser
  than it could be.
