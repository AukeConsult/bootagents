"""Tiny helper: host an AgentExecutor as an A2A server (JSON-RPC over HTTP)."""
import os, time, json, atexit, contextlib, collections
import uvicorn
from functions.registry import REG
from functions.task import with_brief
from starlette.responses import JSONResponse, HTMLResponse
from starlette.routing import Route
from a2a.server.agent_execution import AgentExecutor
from starlette.applications import Starlette
from a2a.server.request_handlers import DefaultRequestHandlerV2
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
import httpx
from a2a.server.tasks import InMemoryTaskStore, InMemoryPushNotificationConfigStore, BasePushNotificationSender
from a2a.types import AgentCard, AgentInterface, AgentCapabilities, AgentSkill

PAGE = """<!doctype html><meta charset=utf-8><title>agent status</title>
<style>body{font:15px system-ui;margin:2rem;max-width:760px}td,th{padding:4px 10px;text-align:left}
.ok{color:#0a7}.busy{color:#d80}.err{color:#c33}</style>
<h2 id=h></h2><div id=m></div><table id=t></table>
<script>async function p(){const s=await (await fetch('status')).json();
h.textContent=s.name+' (pid '+s.pid+', port '+s.port+')';
m.innerHTML='uptime '+s.uptime_s+'s | active <b class="'+(s.active?'busy':'ok')+'">'+s.active+'</b> | done '+s.completed+' | errors '+s.errors;
t.innerHTML='<tr><th>task<th>input<th>state<th>secs</tr>'+s.recent.map(r=>`<tr><td>${r.id.slice(0,8)}<td>${r.input}<td class="${r.state=='error'?'err':r.state=='ok'?'ok':r.state=='done'?'ok':'busy'}">${r.state}<td>${r.secs}</tr>`).join('')}
p();setInterval(p,1000)</script>"""

class _Q:
    """Event-queue proxy: remembers the last task state the executor published."""
    def __init__(self, q): self.q, self.state = q, None
    async def enqueue_event(self, e):
        if e.__class__.__name__ == "TaskStatusUpdateEvent": self.state = e.status.state
        await self.q.enqueue_event(e)
    def __getattr__(self, n): return getattr(self.q, n)

class Tracked(AgentExecutor):
    """Wraps an executor and records what it is doing, for /status."""
    def __init__(self, inner, name, port):
        self.inner, self.name, self.port = inner, name, port
        self.t0, self.active, self.completed, self.errors = time.time(), 0, 0, 0
        self.log = collections.deque(maxlen=20)
    async def execute(self, context, event_queue):
        rec = dict(id=context.task_id or context.message.message_id,
                   input=(context.get_user_input() or "")[:60], state="running", t=time.time(), secs=0)
        self.log.appendleft(rec); self.active += 1
        try:
            q = _Q(event_queue)
            await self.inner.execute(context, q)
            from a2a.types import TaskState
            waiting = q.state == TaskState.TASK_STATE_INPUT_REQUIRED
            rec["state"] = "input-required" if waiting else "done"; self.completed += 0 if waiting else 1
        except BaseException:
            rec["state"] = "error"; self.errors += 1; raise
        finally:
            self.active -= 1; rec["end"] = time.time()
    async def cancel(self, context, event_queue):
        await self.inner.cancel(context, event_queue)
    def status(self):
        now = time.time()
        for r in self.log:
            r["secs"] = round(r.get("end", now) - r["t"], 1)
        return dict(name=self.name, pid=os.getpid(), port=self.port, uptime_s=int(now - self.t0),
                    active=self.active, completed=self.completed, errors=self.errors, recent=list(self.log),
                    logs=list(getattr(self.inner, "logs", []))[-8:])      # the executor's own log lines, if it keeps any

def serve(name, desc, port, executor, skill_id, skill_desc, push=False, meta=None):
    """meta: extra fields written to this agent's registry entry (role, depth, parent_port, ...) for the monitor."""
    url = f"http://127.0.0.1:{port}/"
    card = AgentCard(
        name=name, description=desc, version="0.1",
        supported_interfaces=[AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=True, push_notifications=push),
        default_input_modes=["text/plain"], default_output_modes=["text/plain"],
        skills=[AgentSkill(id=skill_id, name=skill_id, description=skill_desc, tags=[skill_id])],
    )
    extra = {}
    if push:
        store = InMemoryPushNotificationConfigStore()
        extra = dict(push_config_store=store,
                     push_sender=BasePushNotificationSender(httpx.AsyncClient(), store))
    executor = Tracked(executor, name, port)
    handler = DefaultRequestHandlerV2(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card, **extra)
    routes = create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url="/") + [
        Route("/status", lambda r: JSONResponse(executor.status()), methods=["GET"]),
        Route("/dashboard", lambda r: HTMLResponse(PAGE), methods=["GET"])]
    @contextlib.asynccontextmanager
    async def lifespan(app):                      # advertise this agent so the monitor can find it
        REG.mkdir(parents=True, exist_ok=True)
        f = REG / f"{port}.json"
        f.write_text(json.dumps(dict(name=name, port=port, pid=os.getpid(), **(meta or {}))))
        atexit.register(lambda: f.unlink(missing_ok=True))
        try: yield
        finally: f.unlink(missing_ok=True)

    uvicorn.run(Starlette(routes=routes, lifespan=lifespan), host="127.0.0.1", port=port, log_level="warning")


async def connect(url):
    """A2A client with no read timeout, so long-running agents can be awaited."""
    from a2a.client import create_client, ClientConfig
    return await create_client(url, ClientConfig(httpx_client=httpx.AsyncClient(timeout=httpx.Timeout(None))))


async def send_task(url, text, on_status=None, ask=None, brief=""):
    """Hand one task to the agent at `url` and see it through: log lines go to on_status(state, text), and whenever the
    agent needs the human (INPUT_REQUIRED) the question goes to the async function `ask` and its answer is sent back.
    `brief` is what came before the task (see functions.context.brief); it rides along in the message metadata.
    Returns the final summary from consume(); without `ask`, a question ends the call with its state INPUT_REQUIRED."""
    from a2a.helpers import new_text_message
    from a2a.types import SendMessageRequest, TaskState
    client = await connect(url)
    try:
        msg = with_brief(new_text_message(text, role=1), brief)
        while True:
            r = await consume(client.send_message(SendMessageRequest(message=msg)), on_status=on_status)
            if r["state"] != TaskState.TASK_STATE_INPUT_REQUIRED or ask is None:
                return r
            msg = new_text_message(await ask(r["text"]), role=1, task_id=r["task_id"], context_id=r["context_id"])
    finally:
        await client.close()


async def consume(stream, on_status=None):
    """Drain an A2A response stream into one summary: final state, ids, status text, artifact text."""
    from a2a.types import TaskState
    from a2a.helpers import get_stream_response_text, get_artifact_text
    out = dict(state=None, task_id=None, context_id=None, text="", artifacts=[])
    async for r in stream:
        k = r.WhichOneof("payload")
        if k == "task":
            t = r.task; out.update(task_id=t.id, context_id=t.context_id, state=t.status.state)
            out["artifacts"] += [get_artifact_text(a) for a in t.artifacts]
        elif k == "status_update":
            u = r.status_update
            out.update(task_id=u.task_id, context_id=u.context_id, state=u.status.state,
                       text=get_stream_response_text(r))
            if on_status: on_status(out["state"], out["text"])
        elif k == "artifact_update":
            out["artifacts"].append(get_stream_response_text(r))
        elif k == "message":
            out["text"] = get_stream_response_text(r); out["state"] = TaskState.TASK_STATE_COMPLETED
    return out
