"""The web page: every agent process (up/down, pid, counts, recent tasks and logs) and a form to send a task to a running
top-level agent, with its log lines, questions and result shown as it works. http://127.0.0.1:9000 (if that port is taken
it takes another and says which; `bootagents-server` prints the address)

The page can start agents' work, so everything is local only: the Host header must be this page's own address (blocks DNS
rebinding), a cross-site Origin is refused, and writes must be JSON (a browser cannot send that cross-site without a
CORS preflight, which this server never grants). A task can only be sent to a registered top-level agent.

The page is plain static files (HTML, CSS and ES modules, no build step) in the `webui` package; the JSON API under /api is
all it uses. Routes: /, /agents, /skills and /interfaces (the pages), /static/<file> (their files), /api/agents, /api/skills, /api/workers, /api/interfaces, /api/settings, /api/tasks, /api/tasks/<id>/answer, /api/session(.md|.json),
/api/session/name and /api/session/new."""
import asyncio, httpx, time, uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

import json
from pathlib import Path
from urllib.parse import quote
from a2a.types import TaskState
import inspect
from google.protobuf.json_format import MessageToDict
import skills, webui
from functions import agents as agent_list, context, tools
from functions import task as task_contract, tokens
from functions import ports, registry
from functions.registry import REG
from functions.core.runnable import Runnable, watch_parent
from functions.session import Session, works_dir
from functions.runs import Runs
from functions.serve import build_card, send_task

PORT = ports.preferred("monitor")                 # 9000, or BOOTAGENTS_MONITOR_PORT: the port it prefers; Monitor.run sets HOSTS from the one it really gets
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
MAX_TASK_CHARS = 20_000
CONTEXT_TIMEOUT = 120                             # seconds the context agent may take for one summary

def context_agent():
    """The registry entry of the running top-level context agent, or None."""
    return next((d for d in agents().values() if d.get("role") == context.CONTEXT and not d.get("parent_port")), None)

async def summarize(text):
    """Ask the context agent to write the context of a task (see functions.context). None if it is not running or fails."""
    target = context_agent()
    if target is None:
        return None
    r = await asyncio.wait_for(send_task(f"http://127.0.0.1:{target['port']}", text), CONTEXT_TIMEOUT)
    if r["state"] != TaskState.TASK_STATE_COMPLETED:
        return None
    return ("\n".join(r["artifacts"]) or r["text"]).strip() or None

# The page's session is saved by name in the work area, and gets a context summary after each step of a task.
RUNS = Runs(Session(store=works_dir()), summarizer=summarize)

def agents():                                   # agents register themselves; sub-agents appear and vanish live
    return registry.entries()                   # (entries of processes that no longer exist are dropped as they are read)

GRACE = 30                  # seconds an agent may stay silent before its registry entry is removed as stale
MISSING: dict[int, float] = {}   # port -> when its /status first failed to answer (and has not answered since)

async def one(c, d):
    """An agent's registry entry plus its live status. An agent that does not answer is shown as down, but its entry is
    only removed after GRACE seconds of silence: a busy agent (loading the Claude client, say) answers late, and an agent
    never registers itself again, so removing it on one missed answer would hide a healthy agent for good."""
    port = d["port"]
    try:
        r = await c.get(f"http://127.0.0.1:{port}/status", timeout=1.5)
        MISSING.pop(port, None)
        return {**d, **r.json(), "up": True}
    except Exception:
        if time.time() - MISSING.setdefault(port, time.time()) > GRACE:
            (REG / f"{port}.json").unlink(missing_ok=True)      # stale entry: the process is gone
            MISSING.pop(port, None)
        return {**d, "up": False, "recent": [], "logs": []}

def formats(role):
    """What the page shows beside the form: the input the role takes and the output it returns."""
    try:
        s = skills.get(role)
        return {"input": skills.input_hint(s), "output": s.output}
    except Exception:
        return {}

def tree_order(items):
    """Parents before their children, depth first, so the page can indent sub-agents under the agent that started them."""
    ports = {i["port"] for i in items}
    kids, roots = {}, []
    for i in items:
        p = i.get("parent_port")
        (kids.setdefault(p, []) if p in ports else roots).append(i)
    out = []
    def walk(i):
        out.append(i)
        for k in kids.get(i["port"], []): walk(k)
    for r in roots: walk(r)
    return out

def error(message, status):
    return JSONResponse({"error": message}, status_code=status)

def local_only(handler, write=False):
    """Wrap a route so only this page itself can call it (see the module docstring)."""
    async def guarded(request):
        if request.headers.get("host", "") not in HOSTS:
            return error("unknown host", 403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in {f"http://{h}" for h in HOSTS}:
            return error("cross-site request refused", 403)
        if write and not request.headers.get("content-type", "").startswith("application/json"):
            return error("send JSON", 415)
        return await handler(request)
    return guarded

async def body_of(request):
    try:
        data = await request.json()
        return data if isinstance(data, dict) else None
    except Exception:
        return None

async def api(request):
    async with httpx.AsyncClient() as c:
        items = tree_order(await asyncio.gather(*[one(c, d) for d in agents().values()]))
    return JSONResponse([{**i, **formats(i.get("role") or i.get("name"))} for i in items])

async def list_skills(request):
    """Every role of the skill catalog with its definition (see skills.describe), for the Skills page."""
    return JSONResponse([skills.describe(s) for s in skills.load().values()])

async def list_workers(request):
    """The worker implementations (one per kind of agent), each with the text that explains it and the roles that run as it."""
    return JSONResponse(agent_list.implementations())

async def get_interfaces(request):
    """The numbers and key names the Interfaces page quotes, read from the code that enforces them."""
    wait = inspect.signature(watch_parent).parameters
    example = skills.get("word_counter")                                # an agent card as the code builds it, for a sample port
    return JSONResponse({
        "agent_card": MessageToDict(build_card(example.name, example.description, 51234, "work", example.description)),
        "limits": {"max_depth": task_contract.MAX_DEPTH, "max_children": task_contract.MAX_CHILDREN,
                   "max_agents": task_contract.MAX_AGENTS, "max_rounds": task_contract.MAX_ROUNDS,
                   "default_rounds": task_contract.DEFAULT_ROUNDS},
        "metadata": {"parent_task": "parent_task", "service_id": task_contract.SERVICE_KEY, "brief": "brief", "tokens": tokens.KEY},
        "service_var": task_contract.SERVICE_VAR,
        "parent_check_s": wait["interval"].default, "parent_misses": wait["misses"].default,
        "tool_timeout_s": tools.TIMEOUT})

async def get_settings(request):
    """What the page's session was made under: {"service_id": BOOTAGENTS_SERVICE_ID or None}. The menu shows it on every page."""
    return JSONResponse(RUNS.session.settings)

async def list_tasks(request):
    return JSONResponse(RUNS.list())

async def start_task(request):
    body = await body_of(request)
    try: port, text = int(body["port"]), str(body["text"]).strip()
    except Exception: return error('send {"port": number, "text": string}', 400)
    if not text or len(text) > MAX_TASK_CHARS:
        return error(f"the task must be 1 to {MAX_TASK_CHARS} characters", 400)
    target = agents().get(port)
    if target is None or target.get("parent_port"):
        return error("that is not a running top-level agent", 404)        # no sub-agents, no arbitrary ports
    run = RUNS.start(f"http://127.0.0.1:{port}", target.get("role") or target.get("name", "agent"), text)
    return JSONResponse({"id": run.id}, status_code=201)

async def answer_task(request):
    body = await body_of(request)
    if body is None or not isinstance(body.get("text"), str):
        return error('send {"text": string}', 400)
    try: RUNS.answer(request.path_params["id"], body["text"].strip())
    except LookupError: return error("no such task", 404)
    except ValueError as e: return error(str(e), 409)
    return JSONResponse({"ok": True})

async def get_session(request):
    return JSONResponse(RUNS.session.snapshot())

def attachment(text, media_type, extension):
    filename = quote(f"{RUNS.session.name}.{extension}")        # the name may hold letters outside ASCII
    return PlainTextResponse(text, media_type=f"{media_type}; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

async def download_markdown(request):
    return attachment(RUNS.session.markdown(), "text/markdown", "md")

async def download_json(request):
    return attachment(json.dumps(RUNS.session.to_json(), indent=2, ensure_ascii=False), "application/json", "json")

async def rename_session(request):
    body = await body_of(request)
    if body is None or not isinstance(body.get("name"), str):
        return error('send {"name": string}', 400)
    try: RUNS.session.rename(body["name"])
    except ValueError as e: return error(str(e), 400)
    except FileExistsError: return error("a session with that name already exists", 409)
    except OSError as e: return error(f"could not rename: {e}", 500)
    return JSONResponse({"name": RUNS.session.name})

async def new_session(request):
    """Start an empty session (the saved one stays in the work area); an optional name, else one from the time."""
    body = await body_of(request) or {}
    name = body["name"].strip() if isinstance(body.get("name"), str) else ""
    try: RUNS.session.new(name or None)
    except ValueError as e: return error(str(e), 400)
    except FileExistsError: return error("a session with that name already exists", 409)
    return JSONResponse({"name": RUNS.session.name})

# The page itself is static files in the `webui` package (index.html, style.css, ES modules). Only the names listed here are
# served, never a path taken from the request, so there is nothing to traverse; tests/test_monitor.py checks the list is
# the whole folder. The headers keep the page to its own scripts: nothing inline, so text an agent produces cannot run.
PAGES = {"/": "index.html", "/agents": "agents.html", "/skills": "skills.html", "/interfaces": "interfaces.html"}          # the pages (each has the menu, see webui/menu.js)
STATIC = ("api.js", "agents.js", "app.js", "session.js", "dom.js", "interfaces.js", "menu.js", "skills.js", "style.css")
MEDIA = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
WEBUI = Path(webui.__file__).parent
PAGE_HEADERS = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}

def asset(name):
    media = MEDIA[Path(name).suffix]
    async def serve(request):
        return Response((WEBUI / name).read_bytes(), media_type=media, headers=PAGE_HEADERS)
    return serve

app = Starlette(routes=[
    *[Route(path, local_only(asset(name))) for path, name in PAGES.items()],
    *[Route(f"/static/{name}", local_only(asset(name))) for name in STATIC],
    Route("/api", local_only(api)),                      # the old name of /api/agents
    Route("/api/agents", local_only(api)),
    Route("/api/skills", local_only(list_skills)),
    Route("/api/settings", local_only(get_settings)),
    Route("/api/workers", local_only(list_workers)),
    Route("/api/interfaces", local_only(get_interfaces)),
    Route("/api/tasks", local_only(list_tasks), methods=["GET"]),
    Route("/api/tasks", local_only(start_task, write=True), methods=["POST"]),
    Route("/api/tasks/{id}/answer", local_only(answer_task, write=True), methods=["POST"]),
    Route("/api/session", local_only(get_session)),
    Route("/api/session.md", local_only(download_markdown)),
    Route("/api/session.json", local_only(download_json)),
    Route("/api/session/name", local_only(rename_session, write=True), methods=["POST"]),
    Route("/api/session/new", local_only(new_session, write=True), methods=["POST"]),
])

class Monitor(Runnable):
    port = PORT

    def run(self):
        sock = self.listen()                                          # PORT if it is free, else whatever the OS gives
        HOSTS.clear()
        HOSTS.update({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})   # the Host header must be this page's real address
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])

main = Monitor.main

if __name__ == "__main__":
    main()
