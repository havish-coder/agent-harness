# The code graph

Reading whole files to find one function is the most expensive thing a small model does: a 300-line file is a quarter of an 8,192-token window. The **code graph** gives the agent a map instead. It indexes every function, class and import in the workspace, and the agent asks the index for the few files and line ranges it needs, then reads only those.

```text
> where do we estimate how many tokens a message has?

● context_for(task='estimate how many tokens a message has')
  └ harness/context/tokens.py  - path: token; name: estimate, token; doc: estimate, token
      27-40 estimate_tokens
      43-47 message_tokens
● read_file(path='harness/context/tokens.py', offset=27, limit=14)
```

## The tools
| Tool | Answers |
|---|---|
| `context_for(task)` | Which files, and which line ranges in them, matter for a task described in words. The one to start with. |
| `find_symbol(name)` | Where a function, class or method is defined: `path:line`, kind, signature. |
| `read_symbol(name)` | That one definition's numbered lines. |
| `related(path)` | What a file imports, what imports it, and who uses the names it defines. |
| `repo_map(budget_tokens)` | The files others depend on most, with their top-level signatures, cut to a token budget. |

`context_for` and `find_symbol` are always described to the model; the other three are [held back](tool-search.md) in a small window. All five only read, so they never ask. The prompt gets one sentence saying to try `context_for` or `find_symbol` before reading whole files.

## What is indexed
The files `grep` sees: the same walk, so paths in `.gitignore` or `.git/info/exclude`, and `.git`, `node_modules`, `.harness` and the like are skipped. Files over 1 MB and binary files are remembered (so they aren't read again) but have no symbols and aren't listed. Everything else is a file in the index, and these also have symbols:

| Language | How |
|---|---|
| Python | Parsed with the standard library's `ast`: exact lines, signatures, the first line of each docstring, imports (relative ones resolved to files), and every name used. A file with a syntax error still gets its `def`, `class` and `import` lines, by regular expression. |
| JavaScript / TypeScript, Go, Rust, C / C++, Java | Regular expressions for imports and top-level declarations. A declaration is taken to run until the next one starts. |

The index is a SQLite file in `.harness/graph/` (it is not part of your project: the folder holds a `.gitignore` that ignores it, as does `.harness/tool-results/`; `.harness/` itself isn't ignored, so project settings there can be committed). It is brought up to date before a question, at most once every two seconds, and only files whose size or modification time changed are read again; a file that was only touched (same content) is not parsed again. A first index of a big folder takes seconds to a minute; a refresh that finds nothing new takes a second or two on thousands of files. Two terminals refreshing at once is fine: the second skips its refresh and answers from the index as it is. In your home folder or a drive root the graph tools refuse. `harness graph build` does the same without the agent ([CLI](../reference/cli.md#harness-graph)).

## How `context_for` chooses
Plain word matching, no model: the words of the task (with a rough stem, like [tool search](tool-search.md)) against the words in each symbol's name (worth three), each file's path (two) and each docstring (one). Files that the best three hits import get one more point. Test files (any path with "test" in it) count half unless the task contains the word "test", because their long names match nearly any task and would otherwise outrank the source file they test. Each result says why it matched, so you can see when it is wrong. When it misses, the agent falls back to `grep`.

It matches words, not meaning: the stemmer is rough (it only drops a few endings, so "estimation" won't find `estimate`), and a task phrased in words the code never uses finds nothing.

## Use it from another agent
`harness graph serve --workspace PATH` is an [MCP](mcp.md) server that offers the same five tools over stdio. In this harness's user settings (`~/.harness/settings.json`, see [MCP servers](mcp.md)); other clients have their own format, with the same command and arguments:

```json
{"mcp_servers": {"graph": {"command": "harness", "args": ["graph", "serve", "--workspace", "/path/to/project"]}}}
```

## Settings
`"graph": false` removes the tools and the sentence ([configuration](../reference/configuration.md)). A project may set it. Why it is built this way: [ADR 0061](../adr/0061-a-code-graph-in-sqlite-answers-where-things-are.md).
