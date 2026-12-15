"""Catalog of agent skills: one markdown file per agent role, next to this module.

Each file starts with a small frontmatter block that tells the planning model when to pick the role, followed by the
instructions the agent itself runs under. Required: name, description, use_when, avoid_when, asks_user, runnable.
Optional:

  runnable  module.path:Class  the runnable (code) started for this role, e.g. bootagents.worker:Worker; a loop agent
            that picks the role starts exactly this, as `python -m module.path role port ...` (required, so the
            planner always knows what code a role runs; see functions.core.runnable.resolve_runnable)
  kind      plain | llm | loop   (default llm)
              plain: runs a Python function, no LLM (needs `handler`)
              llm:   one LLM conversation, optionally with tools (`tools`)
              loop:  an LLM loop that can also start sub-agents
  handler   module.path:function  the function a plain agent runs (must be registered with functions.tools.tool)
  tools     comma-separated tool names an llm/loop agent may call
  spawnable no  to keep a role out of the planner's choices (root-only roles such as lead)

To add a role, drop a new `<name>.md` file here; nothing else needs to change. `python -m skills` prints the catalog."""
import functools, re
from dataclasses import dataclass
from importlib import resources

FALLBACK = "generalist"
FIELDS = ("name", "description", "use_when", "avoid_when", "asks_user", "runnable")
PATH = r"[\w.]+:\w+"                # module.path:Name, for runnable and handler
KINDS = ("plain", "llm", "loop")
KIND_LABEL = {"plain": "plain: Python function, no LLM", "llm": "llm", "loop": "llm loop: can start sub-agents"}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    use_when: str
    avoid_when: str
    asks_user: str
    runnable: str                   # "module.path:Class": the runnable started for this role
    instructions: str
    spawnable: bool = True          # False for roles that only run as a root agent (the planner never picks them)
    kind: str = "llm"
    handler: str = ""               # plain agents: "module.path:function"
    tools: tuple[str, ...] = ()     # llm/loop agents: tool names from functions.tools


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
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, not {kind!r}")
    if not re.fullmatch(PATH, meta["runnable"]):
        raise ValueError("runnable must look like module.path:Class")
    if kind == "plain":
        if not re.fullmatch(PATH, handler):
            raise ValueError("a plain skill needs handler: module.path:function")
        if tools:
            raise ValueError("a plain skill runs one handler and takes no tools")
    elif handler:
        raise ValueError("only a plain skill has a handler")
    return Skill(**{f: meta[f] for f in FIELDS}, instructions=m.group(2).strip(),
                 spawnable=meta.get("spawnable", "yes").lower() != "no", kind=kind, handler=handler, tools=tools)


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


def catalog_text() -> str:
    """Compact catalog of the spawnable roles, for the prompt of an agent that may start sub-agents."""
    return "\n".join(f"- {s.name} [{KIND_LABEL[s.kind]}; starts {s.runnable}]: {s.description} "
                     f"Use when: {s.use_when} Avoid when: {s.avoid_when}"
                     for s in load().values() if s.spawnable)


def catalog_markdown() -> str:
    """The overall catalog as one readable document."""
    out = ["# Agent skill catalog", "",
           "Agent roles the lead can start. The planning model picks from these; each agent runs under the "
           "instructions shown (a plain agent runs its handler instead).", ""]
    for s in load().values():
        out += [f"## {s.name}", "", s.description, "",
                f"- **Kind:** {KIND_LABEL[s.kind]}", f"- **Runnable:** `{s.runnable}`"]
        if s.handler: out.append(f"- **Handler:** `{s.handler}`")
        if s.tools: out.append(f"- **Tools:** {', '.join(s.tools)}")
        out += [f"- **Use when:** {s.use_when}", f"- **Avoid when:** {s.avoid_when}",
                f"- **Asks the user:** {s.asks_user}"]
        if not s.spawnable:
            out.append("- **Spawnable:** no (root agent only)")
        out += ["", "Instructions:", "", f"> {s.instructions}", ""]
    return "\n".join(out)
