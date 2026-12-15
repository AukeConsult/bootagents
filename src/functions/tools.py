"""Registry of the Python functions agents can run, either as the handler of a plain agent (no LLM) or as a tool an
LLM agent may call.

Write a function in the `handlers` package and register it:

    @tool("word_stats", "Count the words in a text.",
          {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
    def word_stats(text): ...

The function can do anything Python can (read or update a database, call an API, process its input) and returns a
string or JSON-serialisable data. Only registered functions can be run: an LLM can ask for a tool by name, but it can
never name arbitrary code. Inputs are checked against the schema before the function is called."""
import asyncio, importlib, json
from dataclasses import dataclass
from typing import Callable

TIMEOUT = 30.0          # seconds a single call may take

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
_REGISTRY: dict[str, "Tool"] = {}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable

    def spec(self) -> dict:
        """The tool as the LLM API wants it."""
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


def tool(name: str, description: str, schema: dict | None = None):
    """Decorator: register a function under `name`."""
    schema = schema or {"type": "object", "properties": {}}
    def register(fn):
        old = _REGISTRY.get(name)
        if old and (old.fn.__module__, old.fn.__qualname__) != (fn.__module__, fn.__qualname__):
            raise ValueError(f"tool {name!r} is already registered by {old.fn.__module__}.{old.fn.__qualname__}")
        fn.tool = _REGISTRY[name] = Tool(name, description, schema, fn)
        return fn
    return register


def ensure_loaded() -> None:
    """Import the handlers package, which imports (and so registers) every module in it."""
    importlib.import_module("handlers")


def get(name: str) -> Tool:
    ensure_loaded()
    if name not in _REGISTRY:
        raise ValueError(f"unknown tool {name!r}; registered: {', '.join(sorted(_REGISTRY)) or 'none'}")
    return _REGISTRY[name]


def specs(names) -> list[dict]:
    return [get(n).spec() for n in names]


def resolve_handler(path: str) -> Tool:
    """'module.path:function' (as written in a plain skill) to its registered Tool."""
    module, _, func = path.partition(":")
    fn = getattr(importlib.import_module(module), func, None)
    if fn is None or not hasattr(fn, "tool"):
        raise ValueError(f"{path} is not a function registered with @tool")
    return fn.tool


def validate(args, schema: dict) -> list[str]:
    """Problems with args against a (flat) JSON schema; empty when the input is fine."""
    if not isinstance(args, dict):
        return ["input must be a JSON object"]
    props, errors = schema.get("properties", {}), []
    errors += [f"missing field '{k}'" for k in schema.get("required", []) if k not in args]
    for k, v in args.items():
        if k not in props:
            errors.append(f"unknown field '{k}'"); continue
        kind = props[k].get("type")
        if kind in _TYPES and (not isinstance(v, _TYPES[kind]) or (isinstance(v, bool) and kind in ("integer", "number"))):
            errors.append(f"field '{k}' must be {kind}")
    return errors


def args_from_task(t: Tool, text: str) -> dict:
    """The arguments a plain agent passes to its handler, from the task text: a JSON object is used as the
    arguments; otherwise the whole text goes into the handler's single required string field."""
    try: data = json.loads(text)
    except ValueError: data = None
    if isinstance(data, dict): return data
    required, props = t.schema.get("required", []), t.schema.get("properties", {})
    if not required: return {}
    if len(required) == 1 and props.get(required[0], {}).get("type") == "string": return {required[0]: text}
    raise ValueError(f"the task for {t.name} must be a JSON object with the fields: {', '.join(required)}")


async def run(t: Tool, args: dict) -> str:
    """Validate args, run the function (in a thread, with a timeout) and return its result as a string."""
    errors = validate(args, t.schema)
    if errors:
        raise ValueError(f"bad input for {t.name}: " + "; ".join(errors))
    try:
        out = await asyncio.wait_for(asyncio.to_thread(t.fn, **args), TIMEOUT)
    except asyncio.TimeoutError:
        raise TimeoutError(f"{t.name} did not finish within {TIMEOUT:g}s") from None
    return out if isinstance(out, str) else json.dumps(out, default=str)
