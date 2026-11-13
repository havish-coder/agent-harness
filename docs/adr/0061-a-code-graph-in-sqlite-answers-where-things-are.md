# 0061. A code graph in SQLite answers "where is it" before the model reads whole files

- **Status:** Accepted
- **Date:** 2026-11-13

## Context
The model's window is small (8,192 tokens by default) and its tool definitions already take about 2,600 of them. To find where something is, the agent used `grep` and then `read_file` on whole files: a 300-line file costs a quarter of the window, and several reads cost the rest. Tools like Graphify answer from an index of the code (files, symbols, imports) and hand the model only what it needs. We wanted that with the standard library only (scale S3).

## Options
1. **Keep grep and read_file.** No code, no index to go stale. The model pays for every wrong guess, in tokens.
2. **Embeddings and a vector store.** Finds meaning, not just words. Needs a model or a service for embeddings, a dependency, and results nobody can explain.
3. **A symbol and import index in SQLite, queried by word matching.** Standard library only (`sqlite3`, `ast`, `re`), incremental, and each answer says why it matched. Matches words, not meaning.
4. **A language server per language.** Exact, but needs a server installed for each language and a protocol client.

## Decision
Option 3, in `harness/graph/`:

- **Index**: `.harness/graph/index.sqlite` (WAL, busy timeout) with `files`, `symbols`, `imports` and `refs`. It is walked with the same function as `grep` (so `.gitignore` is honoured), updated in one transaction, and read again only where the size or modification time changed; a file is parsed again only if its content hash changed too. Files over 1 MB and binary files are skipped.
- **Parsing**: Python with `ast` (exact line ranges), falling back to a regex when the file doesn't parse; JavaScript/TypeScript, Go, Rust, C/C++ and Java with a few regular expressions for imports and top-level declarations. Every other text file is indexed as a file without symbols.
- **Questions**: `context_for` (word match over names x3, paths x2, docstrings x1, a one-point boost for what the best hits import, tests halved), `find_symbol`, `read_symbol` (through `read_file`'s own reader, so the workspace boundary holds), `related`, `repo_map` (by token budget). All read-only, so they never ask; `context_for` and `find_symbol` are always described, the rest can be held back.
- **Freshness**: the index is refreshed lazily before a question, at most once every two seconds. No file watcher.
- **MCP**: `harness graph serve` offers the same five tools over stdio, using the protocol versions `harness/mcp.py` speaks.
- **Setting**: `graph` (default on) adds the tools and one sentence to the prompt.

## Consequences
- The agent can go from a task in words to a few line ranges in one call; the model still reads the code itself.
- It matches words, not meaning, with a rough stemmer. When it misses, `grep` is still there; the prompt sentence says "before", not "instead of".
- Regex languages give approximate ranges (a declaration runs to the next one) and miss unusual syntax.
- A first index of a big tree takes seconds to a minute; the next ones take about a second, mostly the walk. Folders `.gitignore` doesn't list (a copy of another repository, a tool's worktrees) are indexed too, and their duplicates appear in answers.
- The results quote files someone else may have written, so they are fenced as untrusted content like `read_file`.
- An index is a copy: a stale one can answer with lines that moved. `read_symbol` reads the file as it is now, and the lazy refresh bounds the staleness to two seconds.
