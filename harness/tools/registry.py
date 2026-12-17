"""Lesson 09: the tool registry. Finds tools, checks arguments, runs them, caps their output.

Everything a model sends is untrusted input: the tool name may not exist, arguments may be
missing, misspelled or the wrong type. The registry turns each of those into a clear error
the model can fix on its next step, before the tool's code ever runs.
"""
import json
import re
import secrets
import time
from collections.abc import Callable
from pathlib import Path

from harness.messages import ToolCall
from harness.security.redact import redact
from harness.tools.base import Tool, scaled

RESULTS_DIR = ".harness/tool-results"   # under the workspace root, so read_file and grep reach it (upgrade U1)
NO_SPILL = {"read_file"}                  # tools whose long output is cut, never saved: they page themselves

_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
               "array": list, "object": dict}
_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")


class ToolRegistry:
    def __init__(self, tools: list[Tool] = (), results_dir: Path | None = None):
        self.results_dir = results_dir       # where over-long results are kept whole; None: the middle is cut (upgrade U1)
        self._tools: dict[str, Tool] = {}
        self.deferred: set[str] = set()      # tools whose definitions are held back (Lesson 50) ...
        self.loaded: set[str] = set()        # ... until the model has found them with tool_search
        for t in tools:
            self.add(t)

    def add(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool name '{tool.name}'")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def __iter__(self):
        return iter(self._tools.values())

    def __len__(self):
        return len(self._tools)

    def clearable_names(self) -> set[str]:
        """The tools whose old results may be replaced by a note (Lesson 38)."""
        return {t.name for t in self._tools.values() if t.clearable}

    def hold_back(self, names) -> None:
        """Hold back the definitions of these tools until they are loaded."""
        self.deferred = {n for n in names if n in self._tools}

    def held_back(self) -> list[Tool]:
        """The tools the model hasn't been shown yet and may ask for."""
        return [t for t in self._tools.values() if t.name in self.deferred and t.name not in self.loaded and t.is_enabled()]

    def load(self, names) -> None:
        self.loaded.update(n for n in names if n in self._tools)

    def shown(self, t: Tool) -> bool:
        return t.is_enabled() and (t.name not in self.deferred or t.name in self.loaded)

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self._tools.values() if self.shown(t)]

    def resolve(self, call: ToolCall) -> tuple[Tool | None, str | None]:
        """Find the tool and validate (and gently coerce) the call's arguments in place.

        Returns (tool, None) when the call can run, or (None, error text for the model).
        """
        tool = self._tools.get(call.name)
        if tool is None:
            return None, f"Error: unknown tool '{call.name}'. Available tools: {', '.join(t.name for t in self if self.shown(t))}"
        if tool.name in self.deferred and tool.name not in self.loaded and tool.is_enabled():
            return None, f"Error: '{call.name}' hasn't been loaded yet. Find it first with tool_search(query='what you want to do'), then call it."
        if not tool.is_enabled():
            use = " This step is about a Python file: send the whole new function with write_function." if call.name == "edit_file" and "write_function" in self._tools else ""
            return None, (f"Error: the tool '{call.name}' isn't available right now.{use} Available tools: "
                          f"{', '.join(t.name for t in self if self.shown(t))}")
        errors = validate_arguments(call.arguments, tool.parameters)
        if errors:
            return None, (f"Error: invalid arguments for {tool.name}: {'; '.join(errors)}.\n"
                          f"Expected: {signature(tool)}")
        return tool, None

    def invoke(self, tool: Tool, args: dict) -> str:
        """Run a resolved tool. Exceptions become error text; long results are cut."""
        try:
            result = str(tool.fn(**args))
        except Exception as e:
            result = f"Error: {type(e).__name__}: {e}"
        # read_file pages itself (offset/limit), and spilling its output would only send the model back to it: never spilled.
        # grep shares its content_kind but not its paging, so the name decides.
        spill = self.spill if self.results_dir is not None and tool.name not in NO_SPILL else None
        return truncate(result, scaled(tool.max_result_chars), spill)      # grows with the window (scale S1)

    def spill(self, text: str) -> str:
        """Save a whole result in the workspace and return its path (upgrade U1). Secrets are redacted: the file stays on disk."""
        self.results_dir.mkdir(parents=True, exist_ok=True)
        if not (self.results_dir / ".gitignore").exists():
            (self.results_dir / ".gitignore").write_text("*\n", encoding="utf-8")   # scale S5: out of the project's git status; .harness/ itself stays committable
        name = secrets.token_hex(4) + ".txt"
        (self.results_dir / name).write_text(redact(text).text, encoding="utf-8")
        return f"{RESULTS_DIR}/{name}"


def validate_arguments(args: dict, schema: dict) -> list[str]:
    """Check args against a tool's (simple) JSON Schema. Coerces "5" → 5 and "true" → True."""
    if not isinstance(args, dict):
        return ["arguments must be a JSON object"]
    props = schema.get("properties", {})
    required = schema.get("required", [])
    errors = [f"missing required argument '{n}'" for n in required if n not in args]
    for name in list(args):
        if name not in props:
            errors.append(f"unknown argument '{name}'")
            continue
        if args[name] is None:
            if name in required:
                errors.append(f"'{name}' must not be null")
            else:
                del args[name]   # null for an optional argument means "use the default"
            continue
        value, error = check_value(args[name], props[name], name)
        if error:
            errors.append(error)
        else:
            args[name] = value
    return errors


def check_value(value, schema: dict, where: str):
    """Return (possibly coerced value, None) or (value, error message). Parts of a schema it doesn't read (an MCP server's
    `"type": ["string", "null"]`, `anyOf`, `$ref`) are left for the tool itself to check (Lesson 51)."""
    if not isinstance(schema, dict):
        return value, None
    kind = schema.get("type") if isinstance(schema.get("type"), str) else None
    value = _coerce(value, kind)
    expected = _JSON_TYPES.get(kind)
    # bool is a subclass of int in Python, but true is not a number in JSON
    wrong_bool = isinstance(value, bool) and kind in ("integer", "number")
    if expected and (not isinstance(value, expected) or wrong_bool):
        return value, f"'{where}' must be {_article(kind)} {kind}, got {type(value).__name__} {value!r:.40}"
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        return value, f"'{where}' must be one of {schema['enum']}, got {value!r}"
    if kind == "array" and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            item_value, error = check_value(item, schema["items"], f"{where}[{i}]")
            if error:
                return value, error
            value[i] = item_value
    return value, None


def _coerce(value, kind):
    """Models sometimes quote scalars ("30", "true"). Fix only exact, unambiguous cases."""
    if isinstance(value, str):
        if kind in ("integer", "number") and _DECIMAL.match(value):
            number = float(value)
            return int(number) if kind == "integer" and number.is_integer() else number
        if kind == "boolean" and value.lower() in ("true", "false"):
            return value.lower() == "true"
    return value


def _article(kind: str) -> str:
    return "an" if kind[0] in "aeio" else "a"


def signature(tool: Tool) -> str:
    """A compact, Python-like signature to show the model what a correct call looks like."""
    props = tool.parameters.get("properties", {})
    required = set(tool.parameters.get("required", []))
    parts = []
    for name, p in props.items():
        kind = "|".join(map(json.dumps, p["enum"])) if isinstance(p.get("enum"), list) else p.get("type", "any")
        if name in required:
            parts.append(f"{name}: {kind}")
        else:
            parts.append(f"{name}: {kind} = {json.dumps(p.get('default'))}")   # JSON, as the model writes it
    return f"{tool.name}({', '.join(parts)})"


def truncate(text: str, limit: int, spill: Callable[[str], str] | None = None) -> str:
    """Cut an over-long result and say so. With `spill` the whole text is saved and the path is given (upgrade U1);
    without it the start and the end are kept."""
    if len(text) <= limit:
        return text
    head = int(limit * 0.8)
    if spill is not None:
        try:
            path = spill(text)
        except OSError:
            pass   # a read-only disk: fall back to cutting the middle
        else:
            return (f"{text[:head]}\n\n... [the full result, {len(text):,} characters, is in {path}. "
                    f"Read it with read_file(path='{path}', offset=N) or search it with grep.] ...")
    tail = limit - head
    cut = len(text) - head - tail
    return (f"{text[:head]}\n\n... [{cut:,} characters cut: the result had {len(text):,} characters, "
            f"the limit is {limit:,}. Narrow the request to see the middle.] ...\n\n{text[-tail:]}")


def sweep_results(folder: Path, hours: float = 24) -> None:
    """Delete saved results older than a day. # ponytail: age-based sweep, no index"""
    cutoff = time.time() - hours * 3600
    try:
        for f in folder.glob("*.txt"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass
