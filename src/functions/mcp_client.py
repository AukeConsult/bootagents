"""Read what an MCP server says about itself: its name, its instructions and its tools (the monitor's MCP page).

It reads what a server offers (`inspect`) and calls one of its tools (`call`). Plain HTTP (MCP's Streamable HTTP transport), so no extra package: a `server/discover` of
the current protocol (2026-07-28) first, and the older `initialize` handshake for a server that does not know it. The older
HTTP+SSE transport and OAuth are not supported; a server is reached with a fixed key or none.

The boundary, in code:

  - the address is configuration a human saved, never something a task or a model says. The call is made by this program, so
    the server may be on this computer or the local network; a public one needs https, a local one may be plain http.
    Link-local addresses (cloud metadata), multicast and reserved ones are refused; redirects are not followed;
  - the key is `@name` of a value in .env whose name ends in `_mcp_key`, so this page cannot be used to send any other
    secret somewhere; it goes to the one host of the address and is redacted from everything returned;
  - time and size are limited, and a too large answer is refused, not shortened.

What a server says is untrusted text: show it as text, and do not put it into a prompt unreviewed."""
import base64, ipaddress, json, re, socket, time
from urllib.parse import urlsplit

import httpx

from functions import api, env, refs, web

VERSION = "2026-07-28"                  # the current protocol: no session, no handshake
LEGACY_VERSION = "2025-11-25"           # what an older server is offered in `initialize`
CLIENT = {"name": "bootagents", "version": "0.1"}
KEY_ENDING = refs.MCP_KEY_ENDING
TIMEOUT = 15.0                          # seconds for one request
CALL_TIMEOUT = 25.0                     # seconds for a tool call: under the limit a tool has (tools.TIMEOUT)
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")          # what a header may be named (RFC 9110)
MAX_BYTES = 2_000_000                   # of one answer
MAX_PAGES = 20                          # of the tool list
MODERN_ERRORS = (-32020, -32021, -32022)        # an error only a current server gives: do not fall back


class McpError(ValueError):
    """The server could not be read; the message says why and is shown to the human."""


def key_name(ref: str) -> str:
    """The name in .env the key `@name` means. ValueError unless it is one an MCP server may be sent; what was typed is never
    quoted (it may be a real key)."""
    if not refs.is_ref(ref):
        raise McpError(f"the key is secret: put it in .env as a name ending in {KEY_ENDING} and write @name here")
    name = refs.secret_ref("auth_token", ref)
    if not name.endswith(KEY_ENDING):
        raise McpError(f"only a name ending in {KEY_ENDING} may be sent to an MCP server, such as @github{KEY_ENDING}")
    return name


def check_header(header: str) -> str:
    if header and (not web.HEADER.fullmatch(header) or header.lower() in web.FORBIDDEN_HEADERS
                   or header.lower().startswith("mcp-")):
        raise McpError("that header cannot carry a key")
    return header


def check_address(url: str) -> str:
    """The host of the address. ValueError unless it is a plain http or https address (which of the two it may be depends on
    where the host is, checked at the request: `reach`)."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    if not host or parts.scheme not in ("http", "https") or parts.username or parts.password or parts.query or parts.fragment:
        raise McpError("the address must be a plain http or https address, without user name, query or fragment")
    return host


def local(address: str) -> bool:
    """An address of this computer or the local network: not link-local (cloud metadata is there), multicast or reserved."""
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_loopback:
        return True
    return not (ip.is_global or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved)


def reach(url: str, resolve=None) -> bool:
    """Whether the server at `url` is a local one, after the check that it may be called at all: every address of its host is
    public (and the address https), or every one is local."""
    host = check_address(url)
    parts = urlsplit(url)
    resolve = resolve or (lambda name, port: [i[4][0] for i in socket.getaddrinfo(name, port, proto=socket.IPPROTO_TCP)])
    try:
        addresses = resolve(host, parts.port or (443 if parts.scheme == "https" else 80))
    except (OSError, ValueError) as e:
        raise McpError(f"cannot look up {host}: {e}") from None
    if addresses and all(local(a) for a in addresses):
        return True
    if not addresses or not all(web.public(a) for a in addresses):
        raise McpError(f"{host} is neither a public address nor one of the local network, so it is not called")
    if parts.scheme != "https":
        raise McpError("a server on the internet needs an https address (plain http is for a local one)")
    return False


def settings(url: str, key: str = "", header: str = "") -> tuple[str, str, str]:
    """(address, key, header) from what the page sent: the address as written or as `@name`, the key only as `@name`.
    ValueError never quotes what was typed (it may be a real key)."""
    url, key, header = url.strip(), key.strip(), header.strip()
    if refs.is_ref(url):
        name = refs.plain_ref("url", url)
        url = (env.value(name) or "").strip()
        if not url:
            raise McpError(f"{name} is not in .env")
    if key:
        name = key_name(key)
        key = (env.value(name) or "").strip()
        if not key:
            raise McpError(f"{name} is not in .env: add the line {name}=... to it")
        if not (key.isascii() and key.isprintable()):
            raise McpError(f"the value of {name} holds characters a header cannot carry")
    return url, key, check_header(header)


class _Server:
    """One server for the length of one reading or one call."""

    def __init__(self, url: str, key: str, header: str, transport=None, resolve=None, timeout: float = TIMEOUT):
        self.timeout = timeout
        nearby = reach(url, resolve)                           # refuses what may not be called
        self.url = url
        self.auth = {}
        if key:
            self.auth = {header: key} if header and header.lower() != "authorization" else {"Authorization": f"Bearer {key}"}
        self.client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=False,
                                   trust_env=not nearby,       # a proxy of the environment is not asked for a local server
                                   headers={"User-Agent": web.user_agent()})
        self.headers: dict[str, str] = {}                      # what the protocol in use adds to every request
        self.ids = 0

    def close(self):
        try:
            if "Mcp-Session-Id" in self.headers:               # an older server holds a session: end it
                self.client.delete(self.url, headers={**self.headers, **self.auth})
        except httpx.HTTPError:
            pass
        finally:
            self.client.close()

    def post(self, method: str, params: dict | None = None, notify: bool = False, extra: dict | None = None):
        """One JSON-RPC message: (HTTP status, headers, the answer to it or None)."""
        body = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self.ids += 1
            body["id"] = self.ids
        if params is not None:
            body["params"] = params
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                   **self.headers, **(extra or {}), **self.auth}
        try:
            with self.client.stream("POST", self.url, content=json.dumps(body), headers=headers) as r:
                if r.status_code in (401, 403):
                    raise McpError(f"the server refused the request ({r.status_code}): the key is missing or wrong, "
                                   "or the server needs OAuth, which is not supported")
                if 300 <= r.status_code < 400:
                    raise McpError("the server redirects to another address; use the address it ends at")
                if notify:
                    return r.status_code, dict(r.headers), None
                return r.status_code, dict(r.headers), _answer(r, body["id"], self.timeout)
        except httpx.HTTPError as e:
            raise McpError(f"no answer from the server ({type(e).__name__})") from None


def _answer(response: httpx.Response, number: int, timeout: float = TIMEOUT) -> dict | None:
    """The JSON-RPC response with this id, from a JSON body or an event stream; None if there is none."""
    stream = "text/event-stream" in response.headers.get("content-type", "")
    buffer, data, size, deadline = b"", [], 0, time.monotonic() + timeout
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > MAX_BYTES:
            raise McpError(f"the server's answer is larger than {MAX_BYTES:,} bytes")
        if time.monotonic() > deadline:
            raise McpError(f"the server did not finish its answer within {timeout:g}s")
        buffer += chunk
        if not stream:
            continue
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:                           # the end of an event
                found = _message(b"\n".join(data), number)
                if found:
                    return found                              # the server may keep the stream open: stop here
                data = []
    if stream:
        return _message(b"\n".join(data), number)
    return _message(buffer, number)


def _message(raw: bytes, number: int) -> dict | None:
    try: m = json.loads(raw)
    except ValueError: return None
    if not isinstance(m, dict) or not ("result" in m or "error" in m):
        return None
    return m if m.get("id") == number or ("error" in m and m.get("id") is None) else None


def _result(status: int, message: dict | None, method: str) -> dict:
    if message and isinstance(message.get("result"), dict) and status < 300:
        return message["result"]
    error = (message or {}).get("error")
    if isinstance(error, dict):
        raise McpError(f"{method}: the server answered error {error.get('code')}: {str(error.get('message'))[:300]}")
    raise McpError(f"{method}: no MCP answer (HTTP {status}); is the address the server's MCP endpoint?")


def _hello(server: _Server) -> tuple[str, dict, dict]:
    """(protocol version, the server's description, what to send along in params): the current protocol if the server
    knows it, else the older handshake."""
    meta = {"io.modelcontextprotocol/protocolVersion": VERSION, "io.modelcontextprotocol/clientInfo": CLIENT,
            "io.modelcontextprotocol/clientCapabilities": {}}
    server.headers = {"MCP-Protocol-Version": VERSION}
    status, _, message = server.post("server/discover", {"_meta": meta}, extra={"Mcp-Method": "server/discover"})
    if message and isinstance(message.get("result"), dict) and status < 300:
        return VERSION, message["result"], {"_meta": meta}
    code = ((message or {}).get("error") or {}).get("code")
    if code in MODERN_ERRORS or status >= 500:
        _result(status, message, "server/discover")

    server.headers = {}
    status, headers, message = server.post("initialize", {"protocolVersion": LEGACY_VERSION, "capabilities": {},
                                                          "clientInfo": CLIENT})
    if status in (404, 405) and not message:
        raise McpError(f"HTTP {status}: not a Streamable HTTP MCP endpoint (the older HTTP+SSE transport is not supported)")
    said = _result(status, message, "initialize")
    version = str(said.get("protocolVersion") or LEGACY_VERSION)[:20]
    server.headers = {"MCP-Protocol-Version": version if version.isascii() and version.isprintable() else LEGACY_VERSION}
    session = headers.get("mcp-session-id", "")
    if session and session.isascii() and session.isprintable():
        server.headers["Mcp-Session-Id"] = session
    server.post("notifications/initialized", notify=True)
    return version, said, {}


def header_params(schema) -> list[tuple[str, tuple[str, ...]]]:
    """The arguments a tool wants repeated in `Mcp-Param-<name>` headers (`x-mcp-header` in its input schema), as (name, path of
    properties). McpError for an annotation the protocol does not allow: such a tool must not be used."""
    found, seen = [], set()

    def walk(node, path, reachable):
        if isinstance(node, list):
            for item in node:
                walk(item, path, False)
        if not isinstance(node, dict):
            return
        if "x-mcp-header" in node:
            name, kind = node["x-mcp-header"], node.get("type")
            if not (reachable and path and isinstance(name, str) and HEADER_NAME.fullmatch(name)
                    and kind in ("string", "integer", "boolean") and name.lower() not in seen):
                raise McpError("its x-mcp-header annotation is not allowed by the protocol")
            seen.add(name.lower())
            found.append((name, path))
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                for prop, inner in value.items():
                    walk(inner, (*path, prop), reachable)
            elif isinstance(value, (dict, list)):
                walk(value, path, False)                      # items, anyOf, $defs, ...: a header cannot name what is in there

    walk(schema, (), True)
    return found


def header_value(value) -> str:
    """An argument or a tool's name as a header carries it: as it is when it is plain ASCII, else in the protocol's Base64 form."""
    text = str(value).lower() if isinstance(value, bool) else str(value)
    plain = (text.isascii() and text.isprintable() and text == text.strip()
             and not (text.startswith("=?base64?") and text.endswith("?=")))
    return text if plain else f"=?base64?{base64.b64encode(text.encode('utf-8')).decode('ascii')}?="


def _param_headers(schema, arguments: dict) -> dict:
    out = {}
    for name, path in header_params(schema):
        value = arguments
        for part in path:
            value = value.get(part) if isinstance(value, dict) else None
        if isinstance(value, (str, int, bool)):               # an argument that is not there has no header
            out[f"Mcp-Param-{name}"] = header_value(value)
    return out


def call(url: str, key: str, header: str, tool: str, arguments: dict, schema: dict | None = None,
         transport=None, resolve=None) -> dict:
    """Call one tool: {"content": [...], "structured": ... or None, "is_error": bool}. The key is taken out of everything
    returned. McpError when there is no answer, the server refuses the request or it asks for more input."""
    forms = api.forms(key)
    server = None
    try:
        server = _Server(url, key, header, transport, resolve, timeout=CALL_TIMEOUT)
        _, _, params = _hello(server)
        extra = None
        if params:                                             # the current protocol names the call in headers too
            extra = {"Mcp-Method": "tools/call", "Mcp-Name": header_value(tool), **_param_headers(schema or {}, arguments)}
        status, _, message = server.post("tools/call", {**params, "name": tool, "arguments": arguments}, extra=extra)
        found = _result(status, message, "tools/call")
        if found.get("resultType") == "input_required":
            raise McpError("the server asks for more input before it answers, which is not supported")
        content = found.get("content")
        return _hide({"content": content if isinstance(content, list) else [], "structured": found.get("structuredContent"),
                      "is_error": found.get("isError") is True}, forms)
    except ValueError as e:                                    # McpError, web.WebError
        raise McpError(api.redact(str(e), forms)) from None
    finally:
        if server:
            server.close()


def _tool(t: dict) -> dict:
    def text(value): return value if isinstance(value, str) else ""
    def obj(value): return value if isinstance(value, dict) else {}
    return {"name": text(t.get("name")), "title": text(t.get("title")), "description": text(t.get("description")),
            "input_schema": obj(t.get("inputSchema")), "output_schema": obj(t.get("outputSchema")),
            "annotations": obj(t.get("annotations"))}


def _hide(value, forms):
    if isinstance(value, str): return api.redact(value, forms)
    if isinstance(value, dict): return {_hide(k, forms): _hide(v, forms) for k, v in value.items()}
    if isinstance(value, list): return [_hide(v, forms) for v in value]
    return value


def inspect(url: str, key: str = "", header: str = "", transport=None, resolve=None) -> dict:
    """What the server at `url` offers. `key` is the value itself (see `settings`); `transport` and `resolve` let a test
    stand in for the network."""
    forms = api.forms(key)
    server = None
    try:
        server = _Server(url, key, header, transport, resolve)
        protocol, said, params = _hello(server)
        capabilities = said.get("capabilities") if isinstance(said.get("capabilities"), dict) else {}
        info = said.get("serverInfo") or (said.get("_meta") or {}).get("io.modelcontextprotocol/serverInfo")
        info = info if isinstance(info, dict) else {}
        tools, rejected, cursor, more = [], [], None, "tools" in capabilities
        for _ in range(MAX_PAGES):
            if not more:
                break
            page = {**params, **({} if cursor is None else {"cursor": cursor})}
            extra = {"Mcp-Method": "tools/list"} if params else None
            status, _, message = server.post("tools/list", page, extra=extra)
            found = _result(status, message, "tools/list")
            for t in found.get("tools") or []:
                if not isinstance(t, dict):
                    continue
                one = _tool(t)
                try:
                    if params:                                 # the current protocol: a bad annotation rejects the tool
                        header_params(one["input_schema"])
                except (McpError, RecursionError):
                    rejected.append(one["name"])
                    continue
                tools.append(one)
            cursor = found.get("nextCursor")
            more = isinstance(cursor, str)                     # an empty cursor is a cursor too
        return _hide({"protocol": protocol,
                      "server": {k: str(info.get(k) or "") for k in ("name", "title", "version")},
                      "instructions": said.get("instructions") if isinstance(said.get("instructions"), str) else "",
                      "capabilities": sorted(str(c) for c in capabilities),
                      "tools": tools,
                      "rejected": rejected,                    # tools the protocol says must not be used
                      "incomplete": more}, forms)              # more pages than are read: said, not hidden
    except ValueError as e:                                    # McpError, web.WebError
        raise McpError(api.redact(str(e), forms)) from None
    finally:
        if server:
            server.close()
