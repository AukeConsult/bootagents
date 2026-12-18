"""Checkers for repeat agents: plain functions that say whether a result is good enough. A checker takes the fields it
needs from {"task", "result", "round"} and returns {"done": bool, "feedback": str}; the feedback goes to the worker
for the next round."""
import json
from functions.tools import tool


@tool("json_valid", "Say whether a text is valid JSON; if not, say what is wrong with it.",
      {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]}, group="check")
def json_valid(result):
    try:
        json.loads(result)
    except ValueError as e:
        return {"done": False, "feedback": f"the result is not valid JSON ({e}); return only the JSON, nothing else"}
    return {"done": True, "feedback": ""}
