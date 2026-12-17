"""Parameters: the settings a role asks for, and the `values` of the task's skillset (level 3 of a property's value).

A role declares each one in its skill file, one line per parameter:

    param.language: string; default=English; The language to write in
    param.max_items: int; required; min=1; max=50; How many items to list
    param.authkey: secret; default=@main_key; The API key of the service

that is `param.<name>: <type>[; required][; default=<value>][; min=<n>][; max=<n>][; choices=<a>|<b>]; <what it is>`.
The types are in TYPES. A default, a value of a skillset and a value of a skillset's own role may each be a literal or `@name`,
the name of a value in `.env` (functions.refs); a `secret` one is only ever `@name`. The highest level that sets it wins: the
skillset's own role, the skillset's `values`, the role's default. A required parameter without a value stops the role: it
refuses its tasks and a loop agent does not offer it.

**Credential slots.** A secret is read through a slot: the name the role's code uses (`vault.get("authkey")`, in a tool that
declares it). `target` answers which value of `.env` the slot means. Every credential a role reads is a slot: its `secret`
parameters, its `credentials:`, its tools', its connection, its model key (`llm_key`) and `auth_token`, the token of the site
or API the role calls, which means `<role>_auth_token` unless a skillset's own role points it elsewhere.

The rules are code, not prompt: only a declared parameter is read, every value is type-checked when it is saved and again when
a task arrives, and a value or a slot's target is never taken from a task, a message or a model. Plain parameters are **not
secrets** (their values are shown on the page and put into the model's prompt).

An agent takes its role's values once, at intake (Agent.load_params), and holds them for that task (`use`): code reads them
with `get`, and a live LLM agent has them in its system prompt."""
import contextvars
import math
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from functions import env, properties, refs

PREFIX = "param."                    # the frontmatter key of a declaration: param.<name>
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
SECRET = "secret"                    # the type of a credential slot: its value is only ever @name
TYPES = ("string", "int", "number", "bool", "choice", "list", "url", SECRET)
MAX_PARAMS = 200                     # entries of a skillset's `values`
MAX_TEXT = 2000                      # characters of one value
MAX_ITEMS = 100                      # items of a list value
PER_ROLE = properties.per_role()      # slots that are each role's own: never shared under the bare name (one token per service)

_task: contextvars.ContextVar[dict] = contextvars.ContextVar("params_task", default={})   # the values of the task this context runs (never mutated)
_layer: contextvars.ContextVar[dict] = contextvars.ContextVar("params_layer", default={})  # the `values` of the task's skillset (never mutated)


@dataclass(frozen=True)
class Param:
    name: str
    type: str = "string"
    description: str = ""
    required: bool = False
    default: str | None = None           # as written; checked like a stored value
    minimum: float | None = None         # int and number
    maximum: float | None = None
    choices: tuple[str, ...] = ()        # choice
    own: bool = False                    # a skillset's role set it: only a `role.name` entry overrides it, never a shared one

    def info(self) -> dict:
        return {"name": self.name, "type": self.type, "description": self.description, "required": self.required,
                "default": self.default, "min": self.minimum, "max": self.maximum, "choices": list(self.choices)}


# ---------------------------------------------------------------- declarations

def parse_declaration(name: str, text: str) -> Param:
    """One `param.<name>: ...` line. ValueError says what is wrong."""
    if not isinstance(name, str) or not NAME.match(name):
        raise ValueError(f"a parameter name is lowercase letters, digits and _, starting with a letter (not {str(name)[:40]!r})")
    parts = [p.strip() for p in str(text).split(";")]
    kind = parts[0]
    if kind.startswith(("#", "@")):
        raise ValueError(f"param.{name}: write the type first; a credential is 'param.{name}: secret; default=@name; what it is'")
    if kind not in TYPES:
        raise ValueError(f"param.{name}: the type must be one of {', '.join(TYPES)}, not {kind[:40]!r}")
    opts, description = {}, []
    for i, part in enumerate(parts[1:], 1):
        key, sep, value = part.partition("=")
        key = key.strip()
        if part == "required":
            opts["required"] = True
        elif sep and key == "default":
            opts["default"] = value.strip()
        elif sep and key in ("min", "max"):
            if kind not in ("int", "number"):
                raise ValueError(f"param.{name}: only an int or number parameter has {key}")
            try: opts["minimum" if key == "min" else "maximum"] = float(value)
            except ValueError: raise ValueError(f"param.{name}: {key} must be a number") from None
        elif sep and key == "choices":
            if kind != "choice":
                raise ValueError(f"param.{name}: only a choice parameter has choices")
            opts["choices"] = tuple(c.strip() for c in value.split("|") if c.strip())
        else:                                             # the description: the rest, which may hold ; itself
            description = parts[i:]
            break
    p = Param(name=name, type=kind, description="; ".join(description).strip(), **opts)
    if kind == "choice" and not p.choices:
        raise ValueError(f"param.{name}: a choice parameter needs choices=a|b")
    if p.default is not None:
        try: check_entry_value(p, p.default)
        except ValueError as e: raise ValueError(f"the default of {e}") from None
    return p


def declared(meta: dict) -> tuple[Param, ...]:
    """The parameters declared by a skill's frontmatter (or form fields), in the order written."""
    return tuple(parse_declaration(k[len(PREFIX):], v) for k, v in meta.items() if isinstance(k, str) and k.startswith(PREFIX))


# ---------------------------------------------------------------- values

def _line(name: str, value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty text")
    value = value.strip()
    if len(value) > MAX_TEXT or any(ord(c) < 32 for c in value):
        raise ValueError(f"{name} must be one line of at most {MAX_TEXT} characters")
    return value


def check_value(p: Param, value):
    """The value in the parameter's type (a text is read as that type, so `"5"` is the int 5). ValueError says why not."""
    n = p.name
    if p.type == SECRET:
        return "@" + refs.secret_ref(n, value)                  # (a literal is refused and never echoed)
    if p.type == "bool":
        if isinstance(value, bool): return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"): return value.strip().lower() == "true"
        raise ValueError(f"{n} must be true or false")
    if p.type in ("int", "number"):
        word = "a whole number" if p.type == "int" else "a number"
        if isinstance(value, str):
            try: value = int(value.strip()) if p.type == "int" else float(value.strip())
            except ValueError: raise ValueError(f"{n} must be {word}") from None
        ok = int if p.type == "int" else (int, float)
        if isinstance(value, bool) or not isinstance(value, ok) or (isinstance(value, float) and not math.isfinite(value)):
            raise ValueError(f"{n} must be {word}")
        if p.minimum is not None and value < p.minimum: raise ValueError(f"{n} must be at least {p.minimum:g}")
        if p.maximum is not None and value > p.maximum: raise ValueError(f"{n} must be at most {p.maximum:g}")
        return value
    if p.type == "list":
        items = value.split(",") if isinstance(value, str) else value
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            raise ValueError(f"{n} must be a list of at most {MAX_ITEMS} texts")
        items = [_line(n, i) for i in items if not (isinstance(i, str) and not i.strip())]
        if not items:
            raise ValueError(f"{n} must have at least one item")
        return items
    value = _line(n, value)
    if p.type == "choice" and value not in p.choices:
        raise ValueError(f"{n} must be one of {', '.join(p.choices)}")
    if p.type == "url":
        try: u = urlsplit(value); host = u.hostname
        except ValueError: host = None
        if not host or u.scheme not in ("http", "https") or u.username or u.password or " " in value:
            raise ValueError(f"{n} must be an http(s) address without a user name or password")
    return value


def check_entry_value(p: Param, value):
    """What may be *written* for a parameter (a default, a skillset's value, an overlay's): `@name`, or for a plain one a literal."""
    if p.type != SECRET and refs.is_ref(value):
        return value.strip()                                    # read and checked when it is used (expand)
    return check_value(p, value)


def expand(p: Param, ref: str, secrets=None):
    """The value a plain parameter's `@name` stands for, read from .env and checked. ValueError says why not."""
    name = refs.plain_ref(p.name, ref, secret_names() if secrets is None else secrets)
    raw = env.value(name)
    if not raw:
        raise ValueError(f"{p.name} refers to @{name}, which is not in .env")
    return check_value(p, raw)


# ---------------------------------------------------------------- the values of the task's skillset (level 3)

def use_layer(values: dict) -> contextvars.Token:
    """From here on, in this context, `values` are the task's skillset values. Undo with reset_layer(token)."""
    return _layer.set(dict(values))


def reset_layer(token: contextvars.Token) -> None:
    _layer.reset(token)


def layer() -> dict:
    return _layer.get()


def resolve(declarations, role: str = "", values=None) -> tuple[dict, list[str]]:
    """(the values of these plain parameters, what is wrong). A skillset role's own value, else the skillset's `values`, else the
    default; a required one with none, a name that is not in .env or a value that does not fit its declaration is a problem. A
    secret gives no value: see `target`; whether its value exists is the role's requirement (functions.requirements)."""
    values = layer() if values is None else values
    out, problems = {}, []
    for p in declarations:
        raw = p.default if p.own else values.get(p.name, p.default)
        if p.type == SECRET:
            if raw is not None and not refs.is_ref(raw):
                problems.append(f"the parameter {p.name} is secret: it takes @name, never the value itself")
            continue
        if raw is None:
            if p.required:
                problems.append(f"the parameter {p.name} is not set: give it a value in the skillset")
            continue
        try:
            out[p.name] = expand(p, raw) if refs.is_ref(raw) else check_value(p, raw)
        except ValueError as e:
            problems.append(f"the parameter {e}")
    return out, problems


# ---------------------------------------------------------------- credential slots

def target(skill, slot: str, values=None) -> str:
    """The name of the value in .env that the slot `slot` of this role means: what the skillset's own role says, else the
    skillset's `values` (never for a PER_ROLE slot), else the role's declared `@name`, else `llm_key` for the model key,
    `<role>_auth_token` for a PER_ROLE slot, else the slot's own name. (A value that is no `@name` is ignored here.)"""
    values = layer() if values is None else values
    declared = next((p for p in skill.params if p.name == slot and p.type == SECRET), None)
    mine = slot in skill.own or (declared is not None and declared.own)
    if declared is None and slot.endswith(refs.MCP_KEY_ENDING):
        return slot                             # an MCP server's key: pointing it elsewhere would send another secret to that server
    if not mine and slot not in PER_ROLE and refs.is_ref(values.get(slot)):
        return values[slot].strip()[1:]
    if declared is not None and declared.default:
        return declared.default[1:]
    if slot == refs.MODEL_KEY:
        return skill.llm_key or refs.MODEL_KEY
    if slot in PER_ROLE:
        return properties.default(slot).format(role=skill.name)[1:]
    return slot


def bad_slots(skill, slots, values=None) -> list[str]:
    """The slots that the skillset's values give something other than a @name."""
    values = layer() if values is None else values
    return [f"{slot} is secret: the skillset must give it @name, never the value itself"
            for slot in slots if slot not in PER_ROLE and slot in values and not refs.is_ref(values[slot])]


def secret_names() -> frozenset[str]:
    """Every name of .env that some secret property refers to, in any role of the catalog or any saved skillset: a property that
    is not secret may not refer to one. Reads the roles and files as written (nothing is resolved here)."""
    import skills
    from functions import skillset, tools
    out = {refs.MODEL_KEY}

    def add(value):
        if refs.is_ref(value): out.add(value.strip()[1:])

    roles = skills.raw_catalog().values()
    secret_slots = set()
    for s in roles:
        out.update(s.credentials)
        out.update(n for n in (s.connection, s.llm_key) if n)
        if s.mcp:
            from functions import mcp_tools
            out.update(mcp_tools.keys(s.mcp))
        for t in s.tools:
            try: out.update(tools.get(t).credentials)
            except (KeyError, ValueError, LookupError): pass
        if s.handler:
            try: out.update(tools.resolve_handler(s.handler).credentials)
            except (KeyError, ValueError, LookupError, ImportError): pass
        for p in s.params:
            if p.type == SECRET:
                secret_slots.add(p.name)
                add(p.default)
                if p.default is None: out.add(p.name)
        if s.endpoint or s.search:
            out.add(properties.default("auth_token").format(role=s.name)[1:])
    secret_props = properties.secrets() | secret_slots | out
    for item in skillset.listing():
        if item["builtin"] or item["error"]:
            continue
        try: sk = skillset.get(item["name"])
        except (LookupError, ValueError, OSError): continue
        for key, value in sk.values.items():
            if key in secret_props: add(value)
        for d in sk.embedded:
            for key in properties.secrets():
                add(d.get(key))
            for key, value in d.get("params", {}).items():
                if key in secret_slots: add(value)
            if d.get("endpoint"):
                out.add(properties.default("auth_token").format(role=d["name"])[1:])
    return frozenset(out)


# ---------------------------------------------------------------- the values of the running task

def use(values: dict) -> contextvars.Token:
    """From here on, in this context, these are the task's parameters. Undo with reset(token), in the same context."""
    return _task.set(dict(values))


def reset(token: contextvars.Token) -> None:
    _task.reset(token)


def current() -> dict:
    return dict(_task.get())


def get(name: str, default=None):
    """The value of a parameter in the running task (a handler or tool calls this). Only what the role declares is there."""
    return _task.get().get(name, default)


def prompt_block() -> str:
    """The task's parameters as text for a model's system prompt ("" if there are none)."""
    values = _task.get()
    if not values:
        return ""
    def show(v): return ", ".join(v) if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else str(v)
    return ("Parameters for this task, configured by the human. Follow them and do not ask about them:\n"
            + "\n".join(f"- {n}: {show(v)}" for n, v in values.items()))


# ---------------------------------------------------------------- what may be in a skillset's values

def catalog(extra_defs=None) -> list:
    """[(where, skill)]: every role of the catalog and the roles the saved skillsets define (`extra_defs`: only these embedded
    definitions instead of every skillset's)."""
    import skills
    from functions import skillset
    roles = [(s.name, s) for s in skills.load().values()]
    sources = []
    if extra_defs is not None:
        sources.append(("", extra_defs))
    else:
        for item in skillset.listing():
            if item["builtin"] or item["error"]:
                continue
            try: sources.append((item["name"], skillset.get(item["name"]).embedded))
            except (LookupError, ValueError, OSError): pass
    for name, defs in sources:
        try: own = skills.embedded_skills(defs)
        except ValueError: continue
        roles += [(f"{n} (skillset {name})" if name else n, s) for n, s in own.items()]
    return roles


def declarations(roles) -> tuple[dict, dict]:
    """(plain, slots) of these (where, skill) pairs: {name: [(where, skill, Param)]} and {slot: [(where, skill, Param or None)]}."""
    import skills
    plain, slots = {}, {}
    for where, s in roles:
        declared = {p.name: p for p in s.params}
        for name in skills.own_credentials(s):
            slots.setdefault(name, []).append((where, s, declared.get(name)))
        for p in s.params:
            if p.type != SECRET:
                plain.setdefault(p.name, []).append((where, s, p))
    return plain, slots


def check_entry(key: str, value, plain: dict, slots: dict):
    """One entry of a skillset's values that is a role parameter or a credential slot, checked: the name must be declared by some
    role, a slot takes only @name, and a plain value must fit every declaration. ValueError says why not (never quoting what
    was typed for a slot)."""
    if not isinstance(key, str) or not NAME.match(key):
        raise ValueError(f"{str(key)[:60]!r} is not a property name (a value of the skillset is for every role: no role.name)")
    if key in PER_ROLE:
        raise ValueError(f"{key} is each role's own: set it on a role of the skillset")
    decls = [(w, p) for w, _, p in plain.get(key, [])]
    slot = [w for w, _, _ in slots.get(key, [])]
    if slot and decls:
        raise ValueError(f"{key} is a credential for {', '.join(slot)} and a value for {', '.join(w for w, _ in decls)}: rename one")
    if slot:
        return "@" + refs.secret_ref(key, value)
    if not decls:
        raise ValueError(f"no role has a property called {key}")
    if len({p.type for _, p in decls}) > 1:
        raise ValueError(f"{key} is declared with different types ({', '.join(f'{w}: {p.type}' for w, p in decls)}): rename one of them")
    checked = [check_entry_value(p, value) for _, p in decls]
    return checked[0]
