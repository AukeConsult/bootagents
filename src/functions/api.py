"""Calling one configured HTTP API (kind `api`, functions.core.api_agent).

A role names its operations, so the caller never writes an address:

    operation.orders_of: GET /customers/{id}/orders?limit={limit?}; keep=id,total; items=20; The orders of a customer

  `{id}`        a parameter in the path or the query (one path segment: it cannot hold "/")
  `{path+}`     a parameter that may hold several segments (in the path only)
  `{limit?}`    an optional query parameter: left out of the address when not given
  `?*` / `&*`   any other parameter the caller gives is added to the query
  `keep=a,b.c`  the only fields of the answer that are given back (through lists)
  `items=20`    the most items of a list that are given back

The address is the role's `endpoint` (configuration only) and its path comes first; the key is added here and nowhere else.
Requests go through web.Fetcher (public addresses only, that host only, size and time limits), one request without redirects.
Only GET: a connector reads."""
import base64
import json
import mimetypes
import logging
import re
from dataclasses import dataclass
from urllib.parse import quote, quote_plus, urlencode, urlsplit

from functions import connectors, results, web
from functions.connectors import ConnectorError

logging.getLogger("httpx").setLevel(logging.WARNING)      # at INFO it logs every address, and one may hold a key

AUTHS = ("none", "bearer", "header", "query", "basic")
DEFAULT_ITEMS = 100
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]{0,39})([+?]?)\}")
QUERY_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_.\-$\[\]]{0,63}")
MAX_SPEC = 400
ERROR_CHARS = 500                     # of an error answer, shown to the caller


@dataclass(frozen=True)
class Operation:
    name: str
    path: str                         # the path template
    query: tuple = ()                 # (name, "{param}" or a literal, optional)
    extra: bool = False               # other parameters go into the query
    keep: tuple = ()                  # dot paths
    items: int = DEFAULT_ITEMS
    text: str = ""

    def params(self) -> list[tuple[str, bool]]:
        """(name, required) of what a caller gives."""
        out = {m.group(1): True for m in PARAM.finditer(self.path)}
        for _, value, optional in self.query:
            if m := PARAM.fullmatch(value):
                out[m.group(1)] = not optional
        return list(out.items())

    def hint(self) -> str:
        shown = connectors.signature(self.name, self.params())
        if self.extra: shown = shown[:-1] + (", " if self.params() else "") + "...)"
        return f"{shown}: {self.text}" if self.text else shown


def parse_operation(name: str, spec: str) -> Operation:
    """An operation from its line. ValueError says what is wrong."""
    def wrong(why): raise ValueError(f"operation {name[:40]}: {why}")
    if not NAME.fullmatch(name): wrong("a name is lowercase letters, digits and _")
    if not isinstance(spec, str) or len(spec) > MAX_SPEC or any(ord(c) < 32 for c in spec):
        wrong(f"it is one line of at most {MAX_SPEC} characters")
    call, *rest = [part.strip() for part in spec.split(";")]
    method, _, target = call.partition(" ")
    target = target.strip()
    if method != "GET": wrong("only GET: a connector reads")
    if not target.startswith("/") or target.startswith("//") or "#" in target or " " in target or "\\" in target:
        wrong("the address is a path under the endpoint, such as GET /users/{id}")
    keep, items, text = (), DEFAULT_ITEMS, []
    for part in rest:
        if part.startswith("keep="):
            keep = tuple(p.strip() for p in part[5:].split(",") if p.strip())
        elif part.startswith("items="):
            if not part[6:].strip().isdigit() or not 1 <= int(part[6:]) <= 1000: wrong("items is a number from 1 to 1000")
            items = int(part[6:])
        elif part:
            text.append(part)
    # the query starts at the first "?" that is not part of {name?}
    split = next((i for i, c in enumerate(target) if c == "?" and not re.match(r"\?\}", target[i:])), None)
    path, tail = (target, "") if split is None else (target[:split], target[split + 1:])
    if any(s in (".", "..") for s in path.split("/")): wrong("the path has no . or .. segments")
    if re.search(r"[{}]", PARAM.sub("", path)) or any(m.group(2) == "?" for m in PARAM.finditer(path)):
        wrong("a path parameter is {name}, or {name+} for several segments")
    query, extra = [], False
    for pair in filter(None, tail.split("&")):
        if pair == "*":
            extra = True
            continue
        key, eq, value = pair.partition("=")
        m = PARAM.fullmatch(value)
        if not eq or not QUERY_NAME.fullmatch(key) or (not m and re.search(r"[{}]", value)) or (m and m.group(2) == "+"):
            wrong("a query is name={param}, name={param?} or name=value, joined with &")
        query.append((key, value, bool(m) and m.group(2) == "?"))
    return Operation(name, path, tuple(query), extra, keep, items, "; ".join(text))


def operations(pairs) -> dict[str, Operation]:
    """The operations of a role from its (name, line) pairs."""
    return {name: parse_operation(name, spec) for name, spec in pairs}


def check_base(endpoint: str) -> str:
    """The host of an API's `endpoint`. ValueError unless it is a plain https address."""
    host = web.host_of(endpoint)
    web.check_endpoint(endpoint, (host or "-",))
    return host


def auth_problem(auth: str, auth_name: str, auth_user: str) -> str:
    """What is wrong with how a role authenticates, or ""."""
    if auth not in AUTHS:
        return f"auth must be one of {', '.join(AUTHS)}"
    if auth == "header":
        try: web.check_header(auth_name)
        except ValueError: return "auth: header needs auth_name, the header the key goes in (such as X-API-Key)"
    if auth == "query" and not QUERY_NAME.fullmatch(auth_name):
        return "auth: query needs auth_name, the query parameter the key goes in"
    if auth not in ("header", "query") and auth_name:
        return "auth_name goes with auth: header or query"
    if auth == "basic" and (not auth_user or ":" in auth_user or any(ord(c) < 32 for c in auth_user)):
        return "auth: basic needs auth_user, a user name without ':'"
    if auth != "basic" and auth_user:
        return "auth_user goes with auth: basic"
    return ""


def build(base: str, op: Operation, params: dict, reserved: str = "") -> str:
    """The address of one call. `reserved` is the query parameter the key goes in: no caller sets it."""
    def text(name, value) -> str:
        if not isinstance(value, connectors.SCALARS):
            raise ConnectorError(f"parameter {name} must be a text or a number")
        return str(value).lower() if isinstance(value, bool) else str(value)

    known = dict(op.params())
    unknown = sorted(set(params) - set(known))
    if unknown and not op.extra:
        raise ConnectorError(f"{op.name} has no parameter {unknown[0][:40]!r}; it is {op.hint()}")
    if missing := [n for n, required in known.items() if required and params.get(n) in (None, "")]:
        raise ConnectorError(f"{op.name} needs the parameter {missing[0]}; it is {op.hint()}")

    def fill(m):
        name, several = m.group(1), m.group(2) == "+"
        value = text(name, params[name])
        parts = value.strip("/").split("/") if several else [value]
        if any(p in ("", ".", "..") or "\\" in p or (not several and "/" in p) for p in parts):
            raise ConnectorError(f"parameter {name} cannot be {value[:60]!r}: it is part of the address")
        return "/".join(quote(p, safe="") for p in parts)

    url = base.rstrip("/") + PARAM.sub(fill, op.path)
    query = []
    for key, value, _ in op.query:
        m = PARAM.fullmatch(value)
        if not m: query.append((key, value))
        elif params.get(m.group(1)) not in (None, ""): query.append((key, text(m.group(1), params[m.group(1)])))
    for name in unknown:
        if not QUERY_NAME.fullmatch(name):
            raise ConnectorError(f"{name[:40]!r} is not a query parameter name")
        query.append((name, text(name, params[name])))
    if reserved and any(key == reserved for key, _ in query):
        raise ConnectorError(f"the parameter {reserved} holds the key: a call cannot set it")
    return url + ("?" + urlencode(query) if query else "")


def select(data, keep):
    """Only the fields named by the dot paths, through lists; everything when there are none."""
    if not keep:
        return data
    if isinstance(data, list):
        return [select(item, keep) for item in data]
    if not isinstance(data, dict):
        return data
    wanted: dict[str, list] = {}
    for path in keep:
        head, _, rest = path.partition(".")
        wanted.setdefault(head, []).append(rest)
    return {k: select(data[k], [] if "" in rest else rest) for k, rest in wanted.items() if k in data}


def limit(data, items: int, cut: list):
    """Every list at most `items` long; `cut` is given a True when one was shortened."""
    if isinstance(data, list):
        if len(data) > items:
            cut.append(True)
        return [limit(x, items, cut) for x in data[:items]]
    if isinstance(data, dict):
        return {k: limit(v, items, cut) for k, v in data.items()}
    return data


def forms(token: str, user: str = "") -> list[str]:
    """Every shape the key can come back in (as sent in a query, in a basic header), longest first."""
    if not token:
        return []
    out = {token, quote(token, safe=""), quote_plus(token), base64.b64encode(f"{user}:{token}".encode()).decode()}
    return sorted(out, key=len, reverse=True)


def redact(text: str, hidden) -> str:
    for form in hidden:
        text = text.replace(form, "[secret:auth_token]")
    return text


def file_name(headers: dict, url: str, kind: str) -> str:
    """What to call a file the API sent: the name it gives, else the last part of the address (never its query)."""
    given = re.search(r'filename="?([^";]+)', headers.get("content-disposition", ""))
    name = results.clean_name(given.group(1) if given else urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    return name if "." in name else name + (mimetypes.guess_extension(kind) or ".bin")


def attached_file(reply, url: str, kind: str, hidden, max_bytes: int) -> dict:
    """An answer that is not text, attached to the result: whole or not at all, and never one that holds the key."""
    if reply.truncated:
        raise ConnectorError(f"the file is larger than {max_bytes} bytes, and a part of a file is not passed on")
    if any(form.encode() in reply.content for form in hidden):
        raise ConnectorError("the answer holds the API's key and is not passed on")
    try: return results.attach(redact(file_name(reply.headers, url, kind), hidden), reply.content, kind)
    except ValueError as e: raise ConnectorError(str(e)) from None


def call(base: str, op: Operation, params: dict, auth: str = "none", auth_name: str = "", auth_user: str = "", token: str = "",
         max_bytes: int = web.MAX_BYTES, make_fetcher=None) -> dict:
    """One call: {operation, status, data or text, warning}. An answer that is not text is attached to the task's result, and
    `attached` says its name, type and size instead. ConnectorError for a call that cannot be made or an answer that is not one
    (an error status, a redirect)."""
    if auth != "none" and not token:
        raise ConnectorError("the API's key is not available: set this role's auth_token on the Setup page")
    url = build(base, op, params, auth_name if auth == "query" else "")
    host = check_base(base)
    header = None
    if auth == "bearer": header = (host, "Authorization", f"Bearer {token}")
    elif auth == "header": header = (host, auth_name, token)
    elif auth == "basic": header = (host, "Authorization", "Basic " + base64.b64encode(f"{auth_user}:{token}".encode()).decode())
    elif auth == "query": url += ("&" if "?" in url else "?") + urlencode([(auth_name, token)])
    hidden = forms(token, auth_user)
    fetcher = (make_fetcher or (lambda h: web.Fetcher((h,), exact=True, max_bytes=max_bytes)))(host)
    try:
        r = fetcher.get(url, accept=web.API_ACCEPT, auth=header)
    except web.WebError as e:
        raise ConnectorError(redact(str(e), hidden)) from None
    if 300 <= r.status_code < 400:
        raise ConnectorError(f"the API answered {r.status_code} with a redirect, which is not followed: check the role's endpoint")
    kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind and not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
        if r.status_code >= 400:
            raise ConnectorError(f"the API answered {r.status_code} with {kind}")
        info = attached_file(r, url, kind, hidden, max_bytes)
        return {"operation": op.name, "status": r.status_code, "attached": info, "warning": connectors.UNTRUSTED}
    body = r.text
    if r.status_code >= 400:
        note = " (it refused the key, or wants one)" if r.status_code in (401, 403) else ""
        raise ConnectorError(redact(f"the API answered {r.status_code}{note}: {body.strip()[:ERROR_CHARS]}", hidden))
    out = {"operation": op.name, "status": r.status_code}
    data, parsed = None, False
    if kind.endswith("json") or body.lstrip()[:1] in ("{", "["):
        try: data, parsed = json.loads(body), True
        except ValueError:
            if r.truncated:
                raise ConnectorError(f"the answer is larger than {max_bytes} bytes; ask for less") from None
    if parsed:
        cut: list = []
        out["data"] = limit(select(data, op.keep), op.items, cut)
        if cut: out["note"] = f"lists were cut at {op.items} items"
        if len(shown := connectors.dumps(out["data"])) > connectors.RESULT_CHARS:
            del out["data"]
            out.update(text=shown[:connectors.RESULT_CHARS], note=f"the answer is {len(shown)} characters and was cut: "
                                                                 "name the fields to keep with keep= in the operation")
    else:
        out["text"] = body[:connectors.RESULT_CHARS]
        if len(body) > connectors.RESULT_CHARS or r.truncated: out["note"] = "the answer was cut"
    out["warning"] = connectors.UNTRUSTED
    return json.loads(redact(connectors.dumps(out), hidden))
