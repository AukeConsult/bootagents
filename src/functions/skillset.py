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
    credentials: brave_api_key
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

**Secrets.** The file may also hold the values of credentials, one `secret.<name>: <value>` line each (`secret.brave_api_key: ...`).
The file is the only place a value lives: `Skillset.secrets` is filled by `parse` and written by `dump`, and is left out of
repr, comparison, `to_dict`, `to_wire`, `snapshot`, `summary` and every API answer, so a value never reaches a message, a session,
a log or the page. What travels is `secret_names` (names only). A top-level agent that receives a task under a skillset with
secret names reads the values from the file itself (`secrets_of`, in Agent.execute) and holds them for that task only, through
functions.vault; sub-agents get them from it through the existing credential hand-down, never from the file.

**Roles of its own.** A skillset can define roles (`skills` in the JSON document, or `=== skill ===` blocks after the planner text in
the Markdown form), each a skill as in works/skills (`{"fields": {...}, "instructions": "..."}`, checked by
`skills.embedded_skills`): they bring no code, may not take the name of another role, and a role a skillset defines is allowed by
it (`deny_roles` still refuses it). The definitions are only ever in the skillset's file: what travels is `embedded_names`, the names
(like `secret_names`), and a message that carries definitions is refused. A top-level agent reads the definitions for the task's
skillset from the file (`embedded_defs`) and holds them for that task (`skills.use_embedded`); a sub-agent is handed them by its
parent on its stdin (`skills.embedded_wire`, `skills.adopt`), so a role lives for the tasks of that skillset only."""
import hashlib, json, os, re
from dataclasses import dataclass, field, replace
from pathlib import Path

from functions import env, vault

VAR = "BOOTAGENTS_SKILLSET"        # the skillset every agent of this stack applies, besides the one a task brings
DEFAULT = "default"
MAX_WIRE = 20_000                  # the most characters of a skillset that is accepted from a message
MAX_TEXT = 4_000
ITEM = re.compile(r"[\w.-]{1,64}")
INTS = ("max_depth", "max_agents", "max_children", "max_tokens")
LISTS = ("roles", "deny_roles", "tools", "deny_tools", "credentials")
KEYS = ("name", "description", *LISTS, *INTS)
SECRET = "secret."                 # the prefix of a secret line in the file: `secret.brave_api_key: <value>`
FORMAT = 1                         # the version of the JSON document (`format` in it)
HIDDEN = "(hidden)"                # what a shown or downloaded copy has in place of a secret value (never read back as one)
MAX_SECRET = 4_096                 # characters of one value
SKILL_MARK = "=== skill ==="       # in the Markdown form, the line that starts the definition of a role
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
    secret_names: frozenset = frozenset()     # the credentials this skillset holds a value for (names travel, values never do)
    secrets: dict = field(default_factory=dict, repr=False, compare=False)   # name -> value, only from the file: see the module text
    embedded_names: frozenset = frozenset()   # the roles this skillset defines (names travel, definitions never do)
    embedded: tuple = field(default=(), repr=False, compare=False)           # their definitions, only from the file: see the module text

    # ---- what it allows
    @property
    def is_open(self) -> bool:
        """True if it restricts nothing and says nothing: it need not travel with the tasks."""
        return (self.roles is None and not self.deny_roles and self.tools is None and not self.deny_tools
                and self.credentials is None and all(getattr(self, k) is None for k in INTS) and not self.text.strip()
                and not self.secret_names and not self.embedded_names)     # (it must travel, so the agent knows to read its secrets and roles)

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
        if self.secret_names: bits.append(f"secrets for: {', '.join(sorted(self.secret_names))}")      # names only
        return "; ".join(bits)

    # ---- the data form (a session's snapshot, the message metadata)
    def to_dict(self) -> dict:
        d = {"name": self.name, "description": self.description, "text": self.text}
        for k in LISTS:
            v = getattr(self, k)
            d[k] = None if v is None else sorted(v)
        for k in INTS:
            d[k] = getattr(self, k)
        if self.secret_names: d["secret_names"] = sorted(self.secret_names)           # names only, and only when there are some
        if self.embedded_names: d["embedded_names"] = sorted(self.embedded_names)     # so are the names of the roles it defines
        return d

    def to_wire(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"), ensure_ascii=False)


def from_dict(d, files: bool = False) -> Skillset:
    """A skillset from its data form, strictly: ValueError for anything that is not exactly that. With `files` (a document, the
    file or the page's form: never a message) it may also define roles (`skills`); a message that does is refused."""
    if not isinstance(d, dict):
        raise ValueError("a skillset is a JSON object")
    unknown = set(d) - {*KEYS, "text", "secret_names", "embedded_names", *(("skills",) if files else ())}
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
    names = d.get("secret_names") or []
    if not (isinstance(names, list) and len(names) <= 500 and all(isinstance(i, str) and ITEM.fullmatch(i) for i in names)):
        raise ValueError("secret_names must be a list of names")
    kw["secret_names"] = frozenset(names)
    own = d.get("embedded_names") or []
    if not (isinstance(own, list) and len(own) <= 500 and all(isinstance(i, str) and ITEM.fullmatch(i) for i in own)):
        raise ValueError("embedded_names must be a list of names")
    kw["embedded_names"] = frozenset(own)
    if files and d.get("skills"):
        import skills
        if not isinstance(d["skills"], list):
            raise ValueError("skills must be a list of roles")
        defs = tuple(skills.normalize_def(x) for x in d["skills"])
        kw["embedded"] = defs
        kw["embedded_names"] = frozenset(str(x["fields"].get("name", "")).strip() for x in defs) - {""}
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
        **{k: low(getattr(a, k), getattr(b, k)) for k in INTS},
        text="\n\n".join(dict.fromkeys(t for t in (a.text.strip(), b.text.strip()) if t)))      # the same text twice is said once


# ---------------------------------------------------------------- the file form

def parse(text: str) -> Skillset:
    """A skillset from the text of its file (see the top of this module). ValueError says what is wrong."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        raise ValueError("a skillset file must start with a --- frontmatter block")
    planner, *blocks = re.split(rf"^{re.escape(SKILL_MARK)}[ \t]*\n", m.group(2), flags=re.M)
    meta, secrets = {}, {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key.startswith(SECRET) or line.lstrip().startswith(SECRET):          # a secret line: never quote it in an error
            name = key[len(SECRET):]
            if not sep or not name:
                raise ValueError("a secret line is 'secret.<credential name>: <value>'")
            if not vault.valid_name(name):
                raise ValueError(f"secret.{name[:40]}: credential names are lowercase letters, digits and _, starting with a letter")
            if name in secrets:
                raise ValueError(f"the secret for {name} is given twice")
            if not value:
                raise ValueError(f"the secret for {name} is empty (remove the line instead)")
            if value != HIDDEN:                                  # a shown copy has no value: nothing to keep
                secrets[name] = value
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
        import skills
        d["skills"] = [skills.def_from_text(b) for b in blocks]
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
    sk = from_dict(d, files=True)
    return replace(sk, secrets=secrets, secret_names=frozenset(secrets)) if secrets else sk


def dump(sk: Skillset, mask: bool = False) -> str:
    """The file text of a skillset; parse(dump(s)) is s, secrets included. With `mask` the secret lines say `(hidden)` instead of the
    value: the text for a screen or a download, which never has one."""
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
    for name in sorted(sk.secrets if not mask else sk.secret_names):
        value = HIDDEN if mask else sk.secrets[name]
        if "\n" in value or "\r" in value:
            raise ValueError(f"the secret for {name} must be one line")
        lines.append(f"{SECRET}{name}: {value}")
    if re.search(rf"^{re.escape(SKILL_MARK)}", sk.text, re.M):
        raise ValueError(f"the instructions must not have a line that starts with {SKILL_MARK}")
    out = ["\n".join([*lines, "---", sk.text.strip(), ""])]
    if sk.embedded:
        import skills
        out += [f"{SKILL_MARK}\n{skills.def_text(d)}" for d in sk.embedded]
    return "\n".join(out)


def to_document(sk: Skillset, mask: bool = False) -> dict:
    """The JSON document of a skillset: its data form with `format`, and the secrets: the values for the file, or with `mask` (for
    a screen or a download, which never has a value) only their names in `secret_names`."""
    d = sk.to_dict()
    doc = {"format": FORMAT, **{k: d[k] for k in ("name", "description", *LISTS, *INTS)}, "text": d["text"]}
    if sk.embedded: doc["skills"] = [dict(x) for x in sk.embedded]                   # roles hold credential names, never values
    if mask:
        if sk.secret_names: doc["secret_names"] = sorted(sk.secret_names)
    elif sk.secrets:
        doc["secrets"] = {n: sk.secrets[n] for n in sorted(sk.secrets)}
    return doc


def dump_json(sk: Skillset, mask: bool = False) -> str:
    """The JSON text of a skillset (the file, or with `mask` the copy for a screen or a download); parse_json(dump_json(s)) is s."""
    return json.dumps(to_document(sk, mask), indent=2, ensure_ascii=False) + "\n"


def parse_json(text: str) -> Skillset:
    """A skillset from its JSON document. ValueError says what is wrong, and never quotes a secret value."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise ValueError(f"not valid JSON: {getattr(e, 'msg', 'error')} (line {getattr(e, 'lineno', '?')}, column {getattr(e, 'colno', '?')})") from None
    if not isinstance(doc, dict):
        raise ValueError("a skillset is a JSON object")
    doc = dict(doc)
    if doc.pop("format", FORMAT) != FORMAT:
        raise ValueError(f"unknown skillset format: this code reads format {FORMAT}")
    secrets = doc.pop("secrets", None) or {}
    doc.pop("secret_names", None)                                 # a copy that was shown: the names come from the values
    doc.pop("embedded_names", None)                               # likewise: the names come from the roles
    if not isinstance(secrets, dict):
        raise ValueError('secrets must be {"credential name": "value"}')
    kept = {}
    for name, value in secrets.items():
        if not (isinstance(name, str) and vault.valid_name(name)):
            raise ValueError(f"secrets: {str(name)[:40]!r} is not a credential name (lowercase letters, digits and _)")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"the secret for {name} must be a non-empty text")
        if value != HIDDEN:
            kept[name] = value
    sk = from_dict(doc, files=True)
    return replace(sk, secrets=kept, secret_names=frozenset(kept)) if kept else sk


def parse_any(text: str) -> Skillset:
    """A skillset from a document in either form: JSON (starts with `{`) or Markdown with a frontmatter block."""
    if not isinstance(text, str):
        raise ValueError("a skillset document is text")
    return parse_json(text) if text.lstrip("\ufeff \t\r\n").startswith("{") else parse(text)


# ---------------------------------------------------------------- the catalog of skillsets

def builtin() -> dict[str, Skillset]:
    return {DEFAULT: Skillset(name=DEFAULT, description="Every role, tool and credential of the catalog, with the standard limits.")}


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
    mine = {x["fields"].get("name"): x for x in sk.embedded}
    missing = sorted(named.embedded_names - set(mine))
    if missing:
        raise ValueError(f"the skillset {named.name!r} no longer defines the role(s) {', '.join(missing)}")
    return [mine[n] for n in sorted(named.embedded_names)]


def secrets_of(name) -> dict[str, str]:
    """The secret values stored in the skillset called `name`: read from its file, now (so an edit counts for the next task).
    {} for the built-in skillset, an unknown or unusable one, or one without secrets; it never raises. `name` comes from a
    message, so it goes through the file-name check (a path or another folder is no skillset)."""
    if not isinstance(name, str) or not name or name in builtin():
        return {}
    try:
        return dict(get(name).secrets)
    except (LookupError, ValueError, OSError):
        return {}


def credential_info() -> dict[str, dict]:
    """Every credential some role of the catalog uses: the roles that use it, the ones that cannot work without it, and whether
    secrets.env / the environment has a value (yes or no: never the value). What the Skillsets page builds its secret inputs from."""
    import skills
    from functions import requirements
    info = {}
    for s in skills.load().values():
        for n in skills.credentials_of(s):
            row = info.setdefault(n, {"roles": [], "required_by": []})
            row["roles"].append(s.name)
            if n in requirements.required_credentials(s): row["required_by"].append(s.name)
    for n, found in vault.sources(sorted(info)).items():
        info[n].update(file=found["file"], environment=found["environment"])
    return info


def credential_status(sk: Skillset) -> list[dict]:
    """For each credential that a role this skillset lets run uses: who uses it, where its value would come from (the skillset,
    secrets.env, the environment: in that order, else missing), whether the skillset hands it down, and what a missing one costs.
    Never a value."""
    import skills
    try:
        with skills.view(sk.embedded):
            return _credential_status(sk)
    except ValueError:                                     # its roles are not valid: validate says so, there is nothing to show here
        return []


def _credential_status(sk: Skillset) -> list[dict]:
    import skills
    out = []
    for n, row in sorted(credential_info().items()):
        roles = [r for r in row["roles"] if not skills.get(r).spawnable or sk.allows_role(r)]
        if not roles:
            continue
        source = "skillset" if n in sk.secret_names else "secrets.env" if row["file"] else "environment" if row["environment"] else "missing"
        needed = [r for r in roles if r in row["required_by"]]
        allowed = sk.allows_credential(n)
        effect = ""
        if not allowed:
            effect = f"this skillset does not hand it down, so {', '.join(roles)} cannot use it"
        elif source == "missing":
            effect = f"{', '.join(needed)} cannot run without it" if needed else f"{', '.join(roles)}: a tool that needs it will fail"
        out.append({"name": n, "roles": roles, "required": bool(needed), "allowed": allowed, "source": source,
                    "skillset": n in sk.secret_names, "file": row["file"], "environment": row["environment"], "effect": effect})
    return out


def listing() -> list[dict]:
    """Every skillset for the page: name, description, whether it is built in, a one-line summary or the error that makes it unusable."""
    out = [{"name": n, "description": s.description, "builtin": True, "summary": s.summary(), "error": "", "secret_names": [], "stored_as": "code"}
           for n, s in builtin().items()]
    d = skillsets_dir()
    stems = sorted({p.stem for p in [*d.glob("*.json"), *d.glob("*.md")]}) if d.is_dir() else []
    for stem in stems:
        stored = "json" if (d / f"{stem}.json").is_file() else "md"
        try:
            sk = get(stem)
            out.append({"name": sk.name, "description": sk.description, "builtin": False, "summary": sk.summary(), "error": "",
                        "secret_names": sorted(sk.secret_names), "stored_as": stored})        # names only, never a value
        except (ValueError, OSError, LookupError) as e:
            out.append({"name": stem, "description": "", "builtin": False, "summary": "", "error": str(e), "secret_names": [], "stored_as": stored})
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
    return sorted(names)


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
    vault.check_names(sorted(sk.secrets))
    with skills.view(sk.embedded):
        known_credentials = {n for s in skills.load().values() for n in skills.credentials_of(s)}
    for name, value in sk.secrets.items():
        if name not in known_credentials:
            raise ValueError(f"no role of the catalog uses a credential called {name}")
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_SECRET or any(ord(c) < 32 for c in value):
            raise ValueError(f"the secret for {name} must be one line of text, at most {MAX_SECRET} characters")
    for k, top in (("max_depth", MAX_DEPTH), ("max_agents", MAX_AGENTS), ("max_children", MAX_CHILDREN)):
        v = getattr(sk, k)
        if v is not None and not 0 <= v <= top:
            raise ValueError(f"{k} must be from 0 to {top} (the standard limit)")
    if sk.max_tokens is not None and not 1_000 <= sk.max_tokens <= 10_000_000:
        raise ValueError("max_tokens must be from 1000 to 10000000")
    if len(sk.text) > MAX_TEXT:
        raise ValueError(f"the instructions are at most {MAX_TEXT} characters")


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


def save(sk: Skillset) -> Path:
    """Validate and write a skillset to the work area (replacing one of the same name)."""
    validate(sk)
    p = path_of(sk.name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")                     # write, then replace: never a half-written file
    tmp.write_text(dump_json(sk), encoding="utf-8")
    if sk.secrets and os.name != "nt":
        tmp.chmod(0o600)                                   # a file with values in it is for its owner only (Windows has no such bit)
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
    allowed = [n for n in skills.user_names() if sk.allows_role(n)]
    own = {x["fields"]["name"]: skills.def_hash(x) for x in sk.embedded}              # the roles it defines, by hash
    return {"name": sk.name, "policy": sk.to_dict(), "user_skills": skills.user_hashes(allowed), **({"embedded": own} if own else {})}


def floor() -> Skillset | None:
    """The skillset every agent of this stack applies (BOOTAGENTS_SKILLSET), or None. ValueError/LookupError if it is named but unusable."""
    name = os.environ.get(VAR, "").strip()
    if not name:
        return None
    sk = get(name)
    return None if sk.is_open else sk
