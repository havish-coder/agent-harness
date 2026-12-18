# 0075. The split must carry what the request names, and a Tester writes the proofs the split couldn't

- **Status:** Accepted
- **Date:** 2026-12-18

## Context
With ADR 0074 the Builder sees only its step (owner decision D4). What the step doesn't say, the Builder can't know: on the mini GitHub request, how Git stores an
object or a tree. A split by the 4B model copies the commands but usually not the quoted formats. Section 7 also planned a Tester that writes each step's proof
from the step alone; since ADR 0073 the split already writes a proof for every step, from the whole request.

The owner decided (18 December 2026): E-C, re-split once when something is missing; E-T, the Tester only writes a proof where the split's is missing or can't be judged.

## Decision
- **Coverage** (`plan.missing`): command lines of the request (their first three words, without the description column) and quoted texts of at least 4
  characters (compared on letters and digits only) that appear in no step. If any are missing, the split is asked once more, naming them. The second split is
  taken only if it is accepted and misses fewer. What is still missing is shown with the plan ("From your request, in no step: ..."), before the yes. This
  runs with or without the specialists, so the stage F comparison has the same split on both sides and the setting decides only who builds the steps.
- The split is told to copy each step's commands, formats and names exactly, and a split step may be 1,600 characters (an unsplit plan's step stays at 900).
- **Tester** (specialists on): for a Python step whose proof is missing or not checkable, a clean chat with the step only answers `command | expected`; the first
  line that the harness can run and judge (ADR 0073's forms) replaces the step's proof. At most 4 calls; otherwise the step stays as it was. It runs before the
  plan question, so its commands are shown and approved with the plan (D2).

## Consequences
- When something is missing, the wait for the plan question roughly doubles (one more split).
- The comparison is by words, not meaning: a format the model rewrote (`\x00` for `\0`) counts as missing, and a command counts as covered when its first three words appear anywhere.
- A Tester that can't keep the format costs 4 calls for that step and changes nothing.
