"""LLM helpers. Uses Claude when ANTHROPIC_API_KEY is set; otherwise a clearly-labelled offline stand-in
so the multi-process flow still runs end to end.

Offline stand-in rules: the lead splits its request on 'and' / commas / ';'; any other agent that is allowed to spawn
does so when its task contains a marker like  [delegate: first part | second part]  (one generalist per part);
a task that asks to pick/choose/suggest makes the agent ask the user once."""
import os, re, random, asyncio
import skills
from functions.task import MAX_CHILDREN

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
LIVE = bool(os.environ.get("ANTHROPIC_API_KEY"))
MAX_SUBAGENTS = MAX_CHILDREN
LEAD = "lead"

def spawn_tool() -> dict:
    """The tool an agent uses to delegate. Roles are limited to the spawnable skills (see the skills package)."""
    return {
        "name": "spawn_subagents",
        "description": "Decide which independent sub-agents to start for this task. Each runs in its own process "
                       "and works in parallel. Use 1-4. Only split when the parts are genuinely independent.",
        "input_schema": {"type": "object", "properties": {"subagents": {"type": "array", "minItems": 1, "maxItems": MAX_SUBAGENTS,
            "items": {"type": "object", "properties": {
                "role": {"type": "string", "enum": skills.spawnable_names(), "description": "which catalog role runs this part"},
                "task": {"type": "string", "description": "self-contained instruction for that sub-agent"}},
                "required": ["role", "task"]}}}, "required": ["subagents"]},
    }

ASK_TOOL = {"name": "ask_user", "description": "Ask the human ONE short clarifying question when you truly cannot proceed "
            "without it. Do not ask if a reasonable assumption would do.",
            "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}}

def system_prompt(role: str, can_spawn: bool) -> str:
    """The role's skill instructions, plus the catalog and delegation rules when the agent may start sub-agents."""
    s = skills.get(role).instructions
    if can_spawn:
        s += ("\n\nYou may delegate by calling spawn_subagents: pick each sub-agent's role from this catalog, use a role "
              "at most once, and write a self-contained task for it. Delegate only when the parts are genuinely "
              "independent.\n\nRoles:\n" + skills.catalog_text())
    return s + "\n\nWhen you answer directly, be concise (under 120 words). If essential information is missing, call ask_user."

def unique_roles(subtasks: list[dict]) -> list[dict]:
    """Roles key an agent's bookkeeping, so a repeated role becomes role_2, role_3 (still resolves to its skill)."""
    seen, out = {}, []
    for s in subtasks:
        n = seen[s["role"]] = seen.get(s["role"], 0) + 1
        out.append({**s, "role": s["role"] if n == 1 else f"{s['role']}_{n}"})
    return out

def _client():
    from anthropic import AsyncAnthropic
    return AsyncAnthropic()

def _offline_plan(request: str) -> list[dict]:
    parts = [p.strip(" .") for p in re.split(r",|\band\b|\d\)|;", request) if len(p.strip()) > 6]
    if len(parts) >= 2:
        return [{"role": f"worker{i+1}", "task": p} for i, p in enumerate(parts[:MAX_SUBAGENTS])]
    return [{"role": r, "task": f"As the {r}: {request}"} for r in ("researcher", "analyst", "critic")]

async def step(role: str, task: str, qa: list[tuple[str, str]], can_spawn: bool) -> tuple[str, object]:
    """One thinking step of an agent. Returns ("answer", text), ("ask", question) when it needs the human, or
    ("spawn", [{"role", "task"}, ...]) when it delegates (only offered when can_spawn)."""
    if LIVE:
        convo = task + "".join(f"\n\nYou asked: {q}\nUser answered: {a}" for q, a in qa)
        tools = ([ASK_TOOL] if len(qa) < 2 else []) + ([spawn_tool()] if can_spawn else [])
        kw = dict(model=MODEL, max_tokens=1024, system=system_prompt(role, can_spawn),
                  messages=[{"role": "user", "content": convo}])
        if tools: kw["tools"] = tools
        r = await _client().messages.create(**kw)
        for b in r.content:
            if b.type == "tool_use":
                if b.name == "ask_user": return "ask", b.input["question"]
                if b.name == "spawn_subagents": return "spawn", unique_roles(b.input["subagents"][:MAX_SUBAGENTS])
        return "answer", "".join(b.text for b in r.content if b.type == "text")
    # --- offline stand-in
    if role == LEAD and can_spawn:
        return "spawn", _offline_plan(task)
    m = re.search(r"\[delegate:([^\]]+)\]", task)
    if can_spawn and m:
        parts = [p.strip() for p in m.group(1).split("|") if p.strip()]
        if parts: return "spawn", unique_roles([{"role": "generalist", "task": p} for p in parts[:MAX_SUBAGENTS]])
    await asyncio.sleep(random.uniform(1, 3))
    if not qa and re.search(r"\b(pick|choose|suggest|recommend|which)\b", task, re.I):
        return "ask", f"Any constraints or preferences for: '{task[:60]}'?"
    extra = f" (user said: {qa[-1][1]!r})" if qa else ""
    return "answer", f"(offline stand-in) {role} finished: {task[:70]}{extra}"

async def synthesize(request: str, results: dict[str, str], role: str = LEAD) -> str:
    """Merge the sub-agents' reports into this agent's own result."""
    joined = "\n\n".join(f"## {k}\n{v}" for k, v in results.items())
    if LIVE:
        r = await _client().messages.create(model=MODEL, max_tokens=900,
            system=f"You are the {role} agent. Merge your sub-agents' reports into one coherent answer to your task.",
            messages=[{"role": "user", "content": f"Task: {request}\n\nSub-agent reports:\n{joined}"}])
        return "".join(b.text for b in r.content if b.type == "text")
    return f"Combined {len(results)} sub-agent reports for: {request}\n\n{joined}"
