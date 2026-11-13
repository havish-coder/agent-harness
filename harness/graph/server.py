"""Scale S3: the code graph as an MCP server, so any MCP client (another agent, an editor) can ask the same five questions.

`harness graph serve --workspace PATH` speaks the protocol of harness/mcp.py from the other side: JSON-RPC 2.0, one message per
line on stdin and stdout. Four requests are enough for tools: `initialize`, `tools/list`, `tools/call` and `ping`; notifications
(no `id`) get no answer. Only JSON-RPC may be written to stdout (a stray print would corrupt the stream), so logs go to stderr.
The tools are the ones the agent itself has (tools.py): their parameter schemas are already JSON Schema.
"""
import json
import sys
from pathlib import Path

from harness.graph.tools import make_graph_tools
from harness.mcp import PROTOCOL, SUPPORTED


def serve(workspace: Path, stdin=None, stdout=None) -> None:
    if stdin is None:                                   # the real pipes: JSON is UTF-8, whatever the console's code page is
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    tools = {t.name: t for t in make_graph_tools(workspace)}

    def send(message: dict) -> None:
        stdout.write(json.dumps(message) + "\n")
        stdout.flush()

    def handle(method: str, params: dict) -> dict:
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "capabilities": {"tools": {}},
                    "serverInfo": {"name": "harness-graph", "version": "1"}}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.parameters,
                               "annotations": {"readOnlyHint": True}} for t in tools.values()]}
        if method == "tools/call":
            t = tools.get(params.get("name"))
            if t is None:
                raise KeyError(f"Unknown tool: {params.get('name')}")
            try:
                return {"content": [{"type": "text", "text": t.fn(**(params.get("arguments") or {}))}]}
            except Exception as e:                      # a bad argument or missing file is the tool's answer, not a protocol error
                return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        raise LookupError("method not found")

    for line in stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            print("graph server: ignored a line that is not JSON", file=sys.stderr)
            continue
        number, method = msg.get("id"), msg.get("method")
        if number is None or method is None:
            continue                                    # a notification, or an answer to something we never asked
        try:
            send({"jsonrpc": "2.0", "id": number, "result": handle(method, msg.get("params") or {})})
        except KeyError as e:
            send({"jsonrpc": "2.0", "id": number, "error": {"code": -32602, "message": str(e.args[0])}})
        except LookupError as e:
            send({"jsonrpc": "2.0", "id": number, "error": {"code": -32601, "message": str(e)}})
