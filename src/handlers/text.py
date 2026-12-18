"""Example: arbitrary Python that takes some input, does something with it, and returns output."""
import re
from functions.tools import tool


@tool("word_stats", "Count the words and sentences in a text and find its longest word.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, group="write")
def word_stats(text):
    words = re.findall(r"[\w'-]+", text)
    sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    return {"words": len(words), "sentences": len(sentences), "longest_word": max(words, key=len, default="")}
