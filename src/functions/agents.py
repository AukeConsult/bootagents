"""The built-in agents, hardcoded: each agent role by name, with the executable (runnable) that runs it.

The executable is "module.path:Class", the code `Runnable.popen` starts as `python -m module.path`. Most roles share the
`bootagents.worker:Worker` factory, which becomes a plain, llm, loop, repeat or sql agent from the role's skill file; `lead`, `dummy`
and `context` have their own runnables. Nothing is imported here, so this is cheap to read from anywhere.

This list is the quick reference. The skill files in src/skills stay the source for what a role does; a test checks that
this list and the catalog name the same roles and the same executables, so adding a role means adding it in both."""

AGENTS: dict[str, str] = {
    "lead":             "bootagents.lead:Lead",
    "dummy":            "bootagents.dummy:Dummy",
    "context":          "bootagents.context:Context",
    "generalist":       "bootagents.worker:Worker",
    "analyst":          "bootagents.worker:Worker",
    "archivist":        "bootagents.worker:Worker",
    "coder":            "bootagents.worker:Worker",
    "credential_check": "bootagents.worker:Worker",
    "contact_book":     "bootagents.sql_worker:SQLWorker",
    "critic":           "bootagents.worker:Worker",
    "done_check":       "bootagents.worker:Worker",
    "fact_checker":    "bootagents.worker:Worker",
    "json_check":       "bootagents.worker:Worker",
    "note_editor":      "bootagents.worker:Worker",
    "note_finder":      "bootagents.worker:Worker",
    "note_keeper":      "bootagents.worker:Worker",
    "refine":           "bootagents.worker:Worker",
    "researcher":      "bootagents.worker:Worker",
    "summarizer":       "bootagents.worker:Worker",
    "word_counter":     "bootagents.worker:Worker",
    "web_reader":       "bootagents.web_worker:WebWorker",
    "web_researcher":   "bootagents.web_worker:WebWorker",
    "writer":           "bootagents.worker:Worker",
}


def executable(name: str) -> str:
    """The runnable ("module.path:Class") that runs the agent `name`."""
    try: return AGENTS[name]
    except KeyError: raise KeyError(f"unknown agent {name!r}; known: {', '.join(AGENTS)}") from None


def table() -> str:
    """The list as aligned text: one agent per line, name then executable."""
    width = max(map(len, AGENTS))
    return "\n".join(f"{name:<{width}}  {path}" for name, path in AGENTS.items())
