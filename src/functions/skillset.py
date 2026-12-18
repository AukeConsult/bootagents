"""Skillsets: a document that follows a session and says which roles, tools and credentials its agents may use.

A skillset only ever narrows what the skill catalog offers; it grants nothing. It is stored as a JSON file in the work area
(`works/skillsets/<name>.json`, see `skillsets_dir` and `dump_json`) and can be shown, downloaded and imported as JSON or as a
Markdown document with a frontmatter block (`dump` / `parse`, below). Files in the older form, `<name>.md`, are still read, and are
replaced by a `.json` file the next time the skillset is saved. The Markdown form, written by hand or by the Skillsets page:

    ---
    name: readonly-research
    description: Reads and researches, never writes.
    roles: researcher, fact_checker, summarizer, web_reader, critic, generalist
    deny_tools: note_add, note_edit
    credentials: brave_searcher_auth_token
    value.llm_model: @cheap_model
    max_depth: 1
    max_agents: 6
    max_children: 3
    max_tokens: 50000
    ---
    Research only. Cite a source for every claim.          <- the body: text added to the planner's prompt

  roles, tools, credentials   what is allowed; `*` or absent means everything the catalog has, `none` nothing
  deny_roles, deny_tools      what is refused even if allowed above
  max_depth                   how many levels of sub-agents below the root (0: none)
  max_agents, max_children    sub-agents for the whole request / per spawn call
  max_tokens                  most tokens one agent may spend, counting its sub-agents once they have reported

The built-in skillset `default` allows everything and ships in the code. The session keeps a snapshot of its skillset in
`settings` (see `snapshot`), and every task a session sends carries it in the message metadata (functions.task.with_skillset),
so each agent below enforces the same rules: it refuses a role, a tool or a credential the skillset does not allow, and
a sub-agent receives it with its task. An agent also applies the process-wide skillset named in BOOTAGENTS_SKILLSET (the
floor): the rules in force are the intersection of the two, so a message cannot widen them. A skillset that does not parse
fails the task (it never falls back to "everything").

Roles that never run as sub-agents (`spawnable: no`: lead, context) are entry points chosen by the human and are not
governed by the roles lists. Credentials are what a loop agent hands to its sub-agents; a top-level agent reads its own.

**Values.** A skillset may set properties for every role that has them: `values` in the JSON document, `value.<name>: <value>`
lines in the Markdown form (level 3 of a property's value, over the role's own; see functions.properties). A value is a literal
or `@name`, a value in `.env`; a secret property takes only `@name`, so **a skillset never holds a secret**. What travels is
`value_names`; the agent that receives the task reads the values from the file (`values_of`).

**Roles of its own.** A skillset can define roles (`overlays` in the JSON document, or `=== overlay ===` blocks after the planner
text in the Markdown form), each an **overlay** of a standard role (`{"name": ..., "role": ..., <properties>}`, checked by
`skills.embedded_skills`): a subset of that role, pointed at its own database, API or token. It can never do more than the
standard role, may not take the name of another role, and a role a skillset defines is allowed by it (`deny_roles` still refuses
it). So one skillset can hold several roles based on the same one. The definitions are only ever in the skillset's file: what
travels is `embedded_names`, the names (like `value_names`), and a message that carries definitions is refused. A top-level agent reads the definitions for the task's
skillset from the file (`embedded_defs`) and holds them for that task (`skills.use_embedded`); a sub-agent is handed them by its
parent on its stdin (`skills.embedded_wire`, `skills.adopt`), so a role lives for the tasks of that skillset only."""
import hashlib, json, os, re
from dataclasses import dataclass, field, replace
from pathlib import Path

from functions import env, params as parameters, properties, refs, vault

VAR = "BOOTAGENTS_SKILLSET"        # the skillset every agent of this stack applies, besides the one a task brings
DEFAULT = "default"                # the small core skillset (see builtin and SLOW_EVOLVING.md)
FULL = "full"                      # the whole catalog: only when somebody picks it
CORE_ROLES = frozenset({"generalist", "writer"})   # what `default` lets a task start (the lead is the entry point, so it is not listed)
MAX_WIRE = 20_000                  # the most characters of a skillset that is accepted from a message
MAX_TEXT = 4_000
ITEM = re.compile(r"[\w.-]{1,64}")
INTS = ("max_depth", "max_agents", "max_children", "max_tokens")
LISTS = ("roles", "deny_roles", "tools", "deny_tools", "credentials")
KEYS = ("name", "description", *LISTS, *INTS)
VALUE = "value."                   # the prefix of a value line in the Markdown form: `value.llm_model: @cheap_model`
FORMAT = 1                         # the version of the JSON document (`format` in it)
NO_SECRETS = "a skillset no longer holds secret values: put them in .env and let a property refer to them as @name"
NO_PARAMS = "'params' is now 'values' (a name for every role, never role.name; a credential is @name)"
OLD_MARK = "=== skill ==="         # the full role copies this replaced (refused, with what to do instead)
GONE = "a skillset no longer holds full copies of roles: define overlays of standard roles ('overlays') instead"
_COPY = re.compile(r"_\d+$")       # 'critic_2' is the second 'critic' of a spawn call


@dataclass(frozen=True)
class Skillset:
    name: str = DEFAULT
    description: str = ""
    roles: frozenset | None = None            # None: every role
    deny_roles: frozenset = frozenset()
    tools: frozenset | None = None            # None: every tool
    deny_tools: frozenset = frozenset()
    credentials: frozenset | None = None      # None: every credential
    max_depth: int | None = None
    max_agents: int | None = None
    max_children: int | None = None
    max_tokens: int | None = None
    text: str = ""                            # instructions for the planner, added to its prompt
    values: dict = field(default_factory=dict, compare=True)    # level 3: {property or parameter: literal or @name}
    value_names: frozenset = frozenset()      # their names, which travel (the agent reads the values from the file)
    embedded_names: frozenset = frozenset()   # the roles this skillset defines (names travel, definitions never do)
    embedded: tuple = field(default=(), repr=False, compare=False)           # their definitions, only from the file: see the module text

    # ---- what it allows
    @property
    def is_open(self) -> bool:
        """True if it restricts nothing and says nothing: it need not travel with the tasks."""
        return (self.roles is None and not self.deny_roles and self.tools is None and not self.deny_tools
                and self.credentials is None and all(getattr(self, k) is None for k in INTS) and not self.text.strip()
                and not self.value_names and not self.embedded_names)   # (it must travel, so the agent knows to read them)

    def allows_role(self, role: str) -> bool:
        names = {role, _COPY.sub("", role)}
        if names & self.embedded_names:                       # a role the skillset defines is allowed by it (and refused by deny_roles)
            return not names & self.deny_roles
        return (self.roles is None or bool(names & self.roles)) and not names & self.deny_roles

    def allows_tool(self, name: str) -> bool:
        return (self.tools is None or name in self.tools) and name not in self.deny_tools

    def allows_credential(self, name: str) -> bool:
        return self.credentials is None or name in self.credentials

    def limit(self, key: str, standard: int) -> int:
        """The smaller of the skillset's limit and the standard one."""
        mine = getattr(self, key)
        return standard if mine is None else min(mine, standard)

    def summary(self) -> str:
        """One line for a log or a list."""
        bits = [f"roles: {', '.join(sorted(self.roles)) if self.roles is not None else 'all'}"]
        if self.deny_roles: bits.append(f"not: {', '.join(sorted(self.deny_roles))}")
        if self.tools is not None: bits.append(f"tools: {', '.join(sorted(self.tools)) or 'none'}")
        if self.deny_tools: bits.append(f"no tools: {', '.join(sorted(self.deny_tools))}")
        bits += [f"{k}: {getattr(self, k)}" for k in INTS if getattr(self, k) is not None]
        if self.embedded_names: bits.append(f"defines: {', '.join(sorted(self.embedded_names))}")
        if self.value_names: bits.append(f"values for: {', '.join(sorted(self.value_names))}")
        return "; ".join(bits)

    # ---- the data form (a session's snapshot, the message metadata)
    def to_dict(self) -> dict:
        d = {"name": self.name, "description": self.description, "text": self.text}
        for k in LISTS:
            v = getattr(self, k)
            d[k] = None if v is None else sorted(v)
        for k in INTS:
            d[k] = getattr(self, k)
        if self.embedded_names: d["embedded_names"] = sorted(self.embedded_names)     # so are the names of the roles it defines
        if self.value_names: d["value_names"] = sorted(self.value_names)              # and of its values
        return d

    def to_wire(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"), ensure_ascii=False)


def _slots() -> set[str]:
    """The names a role's code reads a credential by: a value under one of them is a secret, whatever it looks like."""
    import skills
    out = set()
    for s in skills.raw_catalog().values():
        try: out.update(skills.own_credentials(s))
        except (KeyError, ValueError, LookupError, ImportError): pass
    return out


def check_values(values) -> dict:
    """The form of a skillset's `values`: names and plain data, a secret one only `@name` (what was typed is never quoted)."""
    def plain(v): return isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(i, str) for i in v))
    if not (isinstance(values, dict) and len(values) <= parameters.MAX_PARAMS
            and all(isinstance(k, str) and parameters.NAME.match(k) and plain(v) for k, v in values.items())):
        raise ValueError("values is an object of property names and their values (a name for every role, never role.name)")
    slots = _slots()
    for key in values:
        if key in parameters.PER_ROLE:
            raise ValueError(f"{key} is each role's own: set it on a role of the skillset (overlays)")
        if key.endswith(refs.MCP_KEY_ENDING):
            raise ValueError("the key of an MCP server is the one its saved definition names: a skillset cannot point it elsewhere")
        if key in properties.secrets() or key in slots:          # (also when reading: a key typed into a file is never shown)
            refs.secret_ref(key, values[key])
    return dict(values)


def from_dict(d, files: bool = False) -> Skillset:
    """A skillset from its data form, strictly: ValueError for anything that is not exactly that. With `files` (a document, the
    file or the page's form: never a message) it may also define roles (`overlays`); a message that does is refused."""
    if not isinstance(d, dict):
        raise ValueError("a skillset is a JSON object")
    if files and "skills" in d:
        if d["skills"]:
            raise ValueError(GONE)
        d = {k: v for k, v in d.items() if k != "skills"}
    if files and "params" in d:
        if d["params"]:
            raise ValueError(NO_PARAMS)
        d = {k: v for k, v in d.items() if k != "params"}
    unknown = set(d) - {*KEYS, "text", "embedded_names", "value_names", *(("overlays", "values") if files else ())}
    if unknown:
        raise ValueError(f"unknown skillset field {sorted(unknown)[0]!r}")
    name, description, text = d.get("name", DEFAULT), d.get("description", ""), d.get("text", "")
    if not (isinstance(name, str) and 1 <= len(name) <= 120 and isinstance(description, str) and len(description) <= 400
            and isinstance(text, str) and len(text) <= MAX_TEXT):
        raise ValueError("the skillset's name, description or text is not valid")
    kw = {"name": name, "description": description, "text": text}
    for k in LISTS:
        v = d.get(k)
        if v is None:
            if k in ("deny_roles", "deny_tools"): v = []
            else:
                kw[k] = None
                continue
        if not (isinstance(v, list) and len(v) <= 500 and all(isinstance(i, str) and ITEM.fullmatch(i) for i in v)):
            raise ValueError(f"{k} must be a list of names")
        kw[k] = frozenset(v)
    for k in INTS:
        v = d.get(k)
        if v is not None and not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100_000_000):
            raise ValueError(f"{k} must be a whole number or absent")
        kw[k] = v
    own = d.get("embedded_names") or []
    if not (isinstance(own, list) and len(own) <= 500 and all(isinstance(i, str) and ITEM.fullmatch(i) for i in own)):
        raise ValueError("embedded_names must be a list of names")
    kw["embedded_names"] = frozenset(own)
    keys = d.get("value_names") or []
    if not (isinstance(keys, list) and len(keys) <= 500 and all(isinstance(i, str) and parameters.NAME.match(i) for i in keys)):
        raise ValueError("value_names must be a list of names")
    kw["value_names"] = frozenset(keys)
    if files and d.get("values"):
        kw["values"] = check_values(d["values"])
        kw["value_names"] = frozenset(kw["values"])
    if files and d.get("overlays"):
        import skills
        if not isinstance(d["overlays"], list):
            raise ValueError("overlays must be a list of roles")
        defs = tuple(skills.normalize_def(x) for x in d["overlays"])
        kw["embedded"] = defs
        kw["embedded_names"] = frozenset(x["name"] for x in defs)
    return Skillset(**kw)


def from_wire(text) -> Skillset:
    if not isinstance(text, str) or len(text) > MAX_WIRE:
        raise ValueError("the skillset in the message is missing or too large")
    try:
        return from_dict(json.loads(text))
    except json.JSONDecodeError as e:
        raise ValueError(f"the skillset in the message is not JSON: {e}") from None


def combine(a: Skillset | None, b: Skillset | None) -> Skillset | None:
    """The rules that satisfy both: allowed sets meet, refusals join, limits take the smaller, texts follow each other."""
    if a is None or b is None:
        return a or b
    def meet(x, y): return y if x is None else x if y is None else x & y
    def low(x, y): return y if x is None else x if y is None else min(x, y)
    return Skillset(
        name=a.name if a.name == b.name else f"{a.name} + {b.name}",
        description=a.description or b.description,
        roles=meet(a.roles, b.roles), deny_roles=a.deny_roles | b.deny_roles,
        tools=meet(a.tools, b.tools), deny_tools=a.deny_tools | b.deny_tools,
        credentials=meet(a.credentials, b.credentials),
        embedded_names=frozenset(n for n in a.embedded_names if b.allows_role(n)),    # the first one's roles (the task's), if the second allows them
        value_names=a.value_names | b.value_names,
        **{k: low(getattr(a, k), getattr(b, k)) for k in INTS},
        text="\n\n".join(dict.fromkeys(t for t in (a.text.strip(), b.text.strip()) if t)))      # the same text twice is said once


# ---------------------------------------------------------------- the file form

def parse(text: str) -> Skillset:
    """A skillset from the text of its file (see the top of this module). ValueError says what is wrong."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        raise ValueError("a skillset file must start with a --- frontmatter block")
    import skills
    if re.search(rf"^{re.escape(OLD_MARK)}", m.group(2), re.M):
        raise ValueError(GONE)
    planner, *blocks = re.split(rf"^{re.escape(skills.MARK)}[ \t]*\n", m.group(2), flags=re.M)
    meta, store = {}, {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key.startswith("secret.") or line.lstrip().startswith("secret."):      # (never quoted: it may hold a key)
            raise ValueError(NO_SECRETS)
        if key.startswith("param."):
            raise ValueError(NO_PARAMS)
        if sep and key.startswith(VALUE):
            store[key[len(VALUE):]] = value
            continue
        if not sep or key not in KEYS:
            raise ValueError(f"unknown skillset field {key!r}" if sep else f"not a 'key: value' line: {line.strip()[:40]!r}")
        if key in meta:
            raise ValueError(f"{key} is given twice")
        meta[key] = value
    if not meta.get("name"):
        raise ValueError("a skillset needs a name")
    d = {"name": meta["name"], "description": meta.get("description", ""), "text": planner.strip()}
    if blocks:
        d["overlays"] = [skills.def_from_text(b) for b in blocks]
    for k in LISTS:
        items = [i.strip() for i in meta.get(k, "").split(",") if i.strip()]
        if k.startswith("deny_"):
            d[k] = items
        elif items == ["none"]:
            d[k] = []                                          # allowed: nothing
        elif items and items != ["*"] and items != ["all"]:
            d[k] = items                                       # absent, blank, `*` or `all`: everything
    for k in INTS:
        if meta.get(k):
            if not meta[k].isdigit():
                raise ValueError(f"{k} must be a whole number")
            d[k] = int(meta[k])
    if store:
        d["values"] = store
    return from_dict(d, files=True)


def dump(sk: Skillset) -> str:
    """The Markdown text of a skillset; parse(dump(s)) is s."""
    for field in (sk.name, sk.description):
        if "\n" in field or "\r" in field:
            raise ValueError("the name and description must be one line")
    lines = ["---", f"name: {sk.name}"]
    if sk.description: lines.append(f"description: {sk.description}")
    for k in LISTS:
        v = getattr(sk, k)
        if v is None or (not v and k.startswith("deny_")): continue
        lines.append(f"{k}: {', '.join(sorted(v)) if v else 'none'}")
    for k in INTS:
        if getattr(sk, k) is not None: lines.append(f"{k}: {getattr(sk, k)}")
    for key in sorted(sk.values):
        v = sk.values[key]
        v = ", ".join(v) if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else str(v)
        if "\n" in v or "\r" in v:
            raise ValueError(f"the value {key} must be one line")
        lines.append(f"{VALUE}{key}: {v}")
    import skills
    if re.search(rf"^{re.escape(skills.MARK)}", sk.text, re.M):
        raise ValueError(f"the instructions must not have a line that starts with {skills.MARK}")
    out = ["\n".join([*lines, "---", sk.text.strip(), ""])]
    out += [f"{skills.MARK}\n{skills.def_text(d)}" for d in sk.embedded]
    return "\n".join(out)


def to_document(sk: Skillset) -> dict:
    """The JSON document of a skillset: its data form with `format`. It never holds a secret: only `@name`s."""
    d = sk.to_dict()
    doc = {"format": FORMAT, **{k: d[k] for k in ("name", "description", *LISTS, *INTS)}, "text": d["text"]}
    if sk.values: doc["values"] = {k: sk.values[k] for k in sorted(sk.values)}
    if sk.embedded: doc["overlays"] = [dict(x) for x in sk.embedded]
    return doc


def dump_json(sk: Skillset) -> str:
    """The JSON text of a skillset (the file, and the copy shown or downloaded); parse_json(dump_json(s)) is s."""
    return json.dumps(to_document(sk), indent=2, ensure_ascii=False) + "\n"


def parse_json(text: str) -> Skillset:
    """A skillset from its JSON document. ValueError says what is wrong, and never quotes a value typed for a secret."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise ValueError(f"not valid JSON: {getattr(e, 'msg', 'error')} (line {getattr(e, 'lineno', '?')}, column {getattr(e, 'colno', '?')})") from None
    if not isinstance(doc, dict):
        raise ValueError("a skillset is a JSON object")
    doc = dict(doc)
    if doc.pop("format", FORMAT) != FORMAT:
        raise ValueError(f"unknown skillset format: this code reads format {FORMAT}")
    if doc.pop("secrets", None) or doc.pop("secret_names", None):
        raise ValueError(NO_SECRETS)
    doc.pop("embedded_names", None)                               # a shown copy: the names come from the roles
    doc.pop("value_names", None)                                  # and from the values
    return from_dict(doc, files=True)


def parse_any(text: str) -> Skillset:
    """A skillset from a document in either form: JSON (starts with `{`) or Markdown with a frontmatter block."""
    if not isinstance(text, str):
        raise ValueError("a skillset document is text")
    return parse_json(text) if text.lstrip("\ufeff \t\r\n").startswith("{") else parse(text)


# ---------------------------------------------------------------- the catalog of skillsets

def builtin() -> dict[str, Skillset]:
    """The two skillsets that are code. `default` is deliberately small (the "slow evolving" plan, SLOW_EVOLVING.md): the
    spawnable roles of CORE_ROLES and nothing else, and everything in tests, demos and development runs under it. A role joins it
    one step at a time. `full` is the whole catalog, an explicit choice that nothing picks by itself."""
    return {DEFAULT: Skillset(name=DEFAULT, roles=CORE_ROLES,
                              description="The core roles only (lead, generalist, writer). It grows one step at a time: see SLOW_EVOLVING.md."),
            FULL: Skillset(name=FULL, description="Every role, tool and credential of the catalog, with the standard limits. Not used in tests.")}


def skillsets_dir() -> Path:
    return env.works_dir() / "skillsets"


def path_of(name: str, extension: str = "json") -> Path:
    """The file of a skillset by name (`.json`; the older `.md` with extension="md"); ValueError if the name could be anything
    but a plain file name."""
    from functions.session import clean_name
    return skillsets_dir() / f"{clean_name(name)}.{extension}"


def get(name: str) -> Skillset:
    """A skillset by name: the built-in one or a file in the work area. LookupError if there is none, ValueError if the file is bad."""
    if name in builtin():
        return builtin()[name]
    try:
        p = path_of(name)
        if not p.is_file():
            p = path_of(name, "md")                           # a file written before skillsets were JSON
    except ValueError:
        raise LookupError(f"no skillset {name!r}") from None
    if not p.is_file():
        raise LookupError(f"no skillset {name!r}")
    sk = (parse_json if p.suffix == ".json" else parse)(p.read_text(encoding="utf-8-sig"))
    if sk.name != p.stem:
        raise ValueError(f"{p.name}: the name inside ({sk.name!r}) must match the file name")
    return sk


def embedded_defs(named: Skillset) -> list[dict]:
    """The definitions of the roles `named` (the skillset a message carries: names only) lets a task use, read from the skillset's
    file now, so an edit counts for the next task. Only the roles the message names (a snapshot's), never one added to the file
    since. ValueError if the file no longer defines one of them. A message cannot bring a definition: this is the only way in."""
    if not named.embedded_names:
        return []
    try:
        sk = get(named.name)
    except LookupError:
        raise ValueError(f"the skillset {named.name!r} is gone, so the roles it defined are not available") from None
    mine = {x["name"]: x for x in sk.embedded}
    missing = sorted(named.embedded_names - set(mine))
    if missing:
        raise ValueError(f"the skillset {named.name!r} no longer defines the role(s) {', '.join(missing)}")
    return [mine[n] for n in sorted(named.embedded_names)]


def values_of(name) -> dict:
    """The `values` of the skillset called `name`, read from its file now (so an edit counts for the next task). {} for the
    built-in skillset or an unknown or unusable one; it never raises. `name` comes from a message, so it goes through the
    file-name check (a path or another folder is no skillset)."""
    if not isinstance(name, str) or not name or name in builtin():
        return {}
    try:
        return dict(get(name).values)
    except (LookupError, ValueError, OSError):
        return {}


def credential_info() -> dict[str, dict]:
    """Every name of .env some role of the catalog reads as a secret: the roles that use it, the ones that cannot work without it,
    and whether .env has it (yes or no: never the value)."""
    import skills
    from functions import requirements
    info = {}
    for s in skills.load().values():
        required = {parameters.target(s, slot) for slot in requirements.required_credentials(s)}
        for n in skills.stored_credentials(s):                        # the names the role's slots mean
            row = info.setdefault(n, {"roles": [], "required_by": []})
            row["roles"].append(s.name)
            if n in required: row["required_by"].append(s.name)
    for n, there in vault.sources(sorted(info)).items():
        info[n]["set"] = there
    return info


def task_values(rules: Skillset | None) -> dict:
    """The `values` a task runs under: those of its skillset, with the stack's floor (BOOTAGENTS_SKILLSET) over them, since the
    task cannot change what the floor sets (of two limits the lower one counts). RuntimeError if a value the task names is
    gone: it may be a restriction, so the task is not run without it."""
    if rules is None:
        return {}
    out = values_of(rules.name.split(" + ")[0])
    under = os.environ.get(VAR, "").strip()
    if under:
        low = values_of(under)
        merged = {**out, **low}
        for key in ("max_requests", "max_rounds"):
            try: merged[key] = min(int(out[key]), int(low[key]))
            except (KeyError, ValueError, TypeError): pass
        out = merged
    missing = sorted(rules.value_names - set(out))
    if missing:
        raise RuntimeError(f"the skillset {rules.name!r} no longer gives a value for {', '.join(missing)}: the task is not run without it")
    return out


def credential_status(sk: Skillset) -> list[dict]:
    """For each secret that a role this skillset lets run uses: who uses it, whether .env has it, whether the skillset hands it
    down, and what a missing one costs. Never a value."""
    import skills
    try:
        with skills.view(sk.embedded):
            token = parameters.use_layer(sk.values)
            try: return _credential_status(sk)
            finally: parameters.reset_layer(token)
    except ValueError:                                     # its roles are not valid: validate says so, there is nothing to show here
        return []


def _credential_status(sk: Skillset) -> list[dict]:
    import skills
    keys = {n for s in skills.load().values() for n in skills.model_keys(s)}
    out = []
    for n, row in sorted(credential_info().items()):
        roles = [r for r in row["roles"] if not skills.get(r).spawnable or sk.allows_role(r)]
        if not roles:
            continue
        needed = [r for r in roles if r in row["required_by"]]
        allowed = n in keys or sk.allows_credential(n)          # a model key is never withheld
        effect = ""
        if not allowed:
            effect = f"this skillset does not hand it down, so {', '.join(roles)} cannot use it"
        elif not row["set"]:
            effect = (f"{', '.join(needed)} cannot run without it" if needed
                      else "their model calls are answered by the offline stand-in" if n in keys
                      else f"{', '.join(roles)}: a tool that needs it may fail")
        out.append({"name": n, "roles": roles, "required": bool(needed), "allowed": allowed, "set": row["set"],
                    "model_key": n in keys, "effect": effect})
    return out


def listing() -> list[dict]:
    """Every skillset for the page: name, description, whether it is built in, a one-line summary or the error that makes it unusable."""
    out = [{"name": n, "description": s.description, "builtin": True, "summary": s.summary(), "error": "", "stored_as": "code"}
           for n, s in builtin().items()]
    d = skillsets_dir()
    stems = sorted({p.stem for p in [*d.glob("*.json"), *d.glob("*.md")]}) if d.is_dir() else []
    for stem in stems:
        stored = "json" if (d / f"{stem}.json").is_file() else "md"
        try:
            sk = get(stem)
            out.append({"name": sk.name, "description": sk.description, "builtin": False, "summary": sk.summary(), "error": "",
                        "stored_as": stored})
        except (ValueError, OSError, LookupError) as e:
            out.append({"name": stem, "description": "", "builtin": False, "summary": "", "error": str(e), "stored_as": stored})
    return out


def known_tools() -> list[str]:
    """Every tool name a skillset can allow or refuse: the registered tools, the web tools and the tools generated for sql roles."""
    import skills
    from functions import sql, tools, web
    tools.ensure_loaded()
    names = set(tools._REGISTRY) | {"web_fetch", "web_tables", "web_search", *web.SITE_TOOLS}
    for s in skills.load().values():
        if s.kind == "sql":
            names |= set(sql.TOOL_NAMES)
        if s.mcp:
            from functions import mcp_tools
            names |= set(mcp_tools.names(s.mcp))
    return sorted(names)


def tool_info() -> list[dict]:
    """What the form shows of each of known_tools(): what it does, the group it is listed under and its marks ("network",
    "writes"). The tools of an MCP server make a group of their own, `mcp:<server>`."""
    from functions import mcp_definitions, sql, tools, web
    names = known_tools()                                                    # (it loads the registry)
    made = [("", tools._REGISTRY), ("find", web.make_tools(web.Fetcher(("*",)), "brave")),
            ("find", web.make_site_tools("search https://example.com/", ("*",))),
            ("data", sql.make_tools(sql.SQLite(Path(env.ROOT) / "works" / "tool-info.db")))]     # described only, never opened

    def row(name, description, group, network, writes):
        return {"name": name, "description": description, "group": group,
                "marks": [mark for mark, there in (("network", network), ("writes", writes)) if there]}

    rows = {name: row(name, t.description, t.group or group or "other", t.network or group == "find", t.writes)
            for group, found in made for name, t in found.items()}
    for t in mcp_definitions.offered():
        name = f"{t['server']}__{t['tool']}"
        rows[name] = row(name, t["description"], f"mcp:{t['server']}", True, t["writes"])
    return [rows.get(n) or row(n, "", "other", False, False) for n in names]


def validate(sk: Skillset) -> None:
    """ValueError unless the skillset can be saved: a plain name, roles and tools that exist, sensible limits."""
    import skills
    from functions.session import clean_name
    from functions.task import MAX_AGENTS, MAX_CHILDREN, MAX_DEPTH
    if clean_name(sk.name) != sk.name:
        raise ValueError("the name must not start or end with spaces")
    if sk.name in builtin():
        raise ValueError(f"{sk.name!r} is built in and cannot be replaced")
    found = skills.embedded_skills(sk.embedded)                       # the roles it defines are checked like user skills
    roles = {s.name for s in skills.load().values() if s.spawnable} | {n for n, s in found.items() if s.spawnable}
    for k in ("roles", "deny_roles"):
        bad = sorted((getattr(sk, k) or frozenset()) - roles)
        if bad:
            raise ValueError(f"{k}: no such role to start as a sub-agent: {', '.join(bad)}")
    known = set(known_tools())
    for k in ("tools", "deny_tools"):
        bad = sorted((getattr(sk, k) or frozenset()) - known)
        if bad:
            raise ValueError(f"{k}: no such tool: {', '.join(bad)}")
    vault.check_names(sorted(sk.credentials or ()))
    with skills.view(sk.embedded):
        _validate_values(sk)
    for k in INTS:                                                       # the same rule as for a role's and a task's
        guard, v = properties.ALL_GUARDS[k], getattr(sk, k)
        if v is not None and not guard.least <= v <= guard.most:
            raise ValueError(f"{k} must be from {guard.least} to {guard.most}")
    if len(sk.text) > MAX_TEXT:
        raise ValueError(f"the instructions are at most {MAX_TEXT} characters")


def _validate_values(sk: Skillset) -> None:
    """The skillset's values and roles, against the catalog they are used with: every name is a property some role has, a shared
    value widens no role the skillset lets run, and a plain one never refers to a secret."""
    import skills
    values = check_values(sk.values)
    plain, slots = parameters.declarations(parameters.catalog(sk.embedded))
    mine = [v for k, v in values.items() if k in properties.secrets() or k in slots]           # what this skillset itself
    mine += [d.get(k) for d in sk.embedded for k in properties.secrets()]                       # uses as a secret, unsaved as it is
    mine += [v for d in sk.embedded for k, v in d.get("params", {}).items() if k in slots]
    secrets = parameters.secret_names() | {v.strip()[1:] for v in mine if refs.is_ref(v)}
    for key, value in values.items():
        if key in properties.shared():
            if key not in properties.secrets() and refs.is_ref(value):
                refs.plain_ref(key, value, secrets)
            continue
        parameters.check_entry(key, value, plain, slots)
        if key not in slots and refs.is_ref(value):
            refs.plain_ref(key, value, secrets)
    token = parameters.use_layer(values)
    try:
        for s in skills.load().values():
            if s.spawnable and not sk.allows_role(s.name):
                continue
            if s.problems:
                raise ValueError(f"the role {s.name}: {'; '.join(s.problems)}")
    finally:
        parameters.reset_layer(token)


def reaches(sk: Skillset) -> list[str]:
    """What a skillset points at, in words, for the person who is about to save one they did not write (an import): the address,
    database and stored credentials of each role it defines, and the credentials its settings point other roles to. Names only."""
    import skills
    out = []
    try:
        with skills.view(sk.embedded) as roles:
            token = parameters.use_layer(sk.values)
            try:
                for name in sorted(roles):
                    s = skills.get(name)
                    where = ([f"reads the folder {s.endpoint}"] if s.kind == "files" and s.endpoint else
                             [f"calls {s.endpoint}"] if s.endpoint else
                             [f"reads {'any public site' if '*' in s.sites else ', '.join(s.sites)}"] if s.kind == "web" else
                             [f"works on the file {s.database}"] if s.database else [])
                    used = [f"@{parameters.target(s, slot)}" for slot in skills.own_credentials(s) if slot != refs.MODEL_KEY or slot in s.own]
                    if used: where.append(f"uses {', '.join(used)}")
                    out.append(f"{name} (based on {s.based_on}): {'; '.join(where) or 'nothing of its own'}")
            finally:
                parameters.reset_layer(token)
    except ValueError:                                     # its roles are not valid: validate says so
        return []
    out += [f"every role: {k} = {v}" for k, v in sorted(sk.values.items())]
    return out


def warnings(sk: Skillset) -> list[str]:
    """What this skillset takes away from the roles it allows (a credential a role cannot work without, the tools a role is built
    on), so the page can say it. Not an error: a skillset may refuse them on purpose, and the planner is then told the role is
    unusable. See functions.requirements."""
    import skills
    from functions import requirements
    try:
        with skills.view(sk.embedded):
            return requirements.skillset_warnings(sk)
    except ValueError:                                     # its roles are not valid: validate says so
        return []


def tools_needed(sk: Skillset) -> list[str]:
    """What "the tools follow the roles" stands for: the tools the roles `sk` lets run are built on, as they are under it (its
    own roles and its shared values), and the one every agent with a model has to return a file."""
    import skills
    from functions.core.llm_agent import ATTACH

    def used() -> set:
        return {t for s in skills.load().values() if s.spawnable and sk.allows_role(s.name) for t in skills.role_tools(s)}
    try:
        with skills.view(sk.embedded):
            token = parameters.use_layer(sk.values)
            try: found = used()
            finally: parameters.reset_layer(token)
    except ValueError:                                     # its own roles are not valid yet: validate says so
        found = used()
    return sorted(found | {ATTACH})


def save(sk: Skillset) -> Path:
    """Validate and write a skillset to the work area (replacing one of the same name)."""
    validate(sk)
    p = path_of(sk.name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")                     # write, then replace: never a half-written file
    tmp.write_text(dump_json(sk), encoding="utf-8")
    os.replace(tmp, p)
    old = path_of(sk.name, "md")
    if old.is_file():                                      # the older form of this skillset is now replaced
        old.unlink()
    return p


def delete(name: str) -> None:
    if name in builtin():
        raise ValueError(f"{name!r} is built in and cannot be deleted")
    files = [p for p in (path_of(name), path_of(name, "md")) if p.is_file()]
    if not files:
        raise LookupError(f"no skillset {name!r}")
    for p in files:
        p.unlink()


def snapshot(sk: Skillset) -> dict:
    """What a session keeps of its skillset: the policy itself, so the session can be read (and re-run) after the file changes,
    and a short hash of each user skill the policy lets it use, so a later edit of one of those shows."""
    import skills
    bases = {x["role"] for x in sk.embedded}                                          # a user role an overlay narrows counts too
    allowed = [n for n in skills.user_names() if sk.allows_role(n) or n in bases]
    own = {x["name"]: skills.def_hash(x) for x in sk.embedded}                        # the roles it defines, by hash
    return {"name": sk.name, "policy": sk.to_dict(), "user_skills": skills.user_hashes(allowed), **({"embedded": own} if own else {})}


def floor() -> Skillset | None:
    """The skillset every agent of this stack applies (BOOTAGENTS_SKILLSET), or None. ValueError/LookupError if it is named but unusable."""
    name = os.environ.get(VAR, "").strip()
    if not name:
        return None
    sk = get(name)
    return None if sk.is_open else sk
