# 0071. Whole functions are merged by name, and the result is proved

- **Status:** Accepted; not yet measured with a model
- **Date:** 2026-12-17

## Context
`qwen3:4b-instruct` usually has the right new function and can't do find-and-replace. Of 75 edits in three runs, 49 sent the same old and new text, 15 worked, 9 didn't match and 2 would have broken the file. A forgiving
`edit_file` (ADR 0068) helped little, and its "replace the whole function" deleted every other method when the model sent a class with only its new one. `write_file` once replaced 112 lines with 2 broken ones.

## Options
1. **Keep improving find-and-replace.** The old text is the part the model gets wrong.
2. **Have it send the whole file.** Slow, and a small model drops what it doesn't repeat.
3. **Have it send whole definitions, and find their place by name.** The name is the one thing it gets right.

## Decision
- Option 3, as a tool of its own, `write_function(path, code)`, for Python, with the standard library's `ast`.
- Placing and checking are separate code. After placing, the new text is parsed and compared with the old: every definition that wasn't sent is there and the same, in order, and what was sent is there once. If not, nothing is written.
- When it isn't clear what is meant, it refuses and says how to say it. It never picks one of two.
- Rules that forbid or ask for `edit_file`, and hooks on it, cover the new tool; rules that allow it don't.
- During a plan's step on a Python file `edit_file` isn't offered.

## Consequences
- A check written apart from the tool merged 3,506 functions from the model's own files, this project and the standard library. It found that a method could replace a module function of the same name, which the first rule
  asked for. The rule was changed, and the check finds nothing now.
- The proof says nothing was lost, not that the new function is right. Running it is the next step.
- Property pairs, overloads and code inside `if` or `try` still need `edit_file` or `write_file`. Other languages keep `edit_file`.
