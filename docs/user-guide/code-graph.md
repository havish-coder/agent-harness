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

## See the map
`harness graph view` draws the index as one HTML page and opens it in your browser; `/graph` in a chat does the same. Both refresh the index first and print where the file is: `<workspace>/.harness/graph/map.html`. `harness graph view --no-open` only writes it.

```text
harness graph build       # create or update the index
harness graph query "where do we count tokens"
harness graph view        # the map
harness graph serve       # the five tools over MCP, for another agent
```

The page is a single file with no network use: you can move it, email it or open it offline. It holds paths, symbol names and the first line of each docstring, never file contents.

- Each dot is a file. Bigger means more symbols. The colour is its top-level folder; the list on the left is the legend and also turns folders on and off.
- Each line is an import from one file to another file in the project.
- Test files are hidden until you tick **Show tests**.
- The search box highlights files whose path or symbol names contain the text; the rest fade.
- Hover a file to see its neighbours. Click it for a side panel: its docstring, its symbols with line numbers, what it imports and what imports it. Click a name in those lists to jump there.
- Drag to move, scroll to zoom, **Fit** to see everything again. The page follows your light or dark setting.

The map is for you. The model does not look at it: it calls `context_for` itself.

## How `context_for` chooses
Plain word matching, no model: the words of the task (with a rough stem, like [tool search](tool-search.md)) against the words in each symbol's name (worth three), each file's path (two) and each docstring (one). Files that the best three hits import get one more point. Each word counts once per file (eight `call_*` functions are not eight times the answer), and rare words count more than common ones. Test files (`tests/`, `test_*.py`, `*_test.py`, `conftest.py`) score 0.3 of what they would, unless the task contains the word "test", because their long names match nearly any task and would otherwise outrank the source file they test. Each result says why it matched, so you can see when it is wrong. When it misses, the agent falls back to `grep`.

It matches words, not meaning: the stemmer is rough (it only drops a few endings, so "estimation" won't find `estimate`), and a task phrased in words the code never uses finds nothing.

## Use it from another agent
`harness graph serve --workspace PATH` is an [MCP](mcp.md) server that offers the same five tools over stdio. In this harness's user settings (`~/.harness/settings.json`, see [MCP servers](mcp.md)); other clients have their own format, with the same command and arguments:

```json
{"mcp_servers": {"graph": {"command": "harness", "args": ["graph", "serve", "--workspace", "/path/to/project"]}}}
```

## Settings
`"graph": false` removes the tools and the sentence ([configuration](../reference/configuration.md)). A project may set it. Why it is built this way: [ADR 0061](../adr/0061-a-code-graph-in-sqlite-answers-where-things-are.md).
