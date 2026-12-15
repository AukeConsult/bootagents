"""The web page: every agent process (up/down, pid, counts, recent tasks and logs) and a form to send a task to a running
top-level agent, with its log lines, questions and result shown as it works. http://127.0.0.1:9000

The page can start agents' work, so everything is local only: the Host header must be this page's own address (blocks DNS
rebinding), a cross-site Origin is refused, and writes must be JSON (a browser cannot send that cross-site without a
CORS preflight, which this server never grants). A task can only be sent to a registered top-level agent."""
import asyncio, httpx, uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, HTMLResponse, PlainTextResponse
from starlette.routing import Route

import json
import skills
from functions.registry import REG
from functions.core.runnable import Runnable
from functions.runs import Runs

PORT = 9000
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
MAX_TASK_CHARS = 20_000
RUNS = Runs()

def agents():                                   # agents register themselves; sub-agents appear and vanish live
    out = {}
    for f in sorted(REG.glob("*.json")) if REG.exists() else []:
        try: d = json.loads(f.read_text()); out[d["port"]] = d
        except Exception: pass
    return out

async def one(c, d):
    try:
        r = await c.get(f"http://127.0.0.1:{d['port']}/status", timeout=1.5)
        return {**d, **r.json(), "up": True}
    except Exception:
        (REG / f"{d['port']}.json").unlink(missing_ok=True)   # stale entry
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

async def get_document(request):
    return JSONResponse(RUNS.document.snapshot())

async def download_document(request):
    return PlainTextResponse(RUNS.document.markdown(), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="document.md"'})

async def clear_document(request):
    RUNS.document.clear()
    return JSONResponse({"ok": True})

PAGE = """<!doctype html><meta charset=utf-8><title>Agent monitor</title>
<style>body{font:15px system-ui;margin:2rem;background:#fafafa;color:#222}h1{font-size:20px}
.g{display:flex;flex-direction:column;gap:14px;max-width:820px}pre.l{margin:8px 0 0;font:12px ui-monospace,monospace;color:#555;white-space:pre-wrap}
.c{background:#fff;border:1px solid #ddd;border-radius:10px;padding:14px}
.c h3{margin:0 0 4px;display:flex;align-items:center;gap:8px}.d{width:10px;height:10px;border-radius:50%}
.up{background:#1a9}.busy{background:#e90;animation:p 1s infinite}.down{background:#c33}
@keyframes p{50%{opacity:.3}}small{color:#777}table{width:100%;margin-top:8px;font-size:13px;border-collapse:collapse}
td{padding:2px 4px;border-top:1px solid #eee}.r{color:#e90}.e{color:#c33}
select,textarea,input,button{font:inherit}textarea{width:100%;box-sizing:border-box;margin:8px 0}
button{padding:4px 14px;cursor:pointer}pre.out{background:#f4f4f4;padding:8px;border-radius:6px;white-space:pre-wrap;margin:8px 0 0}
.ask{margin-top:8px;padding:8px;background:#fff7e6;border-radius:6px}.ask input{width:60%}#msg{color:#c33;margin-left:8px}
.din,.dout{border-left:4px solid #48c;padding:4px 12px;margin:10px 0;background:#f4f9ff}.dout{border-color:#1a9;background:#f3fbf8}
.dout.dfail{border-color:#c33;background:#fff5f5}.din pre,.dout pre{margin:4px 0 0;font:13px ui-monospace,monospace;white-space:pre-wrap}
h1 small a,h1 small button{font-size:13px;font-weight:400}details{margin-top:6px}summary{cursor:pointer;color:#777;font-size:13px}
#mode{max-width:820px;box-sizing:border-box;padding:8px 14px;border-radius:8px;margin-bottom:14px}#mode:empty{display:none}
#mode.off{background:#fff3cd;border:1px solid #e6c200;color:#6b5200}#mode.on{background:#e6f6f1;border:1px solid #1a9;color:#0b5a49}</style>
<div id=mode></div>
<h1>Send a task</h1>
<form id=sendform class=c style="max-width:820px;box-sizing:border-box">
<select id=who></select> <small id=hint></small>
<textarea id=txt rows=3 placeholder="What should the agent do?"></textarea>
<button>Send</button><span id=msg></span></form>
<div class=g id=runs style="margin-top:14px"></div>
<h1>Document <small><a href="api/document.md" download="document.md">download .md</a> · <button id=clr>clear</button></small></h1>
<div id=doc class=c style="max-width:820px;box-sizing:border-box"></div>
<h1>Agent processes</h1><div class=g id=g></div>
<script>const e=t=>String(t==null?'':t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const post=(url,body)=>fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
let agents=[],tkey='';
function targets(){const t=agents.filter(s=>s.up&&!s.parent_port),key=t.map(s=>s.port+s.name).join();
if(key!==tkey){tkey=key;const cur=who.value;
who.innerHTML=t.map(s=>`<option value="${s.port}">${e(s.name)} · ${e(s.kind||'')} · :${s.port}</option>`).join('');
if(t.some(s=>String(s.port)===cur))who.value=cur;else{const l=t.find(s=>s.name==='lead');if(l)who.value=l.port}}
const s=agents.find(x=>String(x.port)===who.value);
hint.textContent=s&&s.input?`Input: ${s.input} Output: ${s.output}`:''}
who.onchange=targets;
function banner(){const ls=agents.filter(s=>s.up&&!s.parent_port&&s.kind!=='plain'&&typeof s.live==='boolean'),off=ls.filter(s=>!s.live);
if(off.length){mode.className='off';mode.textContent=`OFFLINE stand-in: ${off.map(s=>s.name).join(', ')} reply with canned text, not real answers. Set ANTHROPIC_API_KEY and restart the server to use Claude.`}
else if(ls.length){mode.className='on';mode.textContent=`LIVE Claude · ${ls[0].model}`}
else{mode.className='';mode.textContent=''}}
async function p(){agents=await (await fetch('api')).json();targets();banner();
g.innerHTML=agents.map(s=>`<div class=c style="margin-left:${(s.depth||0)*28}px"><h3><span class="d ${!s.up?'down':s.active?'busy':'up'}"></span>${e(s.name)}<small>${e(s.kind||'')}</small></h3>
<small>${s.up?`pid ${s.pid} · :${s.port} · up ${s.uptime_s}s · <a href="http://127.0.0.1:${s.port}/dashboard">detail</a>`:`:${s.port} · not responding`}</small>
${s.up?`<div style="margin-top:6px">active <b>${s.active}</b> · done <b>${s.completed}</b> · errors <b>${s.errors}</b></div>
<table>${s.recent.slice(0,6).map(r=>`<tr><td>${r.id.slice(0,6)}<td>${e(r.input)}<td class="${r.state=='running'||r.state=='input-required'?'r':r.state=='error'?'e':''}">${r.state}<td>${r.secs}s</tr>`).join('')}</table>
<pre class=l>${e((s.logs||[]).slice(-4).join('\\n'))}</pre>`:''}</div>`).join('')}
sendform.onsubmit=async ev=>{ev.preventDefault();const text=txt.value.trim();msg.textContent='';
if(!text||!who.value){msg.textContent='pick a running agent and write a task';return}
const r=await post('api/tasks',{port:+who.value,text});
if(r.ok){txt.value='';q()}else msg.textContent=(await r.json()).error};
const cards={};
const card=r=>`<h3><span class="d ${r.state=='completed'?'up':r.state=='failed'?'down':'busy'}"></span>${e(r.role)}<small>${r.state} · ${r.secs}s</small></h3>
<div>${e(r.text)}</div>${r.state=='completed'||r.state=='failed'
?`<details><summary>log (${r.logs.length} lines) · the result is in the document below</summary><pre class=l>${e(r.logs.join('\\n'))}</pre></details>`
:`<pre class=l>${e(r.logs.slice(-12).join('\\n'))}</pre>`}
${r.state=='asking'?`<div class=ask><b>${e(r.question)}</b><br><input class=ans placeholder="your answer"> <button class=sendans data-id="${r.id}">Answer</button></div>`:''}`;
async function q(){const rs=await (await fetch('api/tasks')).json();
for(const r of rs.slice().reverse()){let c=cards[r.id];
if(!c){c=cards[r.id]=document.createElement('div');c.className='c';runs.prepend(c)}
const sig=JSON.stringify([r.state,r.logs.length,r.question,r.result]);if(c.dataset.sig===sig)continue;
const old=c.querySelector('.ans'),v=old?old.value:'',focus=old&&document.activeElement===old;
c.innerHTML=card(r);c.dataset.sig=sig;const n=c.querySelector('.ans');if(n){n.value=v;if(focus)n.focus()}}
for(const id in cards)if(!rs.some(r=>r.id===id)){cards[id].remove();delete cards[id]}}
async function answer(btn){const i=btn.parentElement.querySelector('.ans');
await post(`api/tasks/${btn.dataset.id}/answer`,{text:i.value});i.value='';q()}
let dsig='';
async function d(){const es=await (await fetch('api/document')).json();
const sig=JSON.stringify(es.map(x=>[x.n,x.kind,x.text.length]));if(sig===dsig)return;dsig=sig;
doc.innerHTML=es.length?es.map(x=>`<div class="${x.kind=='input'?'din':x.kind=='failed'?'dout dfail':'dout'}"><b>${e(x.heading)}</b><pre>${e(x.text)}</pre></div>`).join('')
:'<small>Empty. Each task you send is added here, and its result after it.</small>'}
clr.onclick=async()=>{if(confirm('Clear the document?')){await post('api/document/clear',{});d()}};
runs.onclick=ev=>{if(ev.target.classList.contains('sendans'))answer(ev.target)};
runs.onkeydown=ev=>{if(ev.key==='Enter'&&ev.target.classList.contains('ans'))answer(ev.target.parentElement.querySelector('.sendans'))};
p();q();d();setInterval(p,1000);setInterval(q,1000);setInterval(d,1000)</script>"""

async def page(request):
    return HTMLResponse(PAGE)

app = Starlette(routes=[
    Route("/", local_only(page)),
    Route("/api", local_only(api)),
    Route("/api/tasks", local_only(list_tasks), methods=["GET"]),
    Route("/api/tasks", local_only(start_task, write=True), methods=["POST"]),
    Route("/api/tasks/{id}/answer", local_only(answer_task, write=True), methods=["POST"]),
    Route("/api/document", local_only(get_document)),
    Route("/api/document.md", local_only(download_document)),
    Route("/api/document/clear", local_only(clear_document, write=True), methods=["POST"]),
])

class Monitor(Runnable):
    def run(self):
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")

main = Monitor.main

if __name__ == "__main__":
    main()
