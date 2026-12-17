"""The web page: every agent process (up/down, pid, counts, recent tasks and logs) and a form to send a task to a running
top-level agent, with its log lines, questions and result shown as it works. http://127.0.0.1:9000 (if that port is taken
it takes another and says which; `bootagents-server` prints the address)

This module serves the page and runs the process. The page is plain static files (HTML, CSS and ES modules, no build step)
in the `client.webui` package; the JSON API under /api is all it uses and is in client.clientapi. Routes here: /, /agents,
/roles, /skills, /workers, /sessions, /skillsets, /saved-skillsets, /run, /debug, /interfaces, /setup, /mcp and /docs (the pages)
and /static/<file> (their files). All of them are local only, like the API (client.clientapi.local_only)."""
import uvicorn
from pathlib import Path
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from client import clientapi, webui
from client.clientapi import HOSTS, PORT, local_only
from functions.core.runnable import Runnable

# The page itself is static files in the `client.webui` package (index.html, style.css, ES modules). Only the names listed here are
# served, never a path taken from the request, so there is nothing to traverse; tests/test_monitor.py checks the list is
# the whole folder. The headers keep the page to its own scripts: nothing inline, so text an agent produces cannot run.
PAGES = {"/": "index.html", "/agents": "agents.html", "/roles": "roles.html", "/skills": "skills.html", "/workers": "workers.html", "/sessions": "sessions.html", "/skillsets": "skillsets.html", "/saved-skillsets": "saved.html", "/run": "run.html", "/debug": "debug.html", "/interfaces": "interfaces.html", "/setup": "setup.html", "/mcp": "mcp.html", "/docs": "docs.html"}          # the pages (each has the menu, see webui/menu.js)
STATIC = ("api.js", "agents.js", "app.js", "debug.js", "docs.js", "markdown.js", "session.js", "dom.js", "interfaces.js", "mcp.js", "menu.js", "roleview.js", "roles.js", "run.js", "saved.js", "sendoptions.js", "sessions.js", "sessionview.js", "setup.js", "skills.js", "skillsets.js", "style.css", "workers.js")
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
    *clientapi.routes,
])

class Monitor(Runnable):
    port = PORT

    def run(self):
        clientapi.RUNS.session.restore_latest()                       # go on in the session that was last open, with its skillset
        sock = self.listen()                                          # PORT if it is free, else whatever the OS gives
        HOSTS.clear()
        HOSTS.update({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})   # the Host header must be this page's real address
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])

main = Monitor.main

if __name__ == "__main__":
    main()
