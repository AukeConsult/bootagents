"""The MCP servers that have been saved: `works/mcp/<name>.json`, one definition each.

    {"name": "github", "mode": "client", "url": "https://...", "auth_key": "@github_mcp_key", "auth_header": "",
     "protocol": "2026-07-28", "server": {"name": "...", "title": "", "version": "1"},
     "tools": {"get_issue": {"title": "", "description": "...", "input_schema": {...}, "annotations": {}, "access": "read"}}}

A definition is configuration, saved by a human (the monitor's MCP page). It holds no secret: the key is `@name` of a value
in .env ending in `_mcp_key`, or "" for a server that takes none. The tool texts are **pinned**: what was read and reviewed is what is kept, whatever the server
says later. `access` is the human's mark, `read`, `write` or "" (not offered); the server's own annotations are not trusted.
`mode` says who will call the server: the agent (`client`) or the Claude API (`api`, read tools only, not built yet). A role
attaches the tools (functions.mcp_tools). A server the agent calls may be local; one the Claude API calls must be public."""
import json, os, re

from functions import env, mcp_client, refs
from functions.session import RESERVED

NAME = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")            # no `__`: it joins a server's name and a tool's
MAX_NAME = 32
OFFERED = re.compile(r"[A-Za-z0-9_-]+")                 # what a model accepts as a tool name
MAX_OFFERED = 64                                        # of `<server>__<tool>`
MODES = ("client", "api")
ACCESS = ("", "read", "write")
MAX_TOOLS = 1000
MAX_TEXT = 20_000                                       # of one description; a longer one is refused, not shortened
MAX_SIZE = 2_000_000                                    # of one definition


class Exists(ValueError):
    """There is a server of that name already, and the caller did not say to replace it."""


def directory():
    return env.works_dir() / "mcp"


def _path(name: str):
    if not isinstance(name, str) or len(name) > MAX_NAME or not NAME.fullmatch(name) or name in RESERVED:
        raise ValueError(f"a server's name is 1 to {MAX_NAME} small letters and digits, with single underscores between them")
    return directory() / f"{name}.json"


def _text(value, what: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{what} must be a text of at most {limit:,} characters")
    return value


def _object(value, what: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be an object")
    return value


def _nearby(host: str) -> bool:
    """A host that is plainly not on the internet (a name is not looked up here)."""
    try:
        return mcp_client.local(host)
    except ValueError:                                  # a name, not a number
        return host == "localhost" or host.endswith((".localhost", ".local")) or "." not in host


def validate(doc) -> dict:
    """The definition as it is kept, or ValueError. Nothing typed for the key is quoted back."""
    doc = _object(doc, "a server")
    name = doc.get("name")
    _path(name)
    mode = doc.get("mode")
    if mode not in MODES:
        raise ValueError("mode is client or api")

    url = _text(doc.get("url"), "the address", 2000).strip()
    if refs.is_ref(url):
        refs.plain_ref("url", url)
    else:
        host = mcp_client.check_address(url)
        if mode == "api" and (not url.lower().startswith("https://") or _nearby(host)):
            raise ValueError("in api mode the Claude API calls the server, so it needs a public https address")
    key = _text(doc.get("auth_key", ""), "the key", 100).strip()      # "" for a server that takes none
    key_name = mcp_client.key_name(key) if key else ""
    header = mcp_client.check_header(_text(doc.get("auth_header", ""), "the header", 64).strip())
    if header and not key:
        raise ValueError("a header for the key goes with a key")
    if mode == "api" and header:
        raise ValueError("in api mode the key can only be sent as Authorization: Bearer, not in another header")

    given = _object(doc.get("tools"), "tools")
    if len(given) > MAX_TOOLS:
        raise ValueError(f"a server can have at most {MAX_TOOLS} tools here")
    tools = {}
    for tool, t in given.items():
        if not tool or len(tool) > 128 or not tool.isprintable():
            raise ValueError("a tool's name must be 1 to 128 printable characters")
        t = _object(t, f"tool {tool}")
        access = t.get("access", "")
        if access not in ACCESS:
            raise ValueError(f"tool {tool}: access is read, write or empty")
        if access == "write" and mode == "api":
            raise ValueError(f"tool {tool}: a server in api mode offers read tools only (nothing could ask you first)")
        if access and (not OFFERED.fullmatch(tool) or len(f"{name}__{tool}") > MAX_OFFERED):
            raise ValueError(f"tool {tool} cannot be offered: {name}__{tool} must be at most {MAX_OFFERED} letters, digits, _ or -")
        tools[tool] = {"title": _text(t.get("title", ""), f"tool {tool}: title"),
                       "description": _text(t.get("description", ""), f"tool {tool}: description"),
                       "input_schema": _object(t.get("input_schema", {}), f"tool {tool}: input_schema"),
                       "annotations": _object(t.get("annotations", {}), f"tool {tool}: annotations"), "access": access}

    server = _object(doc.get("server", {}), "server")
    out = {"name": name, "mode": mode, "url": url, "auth_key": key, "auth_header": header,
           "protocol": _text(doc.get("protocol", ""), "protocol", 20),
           "server": {k: _text(server.get(k, ""), f"server {k}", 500) for k in ("name", "title", "version")}, "tools": tools}
    written = json.dumps(out, ensure_ascii=False)
    if len(written) > MAX_SIZE:
        raise ValueError(f"the definition is larger than {MAX_SIZE:,} characters")
    value = (env.value(key_name) or "").strip() if key_name else ""
    if value and value in written:                              # a definition never holds the key, however it got there
        raise ValueError("the definition holds the value of the key; it is not saved")
    return out


def load(name: str) -> dict:
    path = _path(name)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"there is no saved server {name!r}") from None
    doc = validate(doc)                                         # a file can be edited by hand
    if doc["name"] != name:
        raise ValueError(f"{path.name} holds another name, {doc['name']!r}")
    return doc


def save(doc, replace: bool = False) -> dict:
    doc = validate(doc)
    path = _path(doc["name"])
    if path.exists() and not replace:
        raise Exists(f"a server named {doc['name']} is saved already: open it to change it, or pick another name")
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".tmp")
    new.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(new, path)                                       # whole or not at all
    return doc


def delete(name: str) -> None:
    try:
        _path(name).unlink()
    except FileNotFoundError:
        raise ValueError(f"there is no saved server {name!r}") from None


def offered() -> list[dict]:
    """The tools a role may attach now: those marked read or write of the servers saved in client mode."""
    out = []
    for path in sorted(directory().glob("*.json")):
        try:
            doc = load(path.stem)
        except (ValueError, OSError):
            continue
        if doc["mode"] == "client":
            out += [{"server": doc["name"], "tool": name, "description": t["description"], "writes": t["access"] == "write"}
                    for name, t in doc["tools"].items() if t["access"]]
    return out


def listing() -> list[dict]:
    """One row per file, a broken one with why."""
    rows = []
    for path in sorted(directory().glob("*.json")):
        row = {"name": path.stem, "mode": "", "url": "", "auth_key": "", "read": 0, "write": 0, "tools": 0, "error": ""}
        try:
            doc = load(path.stem)
            marks = [t["access"] for t in doc["tools"].values()]
            row.update(mode=doc["mode"], url=doc["url"], auth_key=doc["auth_key"], read=marks.count("read"),
                       write=marks.count("write"), tools=len(marks))
        except (ValueError, OSError) as e:
            row["error"] = str(e)
        rows.append(row)
    return rows
