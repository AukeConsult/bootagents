"""Placeholder handler for the dummy agent: echoes its input. Replace it with real work."""
from functions.tools import tool


@tool("dummy_echo", "Echo the input text back with its length. Does nothing else.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, group="example")
def dummy_echo(text):
    return {"echo": text, "length": len(text)}
