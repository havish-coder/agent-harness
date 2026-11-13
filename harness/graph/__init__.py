"""Scale S3: a code graph, so the model is given the files and symbols it needs and not whole files.

`index.py` keeps a small SQLite database of every file, function, class, import and name used; `query.py` answers
"where is X", "what is in this file", "which files matter for this task"; `tools.py` offers those answers to the model;
`server.py` offers the same five over MCP, to any other agent.
"""
