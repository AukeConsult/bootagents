"""Catalog of agent skills: one markdown file per agent role, next to this module.

Each file starts with a small frontmatter block that tells the planning model when to pick the role, followed by the
instructions the agent itself runs under. Required: name, description, use_when, avoid_when, asks_user, runnable,
input, output. Optional:

  input     what the task text must contain and in what format (a plain agent's exact format is also derived from its
            handler's schema, see input_hint); shown to the planner so it writes the right task
  output    the format of the result the agent returns; shown to the planner, and added to an LLM agent's own prompt
            so its answer follows it

  runnable  module.path:Class  the runnable (code) started for this role, e.g. bootagents.worker:Worker; a loop agent
            that picks the role starts exactly this, as `python -m module.path role port ...` (required, so the
            planner always knows what code a role runs; see functions.core.runnable.resolve_runnable)
  kind      plain | llm | loop | repeat | sql | web   (default llm)
              plain:  runs a Python function, no LLM (needs `handler`)
              llm:    one LLM conversation, optionally with tools (`tools`)
              loop:   an LLM loop that can also start sub-agents
              repeat: no LLM; runs the `worker` role, then asks the `check` role whether the task is done, and goes
                      round again with the checker's feedback until it is (at most `max_rounds` times)
              sql:    an LLM agent that reads and writes the SQLite tables described under `## Tables` in the body,
                      through generated, parameterised tools (needs `database`); see functions.sql
              web:    an LLM agent that reads web pages (and searches the web, if `search` names a provider) through
                      a locked-down fetcher, only on the sites it lists (needs `sites`); see functions.web
  handler   module.path:function  the function a plain agent runs (must be registered with functions.tools.tool)
  tools     comma-separated tool names an llm/loop agent may call
  database  a sql role only: the SQLite file name, kept in the work area (works/); never a path
  sites, search, max_requests   a web role only: the domains it may read (a site and its subdomains, comma-separated) or `*`
            for any public site; optionally a search provider (brave: needs the credential brave_api_key); and the most
            web requests one task may make (1 to 50, default 10)
  worker, check, max_rounds   a repeat role only: the roles run each round, and the most rounds to run (1 to
            functions.task.MAX_ROUNDS, default functions.task.DEFAULT_ROUNDS). The checker is given the JSON text
            {"task", "result", "round"} (a plain checker only the fields its handler declares) and answers
            {"done": true|false, "feedback": "..."} or text that starts with DONE. See functions.core.repeat_agent.
  spawnable no  to keep a role out of the planner's choices (root-only roles such as lead)
  credentials  comma-separated credential names (never values) the agent must hold, besides those its handler and tools
            declare themselves; a loop agent lists the ones it hands down to its sub-agents. See functions.vault: values
            come from secrets.env or from the parent agent and never reach a model. The root agent holds every
            credential the roles it may start declare, and passes each sub-agent only what that role declares.

To add a role, drop a new `<name>.md` file here, then refresh the checked-in planning document with
`python -m skills --write SKILLS.md` (a test fails while it is stale). `python -m skills` prints that document."""
import functools, re
from dataclasses import dataclass
from importlib import resources

from functions import sql, vault, web
from functions.task import DEFAULT_ROUNDS, MAX_ROUNDS

FALLBACK = "generalist"
FIELDS = ("name", "description", "use_when", "avoid_when", "asks_user", "runnable", "input", "output")
KIND_RUNNABLE = {"sql": "bootagents.sql_worker:SQLWorker",         # kinds that run in their own executable (Runnable.executable)
                 "web": "bootagents.web_worker:WebWorker"}
PATH = r"[\w.]+:\w+"                # module.path:Name, for runnable and handler
KINDS = ("plain", "llm", "loop", "repeat", "sql", "web")
KIND_LABEL = {"plain": "plain: Python function, no LLM", "llm": "llm", "loop": "llm loop: can start sub-agents",
              "repeat": "repeat: runs a worker until a checker says done",
              "sql": "sql: reads and writes the database tables it describes",
              "web": "web: reads web pages and searches the web"}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    use_when: str
    avoid_when: str
    asks_user: str
    runnable: str                   # "module.path:Class": the runnable started for this role
    input: str                      # what the task text must contain, and its format
    output: str                     # the format of the result
    instructions: str
    spawnable: bool = True          # False for roles that only run as a root agent (the planner never picks them)
    kind: str = "llm"
    handler: str = ""               # plain agents: "module.path:function"
    tools: tuple[str, ...] = ()     # llm/loop agents: tool names from functions.tools
    credentials: tuple[str, ...] = ()   # names of credentials the role needs in addition to those of its handler / tools
    worker: str = ""                # repeat agents: the role that does the task each round
    check: str = ""                 # repeat agents: the role that says whether the task is done
    max_rounds: int = 0             # repeat agents: the most rounds to run
    database: str = ""              # sql agents: the SQLite file, in the work area
    tables: tuple = ()              # sql agents: the tables described in the body (functions.sql.Table)
    sites: tuple[str, ...] = ()     # web agents: the domains they may read, or ("*",)
    search: str = ""                # web agents: the search provider, if they may search
    max_requests: int = 0           # web agents: the most web requests one task may make


def parse(text: str) -> Skill:
    """Parse one skill file: '---' frontmatter ('key: value' lines), then the instructions body."""
    text = text.replace("\r\n", "\n").lstrip("\ufeff")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        raise ValueError("skill file must start with a --- frontmatter block")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1); meta[k.strip()] = v.strip()
    missing = [f for f in FIELDS if not meta.get(f)]
    if missing:
        raise ValueError(f"skill is missing fields: {', '.join(missing)}")
    kind, handler = meta.get("kind", "llm"), meta.get("handler", "")
    tools = tuple(t.strip() for t in meta.get("tools", "").split(",") if t.strip())
    credentials = tuple(c.strip() for c in meta.get("credentials", "").split(",") if c.strip())
    vault.check_names(credentials)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, not {kind!r}")
    if not re.fullmatch(PATH, meta["runnable"]):
        raise ValueError("runnable must look like module.path:Class")
    kind_now = meta.get("kind", "llm")
    if kind_now in KIND_RUNNABLE and meta["runnable"] != KIND_RUNNABLE[kind_now]:
        raise ValueError(f"a {kind_now} skill runs in its own executable: its runnable must be {KIND_RUNNABLE[kind_now]}")
    if kind == "plain":
        if not re.fullmatch(PATH, handler):
            raise ValueError("a plain skill needs handler: module.path:function")
        if tools:
            raise ValueError("a plain skill runs one handler and takes no tools")
    elif handler:
        raise ValueError("only a plain skill has a handler")
    extra = {}
    if kind == "repeat":
        if tools:
            raise ValueError("a repeat skill runs its worker and checker and takes no tools")
        extra = {k: meta.get(k, "") for k in ("worker", "check")}
        if not all(re.fullmatch(r"\w+", v) for v in extra.values()):
            raise ValueError("a repeat skill needs worker: <role> and check: <role>")
        rounds = meta.get("max_rounds") or str(DEFAULT_ROUNDS)
        if not (rounds.isdigit() and 1 <= int(rounds) <= MAX_ROUNDS):
            raise ValueError(f"max_rounds must be a number from 1 to {MAX_ROUNDS}")
        extra["max_rounds"] = int(rounds)
    elif any(meta.get(k) for k in ("worker", "check", "max_rounds")):
        raise ValueError("only a repeat skill has worker, check and max_rounds")
    body, database = m.group(2).strip(), meta.get("database", "")
    if kind == "sql":
        sql.database_path(database)                                     # a plain file name, or ValueError
        tables = sql.parse_tables(body)
        if not tables:
            raise ValueError("a sql skill describes its tables under a '## Tables' heading in its body")
        extra = {"database": database, "tables": tables}
    elif database:
        raise ValueError("only a sql skill has a database")
    if kind == "web":
        search = meta.get("search", "")
        if search and search not in web.PROVIDERS:
            raise ValueError(f"search must be one of {', '.join(web.PROVIDERS)}, not {search!r}")
        requests = meta.get("max_requests") or "10"
        if not (requests.isdigit() and 1 <= int(requests) <= 50):
            raise ValueError("max_requests must be a number from 1 to 50")
        extra = {"sites": web.parse_sites(meta.get("sites", "")), "search": search, "max_requests": int(requests)}
    elif any(meta.get(k) for k in ("sites", "search", "max_requests")):
        raise ValueError("only a web skill has sites, search and max_requests")
    return Skill(**{f: meta[f] for f in FIELDS}, instructions=body,
                 spawnable=meta.get("spawnable", "yes").lower() != "no", kind=kind, handler=handler, tools=tools,
                 credentials=credentials, **extra)


@functools.lru_cache(maxsize=None)
def load() -> dict[str, Skill]:
    """All skills in this folder, keyed by name, sorted by name."""
    skills = {}
    for f in sorted(resources.files(__package__).iterdir(), key=lambda p: p.name):
        if f.name.endswith(".md"):
            s = parse(f.read_text(encoding="utf-8"))
            if s.name != f.name[:-3]:
                raise ValueError(f"{f.name}: frontmatter name {s.name!r} must match the file name")
            skills[s.name] = s
    for s in skills.values():
        for role in (s.worker, s.check):
            if role and (role not in skills or skills[role].kind == "repeat"):
                raise ValueError(f"{s.name}: {role!r} must be a role of the catalog that is not a repeat role")
    if FALLBACK not in skills:
        raise ValueError(f"the catalog must contain a '{FALLBACK}' skill")
    return skills


def names() -> list[str]:
    return list(load())


def spawnable_names() -> list[str]:
    """Roles an agent may start as sub-agents."""
    return [s.name for s in load().values() if s.spawnable]


def get(role: str) -> Skill:
    """The skill for a role. 'researcher_2' (a de-duplicated role) maps to 'researcher'; unknown roles to the fallback."""
    skills = load()
    return skills.get(role) or skills.get(re.sub(r"_\d+$", "", role)) or skills[FALLBACK]


def credentials_of(s: Skill) -> tuple[str, ...]:
    """The credential names (never values) a role needs: the ones its skill declares plus those of its handler and tools."""
    from functions import tools
    names = set(s.credentials)
    if s.handler: names |= set(tools.resolve_handler(s.handler).credentials)
    for t in s.tools: names |= set(tools.get(t).credentials)
    for role in (s.worker, s.check):                                     # a repeat role hands these down to its sub-agents
        if role: names |= set(credentials_of(get(role)))
    if s.search: names.add(web.PROVIDERS[s.search])                      # the key of the search service a web role uses
    return tuple(sorted(names))


def credentials_needed(role: str, root: bool = False) -> tuple[str, ...]:
    """What an agent of this role must hold: its own credentials, and when it is the root loop agent (the one that hands
    credentials down) those of every role it may start. Each sub-agent is then handed only its own role's."""
    s = get(role)
    names = set(credentials_of(s))
    if root and s.kind == "loop":
        for other in load().values():
            if other.spawnable: names |= set(credentials_of(other))
    return tuple(sorted(names))


def _credential_note(s: Skill) -> str:
    names = credentials_of(s)
    return f" Credentials: {', '.join(names)} (passed to it automatically when you hold them; never put them in a task)." if names else ""


def catalog_text() -> str:
    """Compact catalog of the spawnable roles, for the prompt of an agent that may start sub-agents."""
    return "\n".join(f"- {s.name} [{KIND_LABEL[s.kind]}; starts {s.runnable}]: {s.description} "
                     f"Use when: {s.use_when} Avoid when: {s.avoid_when} Input: {input_hint(s)} Output: {s.output}"
                     f"{_credential_note(s)}"
                     for s in load().values() if s.spawnable)


def handler_format(s: Skill) -> str:
    """The exact task format a plain agent accepts, from its handler's schema (the same rule that
    functions.tools.args_from_task applies), so it cannot drift from the code."""
    from functions import tools
    tools.ensure_loaded()
    schema = tools.resolve_handler(s.handler).schema
    props, required = schema.get("properties", {}), schema.get("required", [])
    if not required:
        return "any text (it is ignored)"
    if len(required) == 1 and props.get(required[0], {}).get("type") == "string":
        return f"plain text, passed to the function as `{required[0]}`"
    fields = ", ".join(f"`{k}` ({props.get(k, {}).get('type', 'any')})" for k in required)
    return f"a JSON object with the fields {fields}"


def input_hint(s: Skill) -> str:
    """What task text a caller should write for this role: the declared input, plus, for a plain agent, the exact
    format its handler accepts."""
    return f"{s.input} Format: {handler_format(s)}." if s.kind == "plain" else s.input


def describe(s: Skill) -> dict:
    """A role as plain JSON-able data (for the monitor's Skills page): the facts _role_section writes as markdown. Never a
    credential value, only the names."""
    from functions import tools
    tools.ensure_loaded()
    d = {"name": s.name, "description": s.description, "kind": s.kind, "kind_label": KIND_LABEL[s.kind],
         "runnable": s.runnable, "spawnable": s.spawnable, "input": input_hint(s), "output": s.output,
         "use_when": s.use_when, "avoid_when": s.avoid_when, "asks_user": s.asks_user, "instructions": s.instructions,
         "handler": s.handler, "credentials": list(credentials_of(s)),
         "tools": [{"name": n, "description": tools.get(n).description} for n in s.tools]}
    if s.kind == "repeat":
        d.update(worker=s.worker, check=s.check, max_rounds=s.max_rounds)
    if s.kind == "web":
        d.update(sites=list(s.sites), search=s.search, max_requests=s.max_requests)
    if s.kind == "sql":
        d.update(database=s.database, tables=[
            {"name": t.name, "description": t.description, "allow": list(t.allow),
             "columns": [{"name": c.name, "type": c.type, "key": c.key, "required": c.required} for c in t.columns]}
            for t in s.tables])
    return d


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _role_section(s: Skill) -> list[str]:
    from functions import tools
    tools.ensure_loaded()
    out = [f"### {s.name}", "", s.description, "",
           f"- **Kind:** {KIND_LABEL[s.kind]}", f"- **Runnable:** `{s.runnable}`",
           f"- **Input:** {input_hint(s)}", f"- **Output:** {s.output}"]
    if s.handler: out.append(f"- **Handler:** `{s.handler}`")
    if s.kind == "repeat":
        out.append(f"- **Repeats:** runs `{s.worker}`, then `{s.check}` to check its result, up to {s.max_rounds} times, "
                   "until the check says it is done; it fails if it never is")
    if s.kind == "web":
        out.append(f"- **Web:** may read {'any public site' if '*' in s.sites else ', '.join(s.sites)}; "
                   + (f"may search the web ({s.search}); " if s.search else "cannot search; ")
                   + f"at most {s.max_requests} web requests per task; it only reads, and what it reads is untrusted")
    if s.kind == "sql":
        out.append(f"- **Database:** `{s.database}` (SQLite); the agent can only do what each table's `Allow` says")
        out += [f"- **Table `{t.name}`:** may {', '.join(t.allow)}; columns " +
                ", ".join(f"`{c.name}` ({c.type}{', key' if c.key else ''}{', required' if c.required else ''})"
                          for c in t.columns) for t in s.tables]
    if s.tools:
        out.append("- **Tools:** " + "; ".join(f"`{n}` ({tools.get(n).description.rstrip('.')})" for n in s.tools))
    if credentials_of(s):
        out.append("- **Credentials:** " + ", ".join(f"`{n}`" for n in credentials_of(s)) +
                   " (held by the agent and passed down by its parent; they never appear in a task or a model query)")
    out += [f"- **Use when:** {s.use_when}", f"- **Avoid when:** {s.avoid_when}", f"- **Asks the user:** {s.asks_user}",
            "", "Instructions:" if s.kind != "plain" else "What it does:", ""]
    out += [f"> {line}" if line else ">" for line in s.instructions.splitlines()]
    return out + [""]


def catalog_markdown() -> str:
    """The overall skills document: written for a planning model (a loop agent) to read and use to plan a task, and
    for people to read. Generated from the skill files; `python -m skills --write SKILLS.md` refreshes the checked-in
    copy, and a test keeps it in sync."""
    from functions.task import MAX_AGENTS, MAX_CHILDREN, MAX_DEPTH
    spawnable = [s for s in load().values() if s.spawnable]
    root_only = [s for s in load().values() if not s.spawnable]
    out = [
        "# Agent skills: planning guide", "",
        "Read this to plan a task. You are an agent that can split work into independent parts and hand each part to a "
        "sub-agent. Each sub-agent runs one **role** from the catalog below. This document says what every role does, "
        "what input it needs, what result it returns, what it costs, and when to pick it. It is generated from "
        "`src/skills/*.md`.", "",
        "## How agents run", "",
        "Every role is one of six kinds. The kind decides how the agent works, what it can do and what it costs.", "",
        "| Kind | What it is | Can start sub-agents | Uses an LLM |",
        "|---|---|---|---|",
        "| plain | A fixed Python function (a database lookup or update, a calculation, ...). It runs once on the task text "
        "and returns the result. | no | no |",
        "| llm | An LLM conversation. It may call the tools its role lists and ask the user a question, then answers. "
        "| no | yes |",
        "| loop | An LLM conversation that can also delegate: it splits its task, starts sub-agents, reads their results "
        "and may delegate again or answer. | yes | yes |",
        "| repeat | Does a task again and again until a condition is met: it runs a worker role, then a checker role "
        "that says whether the result is good enough, and goes round again with the checker's feedback. Its result "
        "is the worker's last result. | its worker and checker only | no |",
        "| sql | An LLM conversation whose tools read and write the database tables its role describes (find, add, "
        "update, delete rows, each only if the role allows it). It cannot run any other SQL. | no | yes |",
        "| web | An LLM conversation whose tools read web pages (text, links, tables) and, if the role allows, search the "
        "web. It reads only the sites its role lists, only public addresses and only what robots.txt allows. It "
        "cannot log in or run JavaScript, and what it returns comes from the internet, so treat it as untrusted. "
        "| no | yes |", "",
        "A sub-agent sees only the task text you give it: not the original request and not what its siblings do. "
        "It returns one result, which comes back to you as part of the spawn result.", "",
        "## Limits", "",
        f"- At most {MAX_CHILDREN} sub-agents per spawn call, and at most {MAX_AGENTS} sub-agents for the whole request, "
        "counting the sub-agents they start themselves.",
        f"- Agents nest at most {MAX_DEPTH} levels below the root. An agent at the deepest level cannot start sub-agents, "
        "so a `loop` role picked there behaves like an `llm` role.",
        "- Plain, llm, sql and web agents never start sub-agents. Only loop agents and repeat agents do, and a repeat agent's "
        "worker and checker cannot start any. Each round of a repeat role costs two agents of the budget and ends "
        "early when the check passes; the role's **Repeats** line says its most rounds, and it fails after them.",
        "- A role with a handler or tools only does what those allow; it cannot run arbitrary code.",
        "- Credentials are never part of a task. A role that needs one (its **Credentials** line) is handed it by the code "
        "that starts it, if the agent starting it holds it. Never write a secret into a task, and do not ask for one.", "",
        "## How to plan", "",
        "1. Delegate only when the task has parts that are genuinely independent. A single step needs no sub-agent: "
        "answer it directly, or use one role.",
        "2. Pick every role from this catalog by its exact name. Use a role at most once per spawn call (a repeated "
        "role is renamed `role_2`, `role_3`); the roles under *Root-only roles* are never delegated to.",
        "3. Prefer a `plain` role for exact data work (looking something up, storing or changing a record, counting). "
        "It costs no LLM call and is deterministic, but it needs exactly the input its **Input** line shows. Use a `web` "
        "role to find or read something on the internet. Use a `sql` "
        "role to look up or change rows in the tables it lists, when the request is in words rather than exact fields.",
        "4. Prefer an `llm` role for a self-contained piece of thinking or writing. Choose a `loop` role only when "
        "that part itself has independent sub-parts. Choose a `repeat` role when a part must be redone until a "
        "condition holds (valid output, a quality bar, a status that turns ready).",
        "5. Write each task so it stands alone: include every fact, name and number the sub-agent needs, in the format "
        "its **Input** line asks for. A plain role fails on input in the wrong format.",
        "6. Know what comes back: each result arrives in the format of the role's **Output** line, under a `## role` "
        "heading. Plan how you will use or merge it (for example, a plain role returns JSON and an llm role returns "
        "prose).",
        "7. If one part needs another's result, do not start both together: start the first, read its result, then "
        "start the next in a later spawn call, passing along what it needs.",
        "8. Check **Avoid when** and **Asks the user** before choosing. A role that asks the user pauses the whole "
        "request until they answer.",
        "9. When the results are back, merge them into one answer for the user.", "",
        "## Quick pick", "",
        "| Role | Kind | Use it to | Input | Output |",
        "|---|---|---|---|---|"]
    out += [f"| `{s.name}` | {s.kind} | {_cell(s.description)} | {_cell(input_hint(s))} | {_cell(s.output)} |"
            for s in spawnable]
    out += ["", "## Roles", ""]
    for s in spawnable:
        out += _role_section(s)
    if root_only:
        out += ["## Root-only roles", "",
                "These run only as the top-level agent. They are listed so the catalog is complete; never delegate to "
                "them.", ""]
        for s in root_only:
            out += _role_section(s)
    return "\n".join(out).rstrip() + "\n"
