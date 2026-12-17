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
    "api_reader":       "bootagents.worker:Worker",
    "archivist":        "bootagents.worker:Worker",
    "coder":            "bootagents.worker:Worker",
    "credential_check": "bootagents.worker:Worker",
    "sql":              "bootagents.sql_worker:SQLWorker",
    "critic":           "bootagents.worker:Worker",
    "done_check":       "bootagents.worker:Worker",
    "fact_checker":    "bootagents.worker:Worker",
    "file_reader":      "bootagents.worker:Worker",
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
    "skillset_designer": "bootagents.worker:Worker",
    "site_searcher":    "bootagents.web_worker:WebWorker",
    "writer":           "bootagents.worker:Worker",
}


# The worker implementations: the agent class a role's `kind` makes the process run, each with a text that explains it. The
# classes carry that text themselves (`about`, see Agent), so a running agent can say what it is: it is in its registry entry
# and the monitor shows it. Kept here, with nothing imported, so the monitor can list them without importing a class that
# exists only in another build (sql, web). tests/test_agents_list.py checks every entry against the class it names.
IMPLEMENTATIONS: dict[str, dict] = {
    "plain": dict(
        cls="functions.core.plain_agent:PlainAgent", base="Agent", build="bootagents",
        about="Runs one fixed Python function, the `handler` its skill names (registered in functions.tools), on the task text and "
              "returns what the function returns. There is no model, so it costs no tokens and behaves the same every time. A JSON "
              "task supplies the function's arguments; plain text goes into its single required string field. Use it for lookups, "
              "calculations and updates that need no judgement."),
    "llm": dict(
        cls="functions.core.llm_agent:LLMAgent", base="Agent", build="bootagents",
        about="Holds a conversation with the model. The model may call the tools its skill lists and may ask the human a question "
              "(the task then waits for the answer); when it has what it needs it answers. Each model turn counts toward a cap of "
              "6 steps. It cannot start other agents."),
    "loop": dict(
        cls="functions.core.loop_agent:LoopAgent", base="LLMAgent", build="bootagents",
        about="An llm worker that can also delegate. It is given one more tool, spawn_subagents: the model splits its task, each "
              "part starts as a sub-agent in its own process, the agent waits for all of their results and the model then "
              "delegates again or answers. Depth, children per agent and agents in total are capped (functions.task). Cap: 8 steps."),
    "repeat": dict(
        cls="functions.core.repeat_agent:RepeatAgent", base="LoopAgent", build="bootagents",
        about="Has no model of its own. In rounds it runs the skill's `worker` role on the task, then its `check` role to judge "
              "the result, each as a sub-agent. The checker's feedback goes into the next round. It finishes when the checker says "
              "done and fails after `max_rounds` rounds. Use it to keep trying until a condition holds."),
    "sql": dict(
        cls="functions.core.sql_agent:SQLAgent", base="LLMAgent", build="bootagents-sql",
        about="An llm worker that is a general SQL interface to the database its skill names. It turns an instruction in words into "
              "calls of six typed tools: sql_describe, sql_ensure_table (checks first, creates only a missing table), sql_select, sql_export (rows as a file), "
              "sql_insert (looks a row up by its key first, so it is not entered twice) and sql_update. The model never writes SQL, "
              "names are checked, values are bound parameters, and there is no delete or drop. Runs in its own executable."),
    "web": dict(
        cls="functions.core.web_agent:WebAgent", base="LLMAgent", build="bootagents-web",
        about="An llm worker whose tools only read the web: web_fetch, web_tables and, if its skill names a search provider, "
              "web_search. A skill with `search: site` instead searches the one site its task names: it finds the site's search form, "
              "fills it in and reads the results (site_find_search, site_search, site_read), and may send its optional token to "
              "a site the skill lists by name. A skill with an `endpoint` (an API) reads that one host only and sends its token "
              "there. Every request goes through one locked-down fetcher (only the sites its skill lists, public addresses "
              "only, robots.txt, size, time and rate limits, at most `max_requests` per task). What it reads is untrusted text, and "
              "it has no tool that writes. Cap: 10 steps. Runs in its own executable."),
    "api": dict(
        cls="functions.core.api_agent:APIAgent", base="ConnectorAgent", build="bootagents",
        about="A connector to one HTTP API. It has no model: the task is one call, an operation and its parameters, which it checks "
              "against the operations its skill names, fills into the address, adds the key to and runs, one GET request to the "
              "configured host only and without redirects. The answer comes back as JSON, marked as data from outside. It only reads."),
    "files": dict(
        cls="functions.core.file_agent:FileStoreAgent", base="ConnectorAgent", build="bootagents",
        about="A connector to one file store (a folder, a share or a synced folder). It has no model: the task is one call, list, find "
              "or read. Paths must stay inside the folder its skill names, the program's own files and anything that looks like a key "
              "are never given, only the file types the skill lists are read, and long files come in pieces. It only reads."),
}


def about(kind: str) -> str:
    """The text a worker of this kind uses to explain itself."""
    return IMPLEMENTATIONS[kind]["about"]


def implementations() -> list[dict]:
    """The worker implementations as data for the monitor: kind, class (module:Class) and what it extends, the text that explains
    it, the runnable that hosts it (the one a skill of this kind names) and the build (executable) it is in, and the roles
    of the skill catalog that run as it."""
    import skills                                      # not at the top: this module imports nothing until it is asked
    from functions import properties
    roles = skills.load()
    return [dict(kind=kind, kind_label=skills.KIND_LABEL[kind], properties=properties.table(kind), cls=i["cls"], module=i["cls"].partition(":")[0], base=i["base"],
                 build=i["build"], about=i["about"], runnable=skills.KIND_RUNNABLE.get(kind, "bootagents.worker:Worker"),
                 roles=[n for n, s in roles.items() if s.kind == kind])
            for kind, i in IMPLEMENTATIONS.items()]


def executable(name: str) -> str:
    """The runnable ("module.path:Class") that runs the agent `name`."""
    try: return AGENTS[name]
    except KeyError: raise KeyError(f"unknown agent {name!r}; known: {', '.join(AGENTS)}") from None


def table() -> str:
    """The list as aligned text: one agent per line, name then executable."""
    width = max(map(len, AGENTS))
    return "\n".join(f"{name:<{width}}  {path}" for name, path in AGENTS.items())
