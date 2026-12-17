"""The generated pages of the site: one for each agent type and one for each built-in agent role, written from the code the
agents run (functions.agents, functions.properties) and from the skill files. Only built-in roles: the site is public, and a
user's own roles in works/skills must never get onto it.

Each page is (name, group, Markdown). A link to a document of the repository is written from the project root
("README.md#tokens"), a link to another generated page as "<name>.md"; build.py resolves both.
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
os.environ["BOOTAGENTS_NO_ENV_FILE"] = "1"          # nothing of a local .env can reach a page

import skills  # noqa: E402
from functions import agents, properties  # noqa: E402

TYPES, ROLES = "Agent types", "Agent roles"

# the part of README.md that tells more about a type
MANUAL = {"plain": "writing-a-plain-agent-or-a-tool", "llm": "the-agent-lifecycle", "loop": "one-lead-keeps-the-sub-agent-processes",
          "repeat": "repeating-a-task-until-a-condition-is-met", "sql": "a-general-sql-interface-the-sql-role",
          "web": "reading-web-pages-and-searching-the-web", "api": "connectors-an-api-or-a-folder-the-api_reader-and-file_reader-roles",
          "files": "connectors-an-api-or-a-folder-the-api_reader-and-file_reader-roles"}

SKILLSET = {"describe": "may reword it", "narrow": "may only narrow it", "point": "may point it elsewhere", "fixed": "no"}
CODE_SPAN = re.compile(r"(`+[^`]*`+)")


def text(value) -> str:
    """A value of a role or a property as Markdown that shows exactly what was written."""
    parts = CODE_SPAN.split(" ".join(str(value).split()))
    parts[::2] = [re.sub(r"([\\*<\[\]|])", r"\\\1", part) for part in parts[::2]]
    return "".join(parts)


def table(head, rows) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(r) + " |" for r in rows)]


def type_link(kind) -> str:
    return f"[`{kind}`](type-{kind}.md)"


def role_link(name) -> str:
    return f"[`{name}`](role-{name}.md)"


def type_page(kind, roles) -> str:
    info = agents.IMPLEMENTATIONS[kind]
    base = next((k for k, i in agents.IMPLEMENTATIONS.items() if i["cls"].endswith(":" + info["base"])), None)
    out = [f"# The {kind} agent", "", text(info["about"]), "",
           f"- **Class:** `{info['cls']}`",
           f"- **Extends:** {f'`{info['base']}` (the {type_link(base)} agent)' if base else f'`{info['base']}`'}",
           f"- **Runnable:** `{skills.KIND_RUNNABLE.get(kind, 'bootagents.worker:Worker')}`",
           f"- **Build:** `{info['build']}`",
           f"- **More in the manual:** [README](README.md#{MANUAL[kind]})",
           "", "## Roles of this type", ""]
    mine = [s for s in roles.values() if s.kind == kind]
    out += [f"- {role_link(s.name)}: {text(s.description)}" for s in mine] or ["No built-in role."]
    rows = []
    for p in properties.table(kind):
        need = "yes" if p["needed"] else "one of" if p["one_of"] else ""
        rows.append([f"`{p['name']}`", text(p["text"]), need, text(p["default"]), SKILLSET[p["skillset"]]])
    out += ["", "## Properties", "",
            "What a role of this type can set in its skill file (all of them: [PROPERTIES.md](PROPERTIES.md)).", "",
            *table(("Property", "What it is", "Needed", "Default", "A skillset role"), rows)]
    return "\n".join(out) + "\n"


def role_page(s) -> str:
    d = skills.describe(s)
    facts = [f"- **Type:** {type_link(s.kind)}", f"- **Runnable:** `{s.runnable}`",
             f"- **Picked by a planner:** {'yes' if s.spawnable else 'no, it only runs as a root agent'}",
             f"- **Asks the user:** {text(s.asks_user)}"]
    if s.returns == "json":
        facts.append("- **Returns:** JSON, checked before it is sent")
    if s.max_result_tokens:
        facts.append(f"- **Result size:** at most about {s.max_result_tokens} tokens")
    if s.handler:
        facts.append(f"- **Handler:** `{s.handler}`")
    if s.kind == "repeat":
        facts.append(f"- **Rounds:** {role_link(s.worker)}, then {role_link(s.check)} to check, at most {s.max_rounds} times")
    if s.kind == "web":
        facts.append("- **May read:** " + ("any public site" if "*" in s.sites else ", ".join(f"`{x}`" for x in s.sites))
                     + (f"; search: `{s.search}`" if s.search else "; no search") + f"; at most {s.max_requests} requests per task")
    if s.kind == "sql":
        facts.append(f"- **Database:** `{'@' + s.connection if s.connection else s.database}` (SQLite)"
                     + (f", only the table(s) {', '.join(f'`{t}`' for t in s.table)}" if s.table else ""))
    if d.get("operations"):
        facts.append("- **Operations:** " + text("; ".join(d["operations"])))
    if d["credentials"]:
        facts.append("- **Credentials (names only):** " + ", ".join(f"`{c}`" for c in d["credentials"]))
    facts += [f"- **{g.replace('_', ' ').capitalize()}:** {text(v)}" for g in properties.ROLE_GUARDS
              if (v := getattr(s, g, None)) not in (None, False, ())]

    out = [f"# The {s.name} role", "", text(s.description), "", *facts,
           "", "## When to use it", "", f"**Use when:** {text(s.use_when)}", "", f"**Avoid when:** {text(s.avoid_when)}",
           "", "## Input and output", "", f"**Input:** {text(d['input'])}", "", f"**Output:** {text(s.output)}"]
    tools = [f"- `{t['name']}`: {text(t['description'])}" for t in d["tools"]]
    tools += [f"- MCP server `{m['server']}`: {', '.join(f'`{t}`' for t in m['tools'])}" for m in d.get("mcp", [])]
    if tools:
        out += ["", "## Tools", "", *tools]
    if d["params"]:
        rows = [[f"`{p['name']}`", p["type"], "yes" if p["required"] else "",
                 "" if p["default"] is None else text(p["default"]), text(p["description"])] for p in d["params"]]
        out += ["", "## Parameters", "", *table(("Parameter", "Type", "Required", "Default", "What it is"), rows)]
    body = s.instructions.strip()
    fence = "`" * max([3, *(len(m) + 1 for m in re.findall(r"`{3,}", body))])
    out += ["", "## Instructions", "", f"What the agent is told to do (`src/skills/{s.name}.md`):", "",
            f"{fence}{{code-block}} text", ":class: wrap", "", body, fence]
    return "\n".join(out) + "\n"


def pages() -> list[tuple[str, str, str]]:
    """An overview and then the pages, for the types and for the roles."""
    roles = skills.builtin()
    kinds = list(agents.IMPLEMENTATIONS)
    types = ["# Agent types", "",
             "The type (`kind:` in a role's skill file) decides which class runs the role, how it works and what it costs.", "",
             *table(("Type", "Uses a model", "Built-in roles"),
                    [[type_link(k), "no" if k in ("plain", "repeat", "api", "files") else "yes",
                      ", ".join(role_link(s.name) for s in roles.values() if s.kind == k)] for k in kinds])]
    listing = ["# Agent roles", "", "Every built-in role. A role is one file in `src/skills/`; you can also add your own.", "",
               *table(("Role", "Type", "What it is for"),
                      [[role_link(s.name), type_link(s.kind), text(s.description)] for s in roles.values()])]
    return [("agent-types", TYPES, "\n".join(types) + "\n"),
            *((f"type-{k}", TYPES, type_page(k, roles)) for k in kinds),
            ("agent-roles", ROLES, "\n".join(listing) + "\n"),
            *((f"role-{s.name}", ROLES, role_page(s)) for s in roles.values())]
