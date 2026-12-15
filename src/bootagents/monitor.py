"""One page showing every agent process: up/down, pid, active/done counts, recent tasks. http://127.0.0.1:9000"""
import asyncio, httpx, uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, HTMLResponse
from starlette.routing import Route

import json
from functions.registry import REG
from functions.core.runnable import Runnable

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

async def api(request):
    async with httpx.AsyncClient() as c:
        return JSONResponse(tree_order(await asyncio.gather(*[one(c, d) for d in agents().values()])))

PAGE = """<!doctype html><meta charset=utf-8><title>Agent monitor</title>
<style>body{font:15px system-ui;margin:2rem;background:#fafafa;color:#222}h1{font-size:20px}
.g{display:flex;flex-direction:column;gap:14px;max-width:820px}pre.l{margin:8px 0 0;font:12px ui-monospace,monospace;color:#555;white-space:pre-wrap}
.c{background:#fff;border:1px solid #ddd;border-radius:10px;padding:14px}
.c h3{margin:0 0 4px;display:flex;align-items:center;gap:8px}.d{width:10px;height:10px;border-radius:50%}
.up{background:#1a9}.busy{background:#e90;animation:p 1s infinite}.down{background:#c33}
@keyframes p{50%{opacity:.3}}small{color:#777}table{width:100%;margin-top:8px;font-size:13px;border-collapse:collapse}
td{padding:2px 4px;border-top:1px solid #eee}.r{color:#e90}.e{color:#c33}</style>
<h1>Agent processes</h1><div class=g id=g></div>
<script>const e=t=>String(t).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function p(){const a=await (await fetch('api')).json();
g.innerHTML=a.map(s=>`<div class=c style="margin-left:${(s.depth||0)*28}px"><h3><span class="d ${!s.up?'down':s.active?'busy':'up'}"></span>${s.name}<small>${s.kind||''}</small></h3>
<small>${s.up?`pid ${s.pid} · :${s.port} · up ${s.uptime_s}s · <a href="http://127.0.0.1:${s.port}/dashboard">detail</a>`:`:${s.port} · not responding`}</small>
${s.up?`<div style="margin-top:6px">active <b>${s.active}</b> · done <b>${s.completed}</b> · errors <b>${s.errors}</b></div>
<table>${s.recent.slice(0,6).map(r=>`<tr><td>${r.id.slice(0,6)}<td>${e(r.input)}<td class="${r.state=='running'||r.state=='input-required'?'r':r.state=='error'?'e':''}">${r.state}<td>${r.secs}s</tr>`).join('')}</table>
<pre class=l>${e((s.logs||[]).slice(-4).join('\\n'))}</pre>`:''}</div>`).join('')}
p();setInterval(p,1000)</script>"""

app = Starlette(routes=[Route("/", lambda r: HTMLResponse(PAGE)), Route("/api", api)])

class Monitor(Runnable):
    def run(self):
        uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")

main = Monitor.main

if __name__ == "__main__":
    main()
