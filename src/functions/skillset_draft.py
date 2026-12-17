"""Drafting a skillset from a description: the human says what a session is for, and a model proposes the skillset (which roles,
tools and credentials its agents may use, the limits, the rules for the planner), choosing from everything the catalog has.

The model never writes a file and never decides alone:
  - it only gets the catalog as text (each role with its kind, what it is for, what it can change, which tools and credentials it
    uses, which sites it may read) and answers by calling one tool, `propose_skillset`, whose schema lists the names that exist;
  - whatever it answers is cleaned: names that do not exist are dropped (and said so), numbers are clamped to the limits, the name
    is made a free file name, and the result must pass `skillset.validate` like a file made by hand, else the problems are returned
    with the draft;
  - the draft is a proposal: the Skillsets page puts it in the form for the human to read, change and save. It has no secrets
    (the model is never asked for, and never given, a value) and the description is the only thing of the user's that is sent.
Without a model (no API key) a rule-based stand-in drafts from the words of the description, so the page and the tests work offline.
Nothing here imports `bootagents`."""
import re

import skills
from functions import llm, params, skillset, sql, task as task_contract, vault

ROLE = llm.DESIGNER                          # the role whose instructions (src/skills/skillset_designer.md) tell the model how to design
TOOL = "propose_skillset"
MAX_DESCRIPTION = 2_000
MAX_TOKENS = 4_000                           # of the answer: a skillset with a dozen roles and its explanation is more than a chat turn
READ_ONLY = re.compile(r"read[- ]?only|only read|never (write|change|modify|delete|update|add)|no writes?|without (writing|changing)", re.I)
WRITES = re.compile(r"(^|_)(add|update|delete|remove|edit|save|write|create|insert|drop|set)(_|$)")
STOP = set("the and for with that this from into only should must will can are use using have has not any all its their them "
           "what when which who how why where over under about than then also such each other more most some never anything "
           "assistant changes looks look things find".split())


# ---------------------------------------------------------------- what the model is told

def can_change(role: dict) -> list[str]:
    """What a role can change, from its description: the tools of a sql role that write, or the tools that write."""
    out = [f"database ({', '.join(sql.WRITE_TOOLS)})"] if role.get("kind") == "sql" else []
    out += [t["name"] for t in role.get("tools", []) if WRITES.search(t["name"])]
    if role.get("handler") and WRITES.search(role["handler"].split(":")[-1]):
        out.append(role["handler"].split(":")[-1])
    return out


def role_line(role: dict) -> str:
    bits = [f"- {role['name']} ({role['kind']}): {role['description']}", f"use when: {role['use_when']}", f"avoid when: {role['avoid_when']}"]
    if role.get("tools"): bits.append("tools: " + ", ".join(t["name"] for t in role["tools"]))
    changes = can_change(role)
    bits.append("can change data: " + ", ".join(changes) if changes else "read only")
    if role["kind"] == "web":
        bits.append(f"reads the web ({'any public site' if '*' in role['sites'] else ', '.join(role['sites'])})"
                    + (f", search: {role['search']}" if role["search"] else ""))
    if role["kind"] == "repeat": bits.append(f"runs {role['worker']} then {role['check']}")
    if role["kind"] == "api": bits.append("reads one configured API, without a model: " + "; ".join(role["operations"]))
    if role["kind"] == "files": bits.append("reads one configured file store, without a model: " + ", ".join(role["files"]))
    if role["credentials"]: bits.append("credentials: " + ", ".join(role["credentials"]))
    return "; ".join(bits)


def catalog() -> dict:
    """Everything a skillset can name: the roles a sub-agent may be (with the facts above), the tools, the credentials, the limits."""
    roles = [skills.describe(s) for s in skills.load().values() if s.spawnable]
    return {"roles": roles, "tools": skillset.known_tools(),
            "credentials": sorted({c for r in roles for c in r["credentials"]}),
            "limits": {"max_depth": task_contract.MAX_DEPTH, "max_agents": task_contract.MAX_AGENTS, "max_children": task_contract.MAX_CHILDREN,
                       "max_tokens": [1000, 10_000_000]}}


def request_text(description: str, cat: dict) -> str:
    lim = cat["limits"]
    return (f"Design a skillset for this purpose:\n\n{description.strip()}\n\n"
            f"ROLES (the only roles you may allow; a role that is not allowed cannot be started):\n" + "\n".join(role_line(r) for r in cat["roles"]) +
            f"\n\nTOOLS you may allow or refuse (a role's own tools only work when they are allowed): {', '.join(cat['tools'])}\n"
            f"CREDENTIALS that may be handed down: {', '.join(cat['credentials']) or 'none'}\n"
            f"LIMITS: max_depth 0..{lim['max_depth']} (levels of sub-agents below the root), max_agents 1..{lim['max_agents']} (for the whole "
            f"request), max_children 1..{lim['max_children']} (per spawn call), max_tokens {lim['max_tokens'][0]}..{lim['max_tokens'][1]} "
            f"(per agent); leave a limit out for the standard one.\n\nCall {TOOL} once.")


def tool_spec(cat: dict) -> dict:
    names = lambda items: {"type": "array", "items": {"type": "string", "enum": list(items)}}
    return {"name": TOOL, "description": "Propose the skillset: the roles, tools and credentials to allow, the limits and the rules for the planner.",
            "input_schema": {"type": "object", "properties": {
                "name": {"type": "string", "description": "a short file name: letters, digits, spaces, . - _"},
                "description": {"type": "string", "description": "one sentence: what sessions under this skillset are for"},
                "roles": {**names(r["name"] for r in cat["roles"]), "description": "the roles to allow (omit for every role: rarely right)"},
                "deny_roles": {**names(r["name"] for r in cat["roles"]), "description": "roles refused even if allowed above"},
                "tools": {**names(cat["tools"]), "description": "tools to allow (omit for every tool of the allowed roles)"},
                "deny_tools": {**names(cat["tools"]), "description": "tools refused even if allowed (for example every tool that writes)"},
                "credentials": {**names(cat["credentials"]), "description": "credentials to hand down; [] for none (omit for every credential)"},
                "max_depth": {"type": "integer"}, "max_agents": {"type": "integer"}, "max_children": {"type": "integer"},
                "max_tokens": {"type": "integer"},
                "text": {"type": "string", "description": f"rules for the planner, added to its prompt: short and concrete, at most {skillset.MAX_TEXT} characters"},
                "explanation": {"type": "string", "description": "for the human: why these roles, what you left out and why, anything that can change data, "
                                                                  "what to check before using it"}},
                "required": ["name", "description", "roles", "text", "explanation"]}}


# ---------------------------------------------------------------- what comes back

def slug(name: str) -> str:
    return re.sub(r"[^\w.\- ]+", "", str(name or "")).strip(" .-_")[:60] or "new skillset"


def free_name(name: str) -> str:
    """A name no skillset uses yet (and not `default`): `name`, else `name-2`, `name-3`..."""
    taken = {s["name"] for s in skillset.listing()}
    base, n, name = slug(name), 1, slug(name)
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return name


def clean(args: dict, cat: dict) -> tuple[dict, list[str]]:
    """The model's answer as a skillset data form that cannot name what does not exist, and what was changed to get there."""
    notes, known = [], {"roles": {r["name"] for r in cat["roles"]}, "tools": set(cat["tools"]), "credentials": set(cat["credentials"])}
    d = {"name": free_name(args.get("name")), "description": str(args.get("description") or "")[:400], "text": str(args.get("text") or "").strip()[:skillset.MAX_TEXT]}
    for key, universe in (("roles", "roles"), ("deny_roles", "roles"), ("tools", "tools"), ("deny_tools", "tools"), ("credentials", "credentials")):
        value = args.get(key)
        if not isinstance(value, list):
            d[key] = [] if key.startswith("deny_") else None
            continue
        kept = sorted({v for v in value if isinstance(v, str) and v in known[universe]})
        if len(kept) != len(set(map(str, value))):
            notes.append(f"{key}: dropped {', '.join(sorted(set(map(str, value)) - set(kept)))[:120]} (not in the catalog)")
        d[key] = kept
    lim = cat["limits"]
    for key, (low, high) in {"max_depth": (0, lim["max_depth"]), "max_agents": (1, lim["max_agents"]), "max_children": (1, lim["max_children"]),
                             "max_tokens": tuple(lim["max_tokens"])}.items():
        v = args.get(key)
        if isinstance(v, int) and not isinstance(v, bool):
            d[key] = min(max(v, low), high)
            if d[key] != v: notes.append(f"{key}: {v} is outside {low}..{high}, set to {d[key]}")
        else:
            d[key] = None
    return d, notes


def checks(sk: "skillset.Skillset", cat: dict) -> tuple[list[str], list[str]]:
    """(problems, warnings): what stops the draft from being saved as it is, and what it is worth reading before it is."""
    problems = []
    try:
        skillset.validate(sk)
    except ValueError as e:
        problems.append(str(e))
    warn = list(skillset.warnings(sk))
    allowed = [r for r in cat["roles"] if sk.allows_role(r["name"])]
    if not allowed:
        warn.append("no role is allowed, so the planner has nobody to delegate to")
    for r in allowed:
        refused = {t["name"] for t in r.get("tools", []) if not sk.allows_tool(t["name"])}
        changes = [c for c in can_change(r) if c not in refused]
        if changes:
            warn.append(f"{r['name']} can change data: {', '.join(changes)}")
    return problems, list(dict.fromkeys(warn))


# ---------------------------------------------------------------- the stand-in without a model

def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", text.lower()) if w not in STOP}


def first_words(text: str, n: int = 3) -> str:
    """The first few meaningful words of a text, in the order they were written (for a name)."""
    seen = []
    for w in re.findall(r"[a-z][a-z0-9]{3,}", text.lower()):
        if w not in STOP and w not in seen: seen.append(w)
    return "-".join(seen[:n])


def offline_proposal(description: str, cat: dict) -> dict:
    """A draft from the words of the description alone: roles whose name, description and use-when share words with it, the
    fallback role, and, when the description says read only, no role or tool that changes anything."""
    wanted, read_only = words(description), bool(READ_ONLY.search(description))
    scored = []
    for r in cat["roles"]:
        score = len(wanted & words(f"{r['name'].replace('_', ' ')} {r['description']} {r['use_when']}"))
        if score and not (read_only and can_change(r)):
            scored.append((-score, r["name"]))
    roles = sorted({n for _, n in sorted(scored)[:6]} | {skills.FALLBACK})
    deny_tools = sorted(t for t in cat["tools"] if WRITES.search(t)) if read_only else []
    needed = {c for r in cat["roles"] if r["name"] in roles for c in r["credentials"]}
    return {"name": first_words(description) or "new skillset", "description": description.strip().splitlines()[0][:200] if description.strip() else "",
            "roles": roles, "deny_tools": deny_tools, "credentials": sorted(needed), "max_depth": 2, "max_agents": min(8, cat["limits"]["max_agents"]),
            "text": ("Read only: never change data." if read_only else "") or "Use only the allowed roles.",
            "explanation": "Drafted without a model (offline stand-in): roles chosen by the words they share with the description"
                           + ("; the description says read only, so roles and tools that change data were left out" if read_only else "")
                           + ". Set LLM_KEY in .env for a draft that weighs what each role is for."}


# ---------------------------------------------------------------- the entry point

async def draft(description: str) -> dict:
    """{skillset (data form), explanation, notes, problems, warnings, source}. ValueError for a description that is not usable,
    RuntimeError when the model answers without a proposal."""
    if not isinstance(description, str) or not description.strip():
        raise ValueError("describe what the skillset is for")
    description = description.strip()
    if len(description) > MAX_DESCRIPTION:
        raise ValueError(f"the description is at most {MAX_DESCRIPTION} characters")
    cat = catalog()
    spec = tool_spec(cat)
    key = params.target(skills.get(ROLE), "llm_key")                  # this process is no agent: it reads the key itself
    held = vault.use_task_secrets(vault.gather([key]))
    try:
        turn = await llm.chat(ROLE, [{"role": "user", "content": request_text(description, cat)}], [spec], max_tokens=MAX_TOKENS)
        online = llm.live(ROLE)
    finally:
        vault.reset_task_secrets(held)
    if turn.cut:
        raise ValueError("the model's proposal was cut off: try a shorter description")
    call = next((b for b in turn.blocks if b.get("type") == "tool_use" and b.get("name") == TOOL), None)
    if call is not None:
        args, source = dict(call["input"]), "model"
    elif not online:
        args, source = offline_proposal(description, cat), "offline"
    else:
        raise RuntimeError("the model did not propose a skillset: try again, or describe it in other words")
    data, notes = clean(args, cat)
    explanation = str(args.get("explanation") or "").strip()[:2000]
    problems, warnings = [], []
    try:
        sk = skillset.from_dict(data)
        problems, warnings = checks(sk, cat)
    except ValueError as e:
        problems.append(str(e))
    return {"skillset": data, "explanation": explanation, "notes": notes, "problems": problems, "warnings": warnings, "source": source,
            "tokens": turn.usage.total}
