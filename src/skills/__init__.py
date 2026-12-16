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
              sql:    an LLM agent that is a general SQL interface to one SQLite database (read, insert, update; creates
                      a missing table), through typed, parameterised tools (needs `database` or `connection`); see functions.sql
              web:    an LLM agent that reads web pages (and searches the web, if `search` names a provider) through
                      a locked-down fetcher, only on the sites it lists (needs `sites`); see functions.web
  handler   module.path:function  the function a plain agent runs (must be registered with functions.tools.tool)
  tools     comma-separated tool names an llm/loop agent may call
  database  a sql role only: the SQLite file name, kept in the work area (works/); never a path
  table     a sql role only, optional: the table(s) it works on, comma-separated names; without it the role may use any table of its
            database. With it the tools refuse every other table (a role for one table), and it may create these if they are missing
  connection  a sql role only, instead of `database`: the NAME of a credential (secrets.env) that holds the connection string
            (`sqlite:///<file>`). The value is never in the skill file, a task or a log; the role also needs the credential held
            to work. Exactly one of `database` and `connection`
  sites, search, max_requests   a web role only: the domains it may read (a site and its subdomains, comma-separated) or `*`
            for any public site; optionally `search`: brave (a web search; needs the credential brave_api_key) or site (searches
            the one site whose address the task names, with that site's own search; if `sites` lists the site by name it also
            sends the optional credential site_bearer_token to it as a bearer key); and the most web requests one task may make
            (1 to 50, default 10)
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
`python -m skills --write SKILLS.md` (a test fails while it is stale). `python -m skills` prints that document.

The user can add roles too, without touching the code: a skill file in `works/skills/` (the work area, see functions.env.works_dir)
joins the catalog (`load()` is the built-in skills plus those; `builtin()` is only the built-in ones, which is what SKILLS.md is
generated from). A user skill is a file like the ones here, with these limits, because it must not bring code of its own: its name
is lowercase letters, digits and `_` and no built-in role's, its `runnable` is one that a built-in role names, a plain role's
`handler` and a role's `tools` are functions already registered with @tool, and sql and web roles keep their own executables.
A user file that breaks a rule is skipped and listed by `load_errors()`, so it cannot stop an agent from starting; the folder is
looked at again once a second, so a new skill is used without a restart. The Skills page writes these files (`save_user`)."""
import contextlib, contextvars, functools, hashlib, json, os, re, time
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from functions import env, sql, vault, web
from functions.task import DEFAULT_ROUNDS, MAX_ROUNDS

FALLBACK = "generalist"
FIELDS = ("name", "description", "use_when", "avoid_when", "asks_user", "runnable", "input", "output")
KIND_RUNNABLE = {"sql": "bootagents.sql_worker:SQLWorker",         # kinds that run in their own executable (Runnable.executable)
                 "web": "bootagents.web_worker:WebWorker"}
PATH = r"[\w.]+:\w+"                # module.path:Name, for runnable and handler
KINDS = ("plain", "llm", "loop", "repeat", "sql", "web")
KIND_LABEL = {"plain": "plain: Python function, no LLM", "llm": "llm", "loop": "llm loop: can start sub-agents",
              "repeat": "repeat: runs a worker until a checker says done",
              "sql": "sql: a general SQL interface: reads, inserts and updates rows of its database",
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
    database: str = ""              # sql agents: the SQLite file, in the work area (or "" when `connection` is used)
    connection: str = ""            # sql agents: the credential that holds the connection string (or "" when `database` is used)
    table: tuple[str, ...] = ()     # sql agents: the only tables they may use (empty: any table of the database)
    sites: tuple[str, ...] = ()     # web agents: the domains they may read, or ("*",)
    search: str = ""                # web agents: the search provider, if they may search
    max_requests: int = 0           # web agents: the most web requests one task may make


def _split(text: str) -> tuple[dict, str]:
    """A skill file as its frontmatter ('key: value' lines) and its body."""
    text = text.replace("\r\n", "\n").lstrip("\ufeff")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        raise ValueError("skill file must start with a --- frontmatter block")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1); meta[k.strip()] = v.strip()
    return meta, m.group(2)


def parse(text: str) -> Skill:
    """Parse one skill file: '---' frontmatter ('key: value' lines), then the instructions body."""
    meta, rest = _split(text)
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
    body, database, connection, table = rest.strip(), meta.get("database", ""), meta.get("connection", ""), meta.get("table", "")
    if kind == "sql":
        if database and connection:
            raise ValueError("a sql skill has a database or a connection, not both")
        if connection:
            vault.check_names([connection])                             # the name of a credential, never its value
        else:
            sql.database_path(database)                                 # a plain file name, or ValueError
        extra = {"database": database, "connection": connection, "table": sql.parse_tables(table)}
    elif database or connection or table:
        raise ValueError("only a sql skill has a database, a connection or a table")
    if kind == "web":
        search = meta.get("search", "")
        if search and search not in web.SEARCHES:
            raise ValueError(f"search must be one of {', '.join(web.SEARCHES)}, not {search!r}")
        requests = meta.get("max_requests") or "10"
        if not (requests.isdigit() and 1 <= int(requests) <= 50):
            raise ValueError("max_requests must be a number from 1 to 50")
        extra = {"sites": web.parse_sites(meta.get("sites", "")), "search": search, "max_requests": int(requests)}
    elif any(meta.get(k) for k in ("sites", "search", "max_requests")):
        raise ValueError("only a web skill has sites, search and max_requests")
    return Skill(**{f: meta[f] for f in FIELDS}, instructions=body,
                 spawnable=meta.get("spawnable", "yes").lower() != "no", kind=kind, handler=handler, tools=tools,
                 credentials=credentials, **extra)


def _check_roles(s: Skill, catalog: dict) -> None:
    """A repeat role's worker and checker must be roles of the catalog that are not repeat roles themselves."""
    for role in (s.worker, s.check):
        if role and (role not in catalog or catalog[role].kind == "repeat"):
            raise ValueError(f"{s.name}: {role!r} must be a role of the catalog that is not a repeat role")


def read_builtin() -> dict[str, Skill]:
    """All the skills in this folder, keyed by name, sorted by name. Reads the files each time (builtin() keeps the result)."""
    skills = {}
    for f in sorted(resources.files(__package__).iterdir(), key=lambda p: p.name):
        if f.name.endswith(".md"):
            s = parse(f.read_text(encoding="utf-8"))
            if s.name != f.name[:-3]:
                raise ValueError(f"{f.name}: frontmatter name {s.name!r} must match the file name")
            skills[s.name] = s
    for s in skills.values():
        _check_roles(s, skills)
    if FALLBACK not in skills:
        raise ValueError(f"the catalog must contain a '{FALLBACK}' skill")
    return skills


builtin = functools.lru_cache(maxsize=None)(read_builtin)      # the built-in skills, read once


# ---------------------------------------------------------------- skills added by the user (works/skills)

USER_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
USER_KEYS = ("name", "description", "use_when", "avoid_when", "asks_user", "runnable", "input", "output", "kind", "handler",
             "tools", "credentials", "worker", "check", "max_rounds", "database", "connection", "table", "sites", "search", "max_requests")
RESCAN = 1.0                          # seconds between looks at the folder
_user = {"dir": None, "at": -1e9, "sig": None, "skills": {}, "errors": {}}


def user_dir() -> Path:
    return env.works_dir() / "skills"


def _check_user(s: Skill, filename: str, base: dict) -> None:
    """The rules a user skill must keep so that it brings no code of its own, and the minimum its kind needs
    (functions.requirements). ValueError says which one it breaks."""
    from functions import requirements, tools
    problems = requirements.check(s)
    if problems:
        raise ValueError("; ".join(problems))
    if filename != f"{s.name}.md":
        raise ValueError(f"the name inside ({s.name!r}) must match the file name")
    if not USER_NAME.fullmatch(s.name) or re.search(r"_\d+$", s.name):
        raise ValueError("a name is lowercase letters, digits and _ (at most 40, starting with a letter, not ending in _ and a number)")
    if s.name in base:
        raise ValueError(f"{s.name!r} is a built-in role and cannot be replaced")
    runnables = {b.runnable for b in base.values()}
    if s.runnable not in runnables:
        raise ValueError("runnable must be one that a built-in role uses: " + ", ".join(sorted(runnables)))
    if s.kind == "plain" and not re.fullmatch(r"handlers\.\w+:\w+", s.handler):
        raise ValueError("a plain skill's handler must be a function of the handlers package")
    if s.handler:
        tools.resolve_handler(s.handler)                              # registered with @tool, or ValueError
    for t in s.tools:
        tools.get(t)                                                  # a registered tool, or ValueError


def _scan() -> dict:
    """The user skills now in the folder (cached; the folder is looked at again once a second, and re-read when a file changed)."""
    d, now = user_dir(), time.monotonic()
    if _user["dir"] == d and now - _user["at"] < RESCAN:
        return _user
    files = sorted(d.glob("*.md")) if d.is_dir() else []
    sig = []
    for f in files:
        try:
            st = f.stat(); sig.append((f.name, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    sig, _user["at"] = tuple(sig), now
    if _user["dir"] == d and _user["sig"] == sig:
        return _user
    base, found, errors = builtin(), {}, {}
    for f in files:
        try:
            s = parse(f.read_text(encoding="utf-8"))
            _check_user(s, f.name, base)
            found[s.name] = s
        except Exception as e:                                        # a bad user file is skipped, never raised
            errors[f.name] = str(e)
    for name, s in list(found.items()):
        try:
            _check_roles(s, {**base, **found})
        except ValueError as e:
            errors[f"{name}.md"] = str(e); del found[name]
    _user.update(dir=d, sig=sig, skills=found, errors=errors)
    return _user


def refresh() -> None:
    """Look at the user folder again at the next use."""
    _user["sig"], _user["at"] = None, -1e9


def user_names() -> list[str]:
    return sorted(_scan()["skills"])


def is_user(name: str) -> bool:
    return name in _scan()["skills"]


def load_errors() -> dict[str, str]:
    """The user skill files that were skipped, by file name, with the reason."""
    return dict(_scan()["errors"])


def user_hashes(names=None) -> dict[str, str]:
    """A short hash of each user skill file (all of them, or the named ones): changes when the skill is edited."""
    out = {}
    for n in (user_names() if names is None else names):
        p = user_dir() / f"{n}.md"
        if USER_NAME.fullmatch(n) and p.is_file():
            out[n] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return out


def dump(fields: dict, instructions: str) -> str:
    """The text of a skill file from its fields (see USER_KEYS; a list is written comma-separated) and its instructions.
    Values are one line each: a newline in one is a ValueError, so a field can never become another field."""
    lines = ["---"]
    for k in USER_KEYS:
        v = fields.get(k)
        if v is None or v == "" or v == [] or v == ():
            continue
        v = ", ".join(str(i) for i in v) if isinstance(v, (list, tuple)) else str(v)
        if "\n" in v or "\r" in v:
            raise ValueError(f"{k} must be one line")
        lines.append(f"{k}: {v.strip()}")
    if fields.get("spawnable") in (False, "no"):
        lines.append("spawnable: no")
    return "\n".join([*lines, "---", instructions.strip(), ""])


def save_user(fields: dict, instructions: str) -> Skill:
    """Check and write a user skill to works/skills (replacing one of the same name). ValueError says what is wrong."""
    from functions import requirements
    problems = requirements.static_problems(fields, instructions)       # every missing piece at once, before the first format error
    if problems:
        raise ValueError("; ".join(problems))
    s = parse(dump(fields, instructions))
    base = builtin()
    _check_user(s, f"{s.name}.md", base)                              # also proves the name is a plain file name
    _check_roles(s, {**base, **_scan()["skills"]})
    p = user_dir() / f"{s.name}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")                                # write, then replace: never a half-written file
    tmp.write_text(dump(fields, instructions), encoding="utf-8")
    os.replace(tmp, p)
    refresh()
    return s


def delete_user(name: str) -> None:
    """Remove a user skill. LookupError if there is none; ValueError while a repeat role of the user's still uses it."""
    if not USER_NAME.fullmatch(name or ""):
        raise LookupError(f"no user skill {name!r}")
    p = user_dir() / f"{name}.md"
    if not p.is_file():
        raise LookupError(f"no user skill {name!r}")
    users = [o.name for o in _scan()["skills"].values() if name in (o.worker, o.check)]
    if users:
        raise ValueError(f"{', '.join(users)} uses it as its worker or checker")
    p.unlink()
    refresh()


def user_source(name: str) -> dict:
    """A user skill as the fields and instructions it was written from, for the page's form. LookupError if there is none."""
    if not USER_NAME.fullmatch(name or "") or not (user_dir() / f"{name}.md").is_file():
        raise LookupError(f"no user skill {name!r}")
    meta, body = _split((user_dir() / f"{name}.md").read_text(encoding="utf-8"))
    return {"fields": {**{k: meta.get(k, "") for k in USER_KEYS}, "spawnable": meta.get("spawnable", "yes").lower() != "no"},
            "instructions": body.strip()}


def template(name: str) -> dict:
    """Any role, built-in or the user's, as the fields and instructions the form shows, to start a new skill from a copy of it
    (what `user_source` gives for the user's own). LookupError if there is no such role. Credentials are names only, and
    the form leaves them out, so a copy never takes a credential grant along unseen."""
    if not USER_NAME.fullmatch(name or ""):
        raise LookupError(f"no skill {name!r}")
    if (user_dir() / f"{name}.md").is_file():
        return user_source(name)
    f = resources.files(__package__).joinpath(f"{name}.md")
    if not f.is_file():
        raise LookupError(f"no skill {name!r}")
    meta, body = _split(f.read_text(encoding="utf-8"))
    return {"fields": {**{k: meta.get(k, "") for k in USER_KEYS}, "spawnable": meta.get("spawnable", "yes").lower() != "no"},
            "instructions": body.strip()}


# ---------------------------------------------------------------- roles embedded in a skillset

MAX_EMBEDDED = 10                     # roles one skillset may define
MAX_EMBEDDED_TEXT = 8_000             # characters of one embedded role's instructions
MAX_EMBEDDED_WIRE = 400_000           # bytes of definitions handed to a child process
_FIELD_KEYS = (*USER_KEYS, "spawnable")
_embedded_var: contextvars.ContextVar = contextvars.ContextVar("embedded_skills", default=((), {}))   # (definitions, skills) of this task
_adopted = {"defs": (), "skills": {}}  # what this process was handed by its parent at start-up: a child process serves one task


def normalize_def(d) -> dict:
    """An embedded role as `{"fields": {...}, "instructions": "..."}` (the shape the Skills form and `template` use), strictly:
    ValueError for anything else. The fields are the keys of a skill file; each value is a text, a list of texts, a number or
    (spawnable) a flag."""
    if not isinstance(d, dict) or set(d) != {"fields", "instructions"}:
        raise ValueError('a role in a skillset is {"fields": {...}, "instructions": "..."}')
    fields, instructions = d["fields"], d["instructions"]
    if not isinstance(fields, dict) or not isinstance(instructions, str):
        raise ValueError('a role in a skillset is {"fields": {...}, "instructions": "..."}')
    if bad := sorted(set(fields) - set(_FIELD_KEYS)):
        raise ValueError(f"a role in a skillset has no field {bad[0]!r}")
    clean = {}
    for k, v in fields.items():
        if isinstance(v, bool) and k == "spawnable":
            clean[k] = v
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            clean[k] = v
        elif isinstance(v, str) or (isinstance(v, list) and all(isinstance(i, str) for i in v)):
            clean[k] = v
        else:
            raise ValueError(f"the field {k} of a role in a skillset must be a text, a list of texts or a number")
    if len(instructions) > MAX_EMBEDDED_TEXT:
        raise ValueError(f"the instructions of a role in a skillset are at most {MAX_EMBEDDED_TEXT} characters")
    return {"fields": clean, "instructions": instructions}


def def_from_text(text: str) -> dict:
    """An embedded role from the text of a skill document (frontmatter, then the instructions)."""
    meta, body = _split(text)
    fields = {k: meta[k] for k in _FIELD_KEYS if k in meta and k != "spawnable"}
    if meta.get("spawnable", "yes").lower() == "no":
        fields["spawnable"] = False
    return normalize_def({"fields": fields, "instructions": body.strip()})


def def_text(d: dict) -> str:
    """The text of a skill document for an embedded role."""
    return dump(d["fields"], d["instructions"])


def def_hash(d: dict) -> str:
    """A short hash of an embedded role: changes when the role is edited."""
    return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def embedded_skills(defs) -> dict[str, Skill]:
    """The roles a skillset defines, checked like the files in works/skills (they bring no code, only configuration and
    instructions): the minimum of their kind, a runnable some built-in role uses, registered tools and handlers, a name that no
    other role has. A repeat role's worker and checker may be roles of the catalog or of the same skillset. ValueError names the role."""
    from functions import requirements
    defs = [normalize_def(d) for d in defs]
    if len(defs) > MAX_EMBEDDED:
        raise ValueError(f"a skillset defines at most {MAX_EMBEDDED} roles")
    base, found = {**builtin(), **_scan()["skills"]}, {}
    for d in defs:
        label = str(d["fields"].get("name") or "a role")
        try:
            problems = requirements.static_problems(d["fields"], d["instructions"])
            if problems:
                raise ValueError("; ".join(problems))
            s = parse(def_text(d))
            _check_user(s, f"{s.name}.md", base)
            if s.name in found:
                raise ValueError("it is defined twice")
        except ValueError as e:
            raise ValueError(f"the role {label} of the skillset: {e}") from None
        found[s.name] = s
    for s in found.values():
        try:
            _check_roles(s, {**base, **found})
        except ValueError as e:
            raise ValueError(f"the role {s.name} of the skillset: {e}") from None
    return found


def use_embedded(defs) -> contextvars.Token:
    """From here on, in this context, the roles `defs` exist besides the catalog (load/get/names see them). Undo with
    reset_embedded(token), in the same context. ValueError if they are not valid."""
    defs = tuple(normalize_def(d) for d in defs)
    return _embedded_var.set((defs, embedded_skills(defs)))


def reset_embedded(token: contextvars.Token) -> None:
    _embedded_var.reset(token)


@contextlib.contextmanager
def view(defs):
    """`with view(defs):` the roles `defs` exist inside the block (to check or describe a skillset that defines them)."""
    token = use_embedded(defs)
    try:
        yield _embedded_var.get()[1]
    finally:
        reset_embedded(token)


def embedded() -> dict[str, Skill]:
    """The roles of the skillset in force (this task's, or the ones this process was handed), by name."""
    mine = _embedded_var.get()[1]
    return {**_adopted["skills"], **mine} if mine else _adopted["skills"]


def embedded_defs() -> list[dict]:
    """Their definitions, to hand to a child process."""
    return list({d["fields"]["name"]: d for d in (*_adopted["defs"], *_embedded_var.get()[0])}.values())


def embedded_needed(role: str, defs: list[dict]) -> list[dict]:
    """Of the definitions `defs`, the ones a sub-agent that runs as `role` can need: its own, the worker and checker of a repeat
    role, and all of them for a loop role (it may start any role of the set). Any other kind starts nobody, so it gets its own only."""
    skill = get(role)
    names = {role}
    if skill.kind == "loop": return list(defs)
    if skill.kind == "repeat": names |= {skill.worker, skill.check}
    return [d for d in defs if d["fields"]["name"] in names]


def embedded_wire(role: str | None = None) -> str:
    """The definitions as the text handed to a child process on its stdin ("" when there are none). With `role` only the ones that
    sub-agent can need (embedded_needed), so a child is not given the whole set."""
    defs = embedded_defs()
    if role is not None: defs = embedded_needed(role, defs)
    return json.dumps(defs, separators=(",", ":"), ensure_ascii=False) if defs else ""


def adopt(wire: str) -> None:
    """A child process takes the roles its parent handed it (embedded_wire), for the rest of its life. ValueError if invalid."""
    try:
        defs = json.loads(wire)
    except ValueError:
        raise ValueError("the roles handed down are not JSON") from None
    if not isinstance(defs, list):
        raise ValueError("the roles handed down are a list")
    defs = tuple(normalize_def(d) for d in defs)
    _adopted.update(defs=defs, skills=embedded_skills(defs))


# ---------------------------------------------------------------- the catalog the agents use

def load() -> dict[str, Skill]:
    """Every skill an agent can be given: the built-in ones, those the user added and those the skillset in force defines
    (see use_embedded), keyed by name, sorted by name."""
    base, user, own = builtin(), _scan()["skills"], embedded()
    return {**dict(sorted({**base, **user, **own}.items()))} if user or own else base


def names() -> list[str]:
    return list(load())


def spawnable_names(allowed=None) -> list[str]:
    """Roles an agent may start as sub-agents (only those in `allowed`, if given: a skillset's roles)."""
    return [s.name for s in load().values() if s.spawnable and (allowed is None or s.name in allowed)]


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
    if s.search in web.PROVIDERS: names.add(web.PROVIDERS[s.search])     # the key of the search service a web role uses
    if s.search == "site" and "*" not in s.sites: names.add(web.SITE_CREDENTIAL)   # the bearer key of the sites it lists (never sent by a `*` role)
    if s.connection: names.add(s.connection)                             # the connection string of a sql role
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


def catalog_text(allowed=None) -> str:
    """Compact catalog of the spawnable roles (only those in `allowed`, if given), for the prompt of an agent that may start sub-agents."""
    return "\n".join(f"- {s.name} [{KIND_LABEL[s.kind]}; starts {s.runnable}]: {s.description} "
                     f"Use when: {s.use_when} Avoid when: {s.avoid_when} Input: {input_hint(s)} Output: {s.output}"
                     f"{_credential_note(s)}"
                     for s in load().values() if s.spawnable and (allowed is None or s.name in allowed))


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
        d.update(database=s.database, connection=s.connection, table=list(s.table), sql_tools=list(sql.TOOL_NAMES))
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
                   + ("searches the one site the task names, with the site's own search; " if s.search == "site"
                      else f"may search the web ({s.search}); " if s.search else "cannot search; ")
                   + f"at most {s.max_requests} web requests per task; it only reads, and what it reads is untrusted")
    if s.kind == "sql":
        out.append((f"- **Database:** the connection string held as the credential `{s.connection}` (SQLite)" if s.connection else f"- **Database:** `{s.database}` (SQLite)") + "; the agent creates a table only when it is missing, and can read, insert and update rows (never delete or drop)"
                   + (f"; it works only on the table(s) {', '.join(f'`{t}`' for t in s.table)}" if s.table else ""))
        out.append("- **Tools:** " + ", ".join(f"`{n}`" for n in sql.TOOL_NAMES))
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
    spawnable = [s for s in builtin().values() if s.spawnable]         # the built-in roles only: the checked-in copy must not depend on a user's folder
    root_only = [s for s in builtin().values() if not s.spawnable]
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
        "| sql | An LLM conversation that is a general SQL interface to one database: it turns an instruction in words "
        "into typed operations that create a table when it is missing, insert rows (checking first for an existing row "
        "when a key is named), read rows and update rows. It cannot delete rows or run any other SQL. | no | yes |",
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
        "role to store, look up or change rows in a database, when the request is in words rather than exact fields.",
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
