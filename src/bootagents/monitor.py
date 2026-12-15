"""One page showing every agent process: up/down, pid, active/done counts, recent tasks. http://127.0.0.1:9000"""
import asyncio, httpx, uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, HTMLResponse
from starlette.routing import Route

import json
from functions.registry import REG
from functions.runnable import Runnable

def agents():                                   # agents register themselves; sub-agents appear and vanish live
    out = {}
    for f in sorted(REG.glob("*.json")) if REG.exists() else []:
        try: d = json.loads(f.read_text()); out[d["name"]] = d["port"]
        except Exception: pass
    return out

async def one(c, name, port):
    try:
        r = await c.get(f"http://127.0.0.1:{port}/status", timeout=1.5)
        return {**r.json(), "up": True}
    except Exception:
        (REG / f"{port}.json").unlink(missing_ok=True)   # stale entry
        return dict(name=name, port=port, up=False, recent=[])

async def api(request):
    async with httpx.AsyncClient() as c:
        return JSONResponse(await asyncio.gather(*[one(c, n, p) for n, p in agents().items()]))

PAGE = """<!doctype html><meta charset=utf-8><title>Agent monitor</title>
<style>body{font:15px system-ui;margin:2rem;background:#fafafa;color:#222}h1{font-size:20px}
.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px}
.c{background:#fff;border:1px solid #ddd;border-radius:10px;padding:14px}
.c h3{margin:0 0 4px;display:flex;align-items:center;gap:8px}.d{width:10px;height:10px;border-radius:50%}
.up{background:#1a9}.busy{background:#e90;animation:p 1s infinite}.down{background:#c33}
@keyframes p{50%{opacity:.3}}small{color:#777}table{width:100%;margin-top:8px;font-size:13px;border-collapse:collapse}
td{padding:2px 4px;border-top:1px solid #eee}.r{color:#e90}.e{color:#c33}</style>
<h1>Agent processes</h1><div class=g id=g></div>
<script>async function p(){const a=await (await fetch('api')).json();
g.innerHTML=a.map(s=>`<div class=c><h3><span class="d ${!s.up?'down':s.active?'busy':'up'}"></span>${s.name}</h3>
<small>${s.up?`pid ${s.pid} · :${s.port} · up ${s.uptime_s}s · <a href="http://127.0.0.1:${s.port}/dashboard">detail</a>`:`:${s.port} · not responding`}</small>
${s.up?`<div style="margin-top:6px">active <b>${s.active}</b> · done <b>${s.completed}</b> · errors <b>${s.errors}</b></div>
<table>${s.recent.slice(0,6).map(r=>`<tr><td>${r.id.slice(0,6)}<td>${r.input}<td class="${r.state=='running'||r.state=='input-required'?'r':r.state=='error'?'e':''}">${r.state}<td>${r.secs}s</tr>`).join('')}</table>`:''}</div>`).join('')}
p();setInterval(p,1000)</script>"""

app = Starlette(routes=[Route("/", lambda r: HTMLResponse(PAGE)), Route("/api", api)])

class Monitor(Runnable):
    def run(self):
        uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")

main = Monitor.main

if __name__ == "__main__":
    main()
