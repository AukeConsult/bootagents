"""Tools that attach files to the result of a task (functions.results). `attach_file` is offered to every LLM agent.
`sample_file` makes a file of a given size without a model: the handler to copy for a plain agent that returns files, and what
the tests use to carry large ones."""
from functions import results
from functions.tools import tool


@tool("attach_file",
      "Attach a text file (CSV, Markdown, JSON, HTML, a script, ...) to your result, for the human to download. Use it when the "
      "task asks for a file. Nobody reads its content but the human: what another agent must work on goes in your answer.",
      {"type": "object", "properties": {
          "name": {"type": "string", "description": "the file name with its suffix, such as cities.csv or report.md"},
          "content": {"type": "string", "description": "the whole content of the file"}},
       "required": ["name", "content"]}, group="write")
def attach_file(name, content):
    name = results.clean_name(name)
    suffix = "." + name.rpartition(".")[2].lower() if "." in name else ""
    if suffix not in results.TEXT_TYPES:
        raise ValueError(f"attach_file writes text files: end the name with one of {', '.join(results.TEXT_TYPES)}")
    return results.attach(name, content, results.TEXT_TYPES[suffix])


@tool("sample_file", "Attach a binary file of a given size (a repeating pattern), to check that files arrive whole.",
      {"type": "object", "properties": {"size": {"type": "integer"}, "name": {"type": "string"}},
       "required": ["size"]}, group="example")
def sample_file(size, name="sample.bin"):
    if not 0 <= size <= results.MAX_BYTES:
        raise ValueError(f"size is 0 to {results.MAX_BYTES} bytes")
    data = (bytes(range(256)) * (size // 256 + 1))[:size]
    return results.attach(name, data, results.OCTETS)
