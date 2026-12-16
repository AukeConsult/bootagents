"""The minimum a skill must say for each kind of agent, and what an agent needs at run time to be able to work.

One table (`KINDS`) is the source for the parser's extra checks, the form on the Skills page, the docs and the tests; a new
agent type adds its entry (a test fails while a kind of `functions.agents.IMPLEMENTATIONS` has none).

Two layers, because a skill file can be right and the machine it runs on still not be ready:

  static   what the skill file itself must contain: `static_problems(fields, instructions)` lists *every* problem at once
           (the form shows them all), and `check(skill)` is the same on a parsed skill. A user skill must pass it; a
           built-in one is checked by a test.
  runtime  what must exist where the agent runs: `runtime_problems(skill)`. Each problem has a level. An **error** means the
           agent cannot do its job (a sql role without its connection credential, a handler that does not import, a repeat
           role without its worker): the agent reports it, refuses its tasks, and loop agents stop offering the role to the
           planner and say why. A **warning** is something that will make one tool fail at the moment it is called (the
           brave key of a web search, a credential a tool reads) and does not stop the agent.

A skillset (functions.skillset) can only narrow, so it can also make a role unusable: `blocked_roles(rules)` lists the roles
that cannot work under it, because it refuses a credential they need, and `skillset_warnings(rules)` also names the tools it
refuses that a role is built on. Messages never contain a credential value."""
import re
from collections import namedtuple

from functions import vault

Field = namedtuple("Field", "key label hint")
Problem = namedtuple("Problem", "level text")             # level: "error" | "warning"

COMMON = (Field("name", "Name", "the role's name, also its file name"),
          Field("description", "Description", "what the role is, in a line"),
          Field("use_when", "Use when", "when the planner should pick it"),
          Field("avoid_when", "Avoid when", "when it should not"),
          Field("asks_user", "Asks the user", "whether and when it asks the human: one of the fixed texts"),
          Field("runnable", "Runnable", "module.path:Class that runs it"),
          Field("input", "Input", "what the task must contain, and its format"),
          Field("output", "Output", "the format of the result"))

# What "Asks the user" may say: a fixed choice, so the planner reads the same words for the same behaviour everywhere.
ASKS_USER = ("never", "only if essential information is missing", "only if it is unclear which item is meant")

# What each kind needs besides the common fields: `required` must be there, `optional` may be; anything else that belongs
# to another kind is refused. `only` is the sentence the parser uses for it.
KINDS = {
    "plain": dict(required=(Field("handler", "Function", "module.path:function, registered with @tool"),), optional=(),
                  only={"handler": "only a plain skill has a handler"}),
    "llm": dict(required=(), optional=(Field("tools", "Tools", "names of registered tools it may call"),
                                       Field("credentials", "Credentials", "names of credentials it needs")), only={}),
    "loop": dict(required=(), optional=(Field("tools", "Tools", "names of registered tools it may call"),
                                        Field("credentials", "Credentials", "names of credentials it needs")), only={}),
    "repeat": dict(required=(Field("worker", "Worker role", "the role that does the task each round"),
                             Field("check", "Checker role", "the role that says whether it is done")),
                   optional=(Field("max_rounds", "Max rounds", "how many rounds at most"),),
                   only={"worker": "only a repeat skill has worker, check and max_rounds",
                         "check": "only a repeat skill has worker, check and max_rounds",
                         "max_rounds": "only a repeat skill has worker, check and max_rounds"}),
    "sql": dict(required=(Field("database", "Database file", "a SQLite file in the work area; or give a connection instead"),
                          Field("connection", "Connection", "the name of the credential that holds the connection string")),
                optional=(),
                only={"database": "only a sql skill has a database or a connection",
                      "connection": "only a sql skill has a database or a connection"},
                one_of=("database", "connection"), body="a `## Tables` section naming each table, its fields and its key field (the column flagged `key`)"),
    "web": dict(required=(Field("sites", "Sites", "* or the domains it may read"),),
                optional=(Field("search", "Search", "brave (a web search) or site (searches the one site the task names), if it may search"),
                          Field("max_requests", "Max requests", "web requests one task may make"),
                          Field("tools", "Tools", "names of registered tools it may call")),
                only={"sites": "only a web skill has sites, search and max_requests",
                      "search": "only a web skill has sites, search and max_requests",
                      "max_requests": "only a web skill has sites, search and max_requests"}),
}
# the fields of kind X that mean nothing in kind Y
_OWNED = {"handler": "plain", "worker": "repeat", "check": "repeat", "max_rounds": "repeat", "database": "sql", "connection": "sql",
          "sites": "web", "search": "web", "max_requests": "web"}


def table() -> dict:
    """The requirements as plain data, per kind (what `/api/skill-options` gives the form and the docs quote)."""
    def fields(items): return [{"key": f.key, "label": f.label, "hint": f.hint} for f in items]
    return {kind: {"required": fields(spec["required"] if not spec.get("one_of") else ()),
                   "one_of": [f.key for f in spec["required"] if f.key in spec.get("one_of", ())],
                   "optional": fields(spec["optional"]), "body": spec.get("body", "")} for kind, spec in KINDS.items()} | {
        "common": {"required": fields(COMMON)}}


# ---------------------------------------------------------------- static: what the file must say

def _filled(value) -> bool:
    if isinstance(value, (list, tuple)): return any(str(v).strip() for v in value)
    return value is not None and value is not False and bool(str(value).strip())


def static_problems(fields: dict, instructions: str) -> list[str]:
    """Everything wrong with a skill's fields and instructions, all at once ([] if it is complete). The fields are as written
    in the file (`kind`, `database`, ... ; lists and booleans are accepted too)."""
    kind = str(fields.get("kind") or "llm").strip()
    if kind not in KINDS:
        return [f"kind must be one of {', '.join(KINDS)}, not {kind!r}"]
    problems = []
    missing = [f.label for f in COMMON if not _filled(fields.get(f.key))]
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    spec = KINDS[kind]
    one_of = spec.get("one_of", ())
    absent = [f.label for f in spec["required"] if f.key not in one_of and not _filled(fields.get(f.key))]
    if absent:
        problems.append(f"a {kind} skill also needs: {', '.join(absent)}")
    if one_of:
        given = [k for k in one_of if _filled(fields.get(k))]
        names = " or ".join(next(f.label.lower() for f in spec["required"] if f.key == k) for k in one_of)
        if not given:
            problems.append(f"a {kind} skill needs a {names}")
        elif len(given) > 1:
            problems.append(f"give a {names}, not both")
    for key, owner in _OWNED.items():
        if owner != kind and _filled(fields.get(key)):
            problems.append(KINDS[owner]["only"][key])
    asks = str(fields.get("asks_user") or "").strip()
    if asks and asks not in ASKS_USER:
        problems.append(f"asks the user must be one of: {'; '.join(ASKS_USER)} (not {asks!r})")
    if not str(instructions or "").strip():
        problems.append("the instructions are empty")
    elif kind == "sql":
        problems += _table_problems(instructions, spec["body"])
    return list(dict.fromkeys(problems))


def _table_problems(instructions: str, body: str) -> list[str]:
    """What is wrong with the `## Tables` section of a sql skill: it must be there, be readable, and name for every table its
    fields and its key field (a column flagged `key`; the database's own row number is not enough, so the instructions the
    model reads always say which field picks a row)."""
    from functions import sql
    if not re.search(r"^##[ \t]+Tables[ \t]*$", instructions, re.M | re.I):
        return [f"a sql skill needs {body} in its instructions"]
    try:
        tables = sql.parse_tables(instructions)
    except ValueError as e:
        return [str(e)]
    return [f"table {t.name} has no key field: flag the column that picks a row `key`, for example `- id (integer, key): the number of the row`"
            for t in tables if t.key.implicit]


def check(skill) -> list[str]:
    """`static_problems` for a parsed skill."""
    fields = {k: getattr(skill, k, "") for k in (*(f.key for f in COMMON), "kind", "handler", "worker", "check", "database", "connection",
                                                  "sites", "search")}
    fields["max_rounds"] = skill.max_rounds or ""
    return static_problems(fields, skill.instructions)


# ---------------------------------------------------------------- runtime: what must exist where it runs

def required_credentials(skill) -> tuple[str, ...]:
    """The credentials without which the role cannot do its job at all (the connection of a sql role); the others a role
    reads (a tool's, the search key) only make the call that uses them fail."""
    return (skill.connection,) if getattr(skill, "connection", "") else ()


def runtime_problems(skill, held=None) -> list[Problem]:
    """What stops or limits this role here. `held` is the credential names this process holds (default: the vault's)."""
    import skills
    from functions import sql, tools
    held = set(vault.held() if held is None else held)
    out = []
    def error(text): out.append(Problem("error", text))
    try:
        needed = skills.credentials_of(skill)
    except Exception as e:                       # a handler, tool or worker role that does not exist
        needed = ()
        error(str(e) or type(e).__name__)
    if skill.kind == "plain" and skill.handler:
        try: tools.resolve_handler(skill.handler)
        except Exception as e: error(f"handler {skill.handler} is not usable: {e}")
    for t in skill.tools:
        try: tools.get(t)
        except Exception as e: error(f"tool {t} is not usable: {e}")
    if skill.kind == "repeat":
        for role in (skill.worker, skill.check):
            try:
                other = skills.load()[role]
                if other.kind == "repeat": error(f"{role} is a repeat role and cannot be a worker or checker")
            except KeyError:
                error(f"the role {role} does not exist")
    if skill.kind == "sql":
        if skill.connection:
            if skill.connection not in held:
                error(f"the connection credential {skill.connection} is not available: put it in secrets.env")
        else:
            try: sql.database_path(skill.database)                  # a plain file name; the file is made when it is first used
            except ValueError as e: error(str(e))
    for name in needed:
        if name not in held and name not in required_credentials(skill):
            out.append(Problem("warning", f"the credential {name} is not available, so what needs it will fail"))
    return out


def errors_of(problems) -> list[str]:
    return [p.text for p in problems if p.level == "error"]


def blocked_roles(rules=None, held=None) -> dict[str, list[str]]:
    """The roles a loop agent must not offer or start here, with the reasons: those with an error of their own (`runtime_problems`)
    and those that need a credential the rules refuse. Never raises for one broken role: that role is the one reported."""
    import skills
    out = {}
    for s in skills.load().values():
        if not s.spawnable:
            continue
        why = errors_of(runtime_problems(s, held))
        if rules is not None:
            why += [f"it needs the credential {n}, which the skillset {rules.name!r} does not allow"
                    for n in required_credentials(s) if not rules.allows_credential(n)]
        if why:
            out[s.name] = why
    return out


def not_ready_rules(rules=None, held=None):
    """A skillset that refuses the roles in `blocked_roles` (with the reasons as its text, which the planner reads), or None if
    every role can work. Combine it with the task's skillset: the roles stay out of the planner's view and are refused if asked for."""
    from functions import skillset
    blocked = blocked_roles(rules, held)
    if not blocked:
        return None
    text = "These roles cannot be used now, so do not plan with them: " + "; ".join(
        f"{role} ({' / '.join(why)})" for role, why in sorted(blocked.items()))
    return skillset.Skillset(name="roles that are not ready", deny_roles=frozenset(blocked), text=text[:skillset.MAX_TEXT])


def skillset_warnings(rules) -> list[str]:
    """What a skillset takes away from the roles it allows, for the page that edits it: a refused credential a role cannot work
    without, and tools a role is built on."""
    import skills
    from functions import sql, web
    out = []
    for s in skills.load().values():
        if not s.spawnable or not rules.allows_role(s.name):
            continue
        for n in required_credentials(s):
            if not rules.allows_credential(n):
                out.append(f"{s.name} needs the credential {n}, which this skillset does not allow: the role cannot work under it")
        listed = set(s.tools)
        if s.kind == "sql":
            listed |= {f"{t.name}_{op}" for t in s.tables for op in t.allow}
        if s.kind == "web":
            listed |= set(web.SITE_TOOLS) if s.search == "site" else {"web_fetch", "web_tables"} | ({"web_search"} if s.search else set())
        refused = sorted(t for t in listed if not rules.allows_tool(t))
        if refused:
            out.append(f"{s.name} loses the tool(s) {', '.join(refused)}")
    return out
