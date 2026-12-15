"""Catalog of worker skills: one markdown file per sub-agent role, next to this module.

Each file starts with a small frontmatter block (name, description, use_when, avoid_when, asks_user) that tells the
planning model when to pick the role, followed by the instructions the worker itself runs under. To add a role, drop
a new `<name>.md` file here; nothing else needs to change. `python -m skills` prints the whole catalog."""
import functools, re
from dataclasses import dataclass
from importlib import resources

FALLBACK = "generalist"
FIELDS = ("name", "description", "use_when", "avoid_when", "asks_user")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    use_when: str
    avoid_when: str
    asks_user: str
    instructions: str
    spawnable: bool = True      # False for roles that only run as a root agent (the planner never picks them)


def parse(text: str) -> Skill:
    """Parse one skill file: '---' frontmatter ('key: value' lines), then the instructions body."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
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
    return Skill(**{f: meta[f] for f in FIELDS}, instructions=m.group(2).strip(),
                 spawnable=meta.get("spawnable", "yes").lower() != "no")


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
    return "\n".join(f"- {s.name}: {s.description} Use when: {s.use_when} Avoid when: {s.avoid_when}"
                     for s in load().values() if s.spawnable)


def catalog_markdown() -> str:
    """The overall catalog as one readable document."""
    out = ["# Worker skill catalog", "",
           "Sub-agent roles the lead can start. The planning model picks from these; each worker runs under the "
           "instructions shown.", ""]
    for s in load().values():
        out += [f"## {s.name}", "", s.description, "",
                f"- **Use when:** {s.use_when}", f"- **Avoid when:** {s.avoid_when}",
                f"- **Asks the user:** {s.asks_user}"]
        if not s.spawnable:
            out.append("- **Spawnable:** no (root agent only)")
        out += ["", "Instructions:", "", f"> {s.instructions}", ""]
    return "\n".join(out)
