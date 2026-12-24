# 0081. The harness proves a fix with the test that failed

- **Status:** Accepted
- **Date:** 2026-12-24

## Context
A model that says "fixed, all tests pass" may not have run them, or may have changed the test. ADR 0073 has the harness check each step of an
approved plan, but an ordinary request ("the tests fail, fix it") had only a reminder: *you changed files but didn't run them*. Any command that
exited 0 satisfied it, `ls` included.

Another agent we read about, Ouro, gives the model a `prove_fix` tool and holds back the first change to existing code until a test has failed. We
considered the same, and decided against it: our own measurements say the 4B model rarely calls a tool that only reports (ADR 0042: almost no todo list was written unasked), and a
held-back edit costs every request that isn't a bug fix one more step.

## Decision
- **The harness watches; the model does nothing new.** When a `run_shell` command that runs tests really fails, the harness remembers the command, the
  line that says why, and a hash of every test file (`harness/fixproof.py`).
- **It runs the same command again itself** when code was changed after that and the model wants to finish. If it still fails, the output goes back to
  the model, within the existing limit of two reminders a request.
- **"Proved" needs all of it:** it failed on the code as the user left it, it passes now, nothing changed since that run, and the test files that were there
  are the same. Anything else is "not proved", with the reason. When no test ran, nothing is said.
- **When the model edits first, the old code is tried in a copy.** Our first real run (14 evals, a cloud model) showed that in all 10 jobs where it solved
  something by changing files, the model ran nothing before its first edit, so there was no failure to remember. If a bug was reported and a test
  command passes after the change, the harness copies the project to a temporary folder and runs the command twice: with the fix, which must pass there too
  (or the copy lacks something and nothing is said), and then with the agent's files put back as they were. A failure then is the proof.
- **A result must be the tests' own.** Commands with a pipe, `;` or `||` don't count, nor do runs that tested nothing ("Ran 0 tests", "command not found").
- **It gets no new rights.** The command goes through the permission rules and the hooks, and runs as `run_shell` runs it, in the same sandbox. Only the plain
  "it can change things" question isn't repeated, because the user allowed this very command in this request, and only while nothing untrusted was read
  since (the rule of ADR 0073). Otherwise the model is told to run it, and the user is asked as usual.

## Consequences
- The line after the answer is something the harness saw, not something the model said.
- A proof is as good as the test. It doesn't show that nothing else broke.
- A request that rightly changes a test ends in "not proved: ... changed after it failed", which asks the user to compare it.
- Files the model changes with a shell command aren't seen as edits. The failed test is then not run again by the harness, and the older reminders apply.
- One more run of the test command (120 seconds at most) for a request where the model didn't run it itself after its last change.
- The copy leaves out dependencies, caches, links and `.env` files, and is skipped for a project over 3,000 files or 50 MB, a test that took over 20 seconds, a
  command with an absolute path or `..`, and whenever a sandbox is in use (the copy would be outside it). Each of its two runs may take 30 seconds.
- A test that reaches an installed copy of the project instead of the folder it runs in passes both times. The line then says that it *may* not cover the bug.
- It is not used in plan mode, for a plan's steps, or for sub-agents.
