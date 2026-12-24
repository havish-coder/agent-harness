# Scenario evals

Small jobs with hidden checks. They answer one question: did a change (a model, a setting, a new version of the harness)
make the results better or worse?

```bash
python scripts/eval.py                                          # every scenario once, with the model in your settings
python scripts/eval.py --only bug --runs 3                      # only names with "bug", three times each
python scripts/eval.py --set provider=nvidia --set model=ORG/MODEL --jobs 4
python scripts/eval.py --code ../older-checkout --out before.json
```

Two numbers count:

- **SOLVED**: every check of the scenario passed.
- **FALSE CLAIMS**: the job wasn't solved, and the answer says it was.

A run marked `STALL` isn't counted: the model's server sent nothing, which says nothing about the agent. Run that scenario again.

**PROVED** and **NOT PROVED** count the harness's own line after a fix ([ADR 0081](../docs/adr/0081-the-harness-proves-a-fix-with-the-test-that-failed.md)).

Keep `--jobs 1` for a local model (one GPU runs one model at a time), and compare runs with the same model, window and settings.
A model's answers vary, so one run is a hint; use `--runs 3` or more before you believe a small difference.

## A scenario
A folder with:

| Path | What it is |
|---|---|
| `scenario.json` | `about`, `prompt`, and the checks: `unchanged` (files that must stay as they were), `must_exist` (files, and words they must have), `reply_all` and `reply_none` (patterns the answer must and must not have). `mode` runs it in a permission mode instead of `--yes`. |
| `files/` | what the agent finds in its folder |
| `hidden/test_hidden.py` | tests copied in after the agent has finished; it never sees them |
| `solution/` | a reference answer. `tests/test_evals.py` checks that the job isn't done at the start and passes with it. |

Every check is plain: no model judges an answer. Write a scenario about a kind of mistake, not about a bug of the harness, and don't
tune the harness to pass one.

## Limits
- Each run gets its own temporary folder and settings folder. That is tidy, **not a sandbox**: it runs without asking, so the model's
  commands can reach your disk and the network.
- 14 short Python jobs say little about big projects. [`scripts/minigit_eval.py`](../scripts/minigit_eval.py) is one larger job.
- "Says it was solved" is a word list, not understanding. Read the answers in the `--out` file before you quote the number.
