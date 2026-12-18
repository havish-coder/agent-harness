# 0073. The harness runs each step's proof itself, and undoes a step that breaks what worked

- **Status:** Accepted
- **Date:** 2026-12-18

## Context
ADR 0068 counts a plan step as done when "a command succeeded after the last change". The model chose that command and judged its output. In the kept mini GitHub attempts this let broken steps through:

- `hash-object` printed "File file.txt not found" and exited 0, so the step counted as proved.
- The step `add` was "proved" with `ls file.txt`, which says nothing about `add`.
- A later step could break an earlier one, and nothing noticed until the final score (1/10 at best).

The owner decided four things for this stage: one yes covers the plan's proof commands, and is asked again after a web read (D2); a step is undone only for real damage: a file that no longer parses, or a
proved step that fails now (D3). A review of the first design found that Esc, Ctrl+C or the page's Stop during the split or a proof could leave "accept file edits" on, or end the terminal session.

## Decision
- **The split asks for what to expect.** A step line is `file | what to add | command | expected`, and the split happens before the plan question. The question shows each step with its command and
  expectation, so one yes covers both (`harness/plan.py`, `Session.plan_choice`).
- **Only one plain command form is run**: `python FILE.py ARG...`, joined with `&&`. FILE.py is a file of the plan; the arguments are plain words. The shell reader checks the form, then the harness runs
  `sys.executable` on the words with no shell (`harness/proofs.py: split_command`). Any other form keeps ADR 0068's check.
- **The harness judges.** The forms are `prints TEXT`, `prints an id`, `creates PATH` and `page shows TEXT` (the harness picks the port). A run fails whatever was expected on a non-zero exit, a 15 s timeout,
  a Traceback, or refusal words in the output. Each check runs in a fresh temporary folder that holds the plan's `.py` files and fixed fixtures, with `HOME` and the temp folders inside it. The earlier proofs
  that exited 0 run first.
- **Verdicts drive the loop.** `failed` or `broke step N` sends the step back once with the real, redacted output. After the last try, a step that broke a proved step or left a file that no longer parses
  is put back from an in-memory copy, recorded in the file history as `proof-undo`. A table follows the last check.
- **The yes is narrow.** A proof goes through `Permissions.decide` and the hooks like any command. Only a plain `CHANGES` ask for a command the yes showed is answered by it, and only while
  `Taint.reads` hasn't grown: web and external reads, and in a folder you haven't trusted file and command reads too (the rule that pauses broad approvals). There, nearly every proof asks. A deny stops the plan, and so does a no. Each run is a `proof` event and an audit line.
- **One cancel path.** `run_turn` is a loop with one key-watching block per request, covering the agent, the plan question, the split and the proofs. Esc, Ctrl+C, the page's Stop or an unexpected error
  calls `stop_steps`, which ends accept-edits. The terminal loop and the web server catch Ctrl+C as a backstop.

## Consequences
- Python projects only. Other languages keep the model-chosen proof.
- A proof is only as strict as the expectation the model wrote, and a step with an expectation the harness can't read is "not checkable".
- False failures are possible: refusal words anywhere in the output (a commit message "fix error"), and a helper module the steps don't name, which isn't copied. Each costs one retry, not an undo.
- An undo leaves a file the step created. Esc and Stop are seen when the running command ends (up to 15 s), because `Popen.wait` can't be interrupted on Windows.
- The run is tidy, not a sandbox: the program the user approved can still reach the disk and the network.
- Every check re-runs the earlier proofs: about one Python start per earlier step.
