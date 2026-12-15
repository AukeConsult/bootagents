"""LLM helpers. Uses Claude when ANTHROPIC_API_KEY is set; otherwise a clearly-labelled offline stand-in
so the multi-process flow still runs end to end."""
import os, re, random, asyncio
import skills

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
LIVE = bool(os.environ.get("ANTHROPIC_API_KEY"))
MAX_SUBAGENTS = 4

def spawn_tool() -> dict:
    """The planner's tool. Roles are limited to the skill catalog (see the skills package)."""
    return {
        "name": "spawn_subagents",
        "description": "Decide which independent sub-agents to start for this request. Each runs in its own process "
                       "and works in parallel. Use 1-4. Only split when the parts are genuinely independent.",
        "input_schema": {"type": "object", "properties": {"subagents": {"type": "array", "minItems": 1, "maxItems": MAX_SUBAGENTS,
            "items": {"type": "object", "properties": {
                "role": {"type": "string", "enum": skills.names(), "description": "which catalog role runs this part"},
                "task": {"type": "string", "description": "self-contained instruction for that sub-agent"}},
                "required": ["role", "task"]}}}, "required": ["subagents"]},
    }

def plan_system() -> str:
    return ("You are a lead agent. Break the request into independent parallel subtasks, each run by a sub-agent. "
            "Pick each sub-agent's role from this catalog, use a role at most once, and write a self-contained task "
            "for it. Use as few sub-agents as the request needs.\n\nRoles:\n" + skills.catalog_text() +
            "\n\nAlways respond by calling the spawn_subagents tool.")

def unique_roles(subtasks: list[dict]) -> list[dict]:
    """Roles key the lead's bookkeeping, so a repeated role becomes role_2, role_3 (still resolves to its skill)."""
    seen, out = {}, []
    for s in subtasks:
        n = seen[s["role"]] = seen.get(s["role"], 0) + 1
        out.append({**s, "role": s["role"] if n == 1 else f"{s['role']}_{n}"})
    return out

def _client():
    from anthropic import AsyncAnthropic
    return AsyncAnthropic()

async def plan(request: str) -> list[dict]:
    """The AI decides how many sub-agents to spin up, with what roles and tasks."""
    if LIVE:
        r = await _client().messages.create(model=MODEL, max_tokens=1024, tools=[spawn_tool()],
            tool_choice={"type": "auto"},                # forced tool_choice is rejected by newer models
            system=plan_system(),
            messages=[{"role": "user", "content": request}])
        for b in r.content:
            if b.type == "tool_use":
                return unique_roles(b.input["subagents"][:MAX_SUBAGENTS])
    # offline stand-in: split on 'and' / commas / numbered items, else fan out three roles
    parts = [p.strip(" .") for p in re.split(r",|\band\b|\d\)|;", request) if len(p.strip()) > 6]
    if len(parts) >= 2:
        return [{"role": f"worker{i+1}", "task": p} for i, p in enumerate(parts[:MAX_SUBAGENTS])]
    return [{"role": r, "task": f"As the {r}: {request}"} for r in ("researcher", "analyst", "critic")]

ASK_TOOL = {"name": "ask_user", "description": "Ask the human ONE short clarifying question when you truly cannot proceed "
            "without it. Do not ask if a reasonable assumption would do.",
            "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}}

async def work(role: str, task: str, qa: list[tuple[str, str]]) -> tuple[str, str]:
    """Returns ("ask", question) when the sub-agent needs the human, else ("answer", text)."""
    if LIVE:
        convo = task + "".join(f"\n\nYou asked: {q}\nUser answered: {a}" for q, a in qa)
        r = await _client().messages.create(model=MODEL, max_tokens=600,
            system=f"{skills.get(role).instructions}\n\nAnswer concisely (under 120 words). "
                   "If essential information is missing, call ask_user.",
            tools=[ASK_TOOL] if len(qa) < 2 else [], messages=[{"role": "user", "content": convo}])
        for b in r.content:
            if b.type == "tool_use": return "ask", b.input["question"]
        return "answer", "".join(b.text for b in r.content if b.type == "text")
    await asyncio.sleep(random.uniform(1, 3))                      # offline stand-in
    if not qa and re.search(r"\b(pick|choose|suggest|recommend|which)\b", task, re.I):
        return "ask", f"Any constraints or preferences for: '{task[:60]}'?"
    extra = f" (user said: {qa[-1][1]!r})" if qa else ""
    return "answer", f"(offline stand-in) {role} finished: {task[:70]}{extra}"

async def synthesize(request: str, results: dict[str, str]) -> str:
    joined = "\n\n".join(f"## {k}\n{v}" for k, v in results.items())
    if LIVE:
        r = await _client().messages.create(model=MODEL, max_tokens=900,
            system="You are the lead agent. Merge the sub-agent reports into one coherent answer.",
            messages=[{"role": "user", "content": f"Request: {request}\n\nSub-agent reports:\n{joined}"}])
        return "".join(b.text for b in r.content if b.type == "text")
    return f"Combined {len(results)} sub-agent reports for: {request}\n\n{joined}"
