# 0068. An approved plan is built in small steps, and a step counts when a command has proved it

- **Status:** Accepted; the target is not reached yet
- **Date:** 2026-12-17

## Context
The quality bar is a program, not a feeling: in an empty folder, the harness and `qwen3:4b-instruct` build a mini GitHub that works the way Git does inside, and
`scripts/minigit_eval.py` judges it with ten checks, several of them made by `git` itself. A correct 60-line program passes all ten.

Carried out as one request, an approved plan gave 565 lines written in one go, never run, "implemented and tested" in the answer, and 1 of 10 checks. What followed was found one
run at a time: 9 edits in a row refused because the old text wasn't copied exactly; single replies that repeated themselves for 6,000 tokens; plans whose steps were topics
("Data structures"), answered with "I need to implement this" and no file; one unfinished string that broke a file for good; the same empty edit 16 times.

## Decision
- **One step per request.** The harness sends the steps, keeps the todo list, and asks at the end for a check of the whole. Refusing a call, Esc or a failed model server ends the plan.
- **The steps are made small.** One more call to the model, without tools or the chat, turns the plan into `file | what to add | command that proves it` lines. The plan's own steps
  are used when that gives fewer than three usable lines.
- **The model's word isn't used.** A step counts when a command has succeeded after the last change to a file. One where nothing was written or run is sent back; one that isn't
  proved gets one more request; then the plan goes on, and the last check shows what is broken.
- **Edits forgive what is clear and refuse what does harm.** The same lines with other indentation match. The complete new version of one function replaces the function of that name.
  An edit that would leave a working Python file with a syntax error isn't applied. After each change to a Python file the result says whether it parses.
- **Loops are stopped, not only pointed out.** A reply whose end repeats is cut off and the model told, twice per request at most. The same call with the same result four times ends
  the request (`stop_reason` `stuck`); in a plan the step then gets its second try.
- **The direct engine guesses ahead** from text already in the chat (`--spec-type ngram-simple`). The model checks every guess, so the text is the model's own. Measured once per case,
  with a 32K and a 64K window: rewriting code that is in the chat 24 to 175 and 12 to 42 tokens a second; new code unchanged.

## Consequences
- **The bar is not reached.** The best score is still 1 of 10. The steps, the proofs and the stops work; the edits don't: of 75 in the last three runs, 49 sent the same old and new text,
  15 worked, 9 didn't match and 2 were refused as breaking the file. Find-and-replace is the next thing to replace.
- A proof is only as good as its command: one that exits with 0 after printing "File not found" counts, and so does `ls`. Comparing the output with an expected result is the next step.
- Building takes more requests, so with `y` (ask before each change) it asks more often.
- `write_file` isn't guarded like `edit_file`: a whole file can still be replaced by a broken one. `/undo` brings it back.
- The syntax check is for Python only.
