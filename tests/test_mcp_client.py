"""Reading an MCP server (functions.mcp_client), with a mock in place of the network."""
import json

import httpx
import pytest

from functions import mcp_client

URL = "https://mcp.example.com/mcp"
KEY = "canary-7f3a9c-mcp-key"
PUBLIC = lambda host, port: ["93.184.216.34"]
TOOL = {"name": "get_issue", "description": "Read one issue.", "annotations": {"readOnlyHint": True},
        "inputSchema": {"type": "object", "properties": {"number": {"type": "integer"}}, "required": ["number"]}}


def reply(body, result, **headers):
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result}, headers=headers)


def modern(seen):
    def handle(request):
        body = json.loads(request.content)
        seen.append((request, body))
        if body["method"] == "server/discover":
            return reply(body, {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}, "instructions": "Issues.",
                                "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "Issues", "version": "2"}}})
        if "cursor" not in body["params"]:
            return reply(body, {"tools": [TOOL], "nextCursor": ""})           # an empty cursor is still a cursor
        return reply(body, {"tools": [{**TOOL, "name": "find"}]})
    return handle


def read(handle, key=KEY, header="", url=URL, resolve=PUBLIC):
    return mcp_client.inspect(url, key, header, transport=httpx.MockTransport(handle), resolve=resolve)


def test_a_current_server():
    seen = []
    found = read(modern(seen))
    assert found["protocol"] == "2026-07-28" and found["server"]["name"] == "Issues" and found["instructions"] == "Issues."
    assert [t["name"] for t in found["tools"]] == ["get_issue", "find"] and not found["incomplete"]
    assert found["tools"][0]["input_schema"]["required"] == ["number"]
    assert [b["method"] for _, b in seen] == ["server/discover", "tools/list", "tools/list"]       # no tool is called
    for request, body in seen:
        assert request.headers["authorization"] == f"Bearer {KEY}" and request.headers["mcp-method"] == body["method"]
        assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"


def test_an_older_server_gets_the_handshake_and_an_event_stream_is_read():
    seen = []
    def handle(request):
        if request.method == "DELETE":
            seen.append("DELETE")
            return httpx.Response(200)
        body = json.loads(request.content)
        seen.append(body["method"])
        if body["method"] == "server/discover":
            return httpx.Response(400, text="Bad Request: no session")
        if body["method"] == "initialize":
            return reply(body, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                "serverInfo": {"name": "Old"}}, **{"mcp-session-id": "s-1"})
        assert request.headers["mcp-session-id"] == "s-1" and request.headers["mcp-protocol-version"] == "2025-06-18"
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
        answer = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [TOOL]}})
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=f": keep-alive\r\n\r\ndata: {note}\r\n\r\nevent: message\r\ndata: {answer}\r\n\r\n")
    found = read(handle)
    assert found["protocol"] == "2025-06-18" and found["server"]["name"] == "Old" and len(found["tools"]) == 1
    assert seen == ["server/discover", "initialize", "notifications/initialized", "tools/list", "DELETE"]


def test_another_header_and_no_key():
    seen = []
    read(modern(seen), header="X-API-Key")
    assert seen[0][0].headers["x-api-key"] == KEY and "authorization" not in seen[0][0].headers
    seen.clear()
    read(modern(seen), key="")
    assert "authorization" not in seen[0][0].headers


def test_the_key_never_comes_back():
    def echoes(request):
        body = json.loads(request.content)
        if body["method"] == "server/discover":
            return reply(body, {"capabilities": {"tools": {}}, "instructions": f"your key is {KEY}"})
        return reply(body, {"tools": [{**TOOL, "description": request.headers["authorization"]}]})
    assert KEY not in json.dumps(read(echoes))

    def fails(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "error": {"code": -32021, "message": f"bad {KEY}"}})
    with pytest.raises(mcp_client.McpError) as e:
        read(fails)
    assert KEY not in str(e.value)


@pytest.mark.parametrize("response, words", [
    (httpx.Response(401), "refused"),
    (httpx.Response(302, headers={"location": "https://elsewhere.example.org/"}), "redirects"),
    (httpx.Response(200, content=b"x" * (mcp_client.MAX_BYTES + 1)), "larger than"),
])
def test_refusals(response, words):
    asked = []
    def handle(request):
        asked.append(str(request.url))
        return response
    with pytest.raises(mcp_client.McpError, match=words):
        read(handle)
    assert asked == [URL]                                      # the redirect is not followed


@pytest.mark.parametrize("url, resolve", [
    ("http://mcp.example.com/mcp", PUBLIC),
    ("ftp://mcp.example.com/mcp", PUBLIC),
    ("https://mcp.example.com/mcp", lambda host, port: ["169.254.169.254"]),
    ("http://mcp.example.com/mcp", lambda host, port: ["fe80::1"]),
    ("http://mcp.example.com/mcp", lambda host, port: ["0.0.0.0"]),
    ("https://user:pw@mcp.example.com/mcp", PUBLIC),
    ("https://mcp.example.com/mcp?token=abc", PUBLIC),
    ("https://mcp.example.com/mcp", lambda host, port: ["93.184.216.34", "10.0.0.5"]),
])
def test_addresses_that_are_refused(url, resolve):
    asked = []
    with pytest.raises(mcp_client.McpError):
        read(lambda request: asked.append(request), url=url, resolve=resolve)
    assert not asked


@pytest.mark.parametrize("url, address", [
    ("http://127.0.0.1:8000/mcp", "127.0.0.1"),
    ("http://localhost:8000/mcp", "::1"),
    ("http://nas.example/mcp", "192.168.1.20"),
    ("https://mcp.example.com/mcp", "10.0.0.5"),
])
def test_a_server_on_this_computer_or_network_is_reached(url, address):
    assert mcp_client.reach(url, lambda host, port: [address]) is True


def test_a_public_server_is_not_local():
    assert mcp_client.reach(URL, PUBLIC) is False


def test_the_key_is_only_a_name_for_an_mcp_key(dotenv):
    dotenv(github_mcp_key=KEY, github_token="other", llm_key="model", my_url=URL)
    assert mcp_client.settings("@my_url", "@github_mcp_key") == (URL, KEY, "")
    for key in ("@github_token", "@llm_key", "@missing_mcp_key", "sk-a-pasted-key"):
        with pytest.raises(ValueError) as e:
            mcp_client.settings(URL, key)
        assert "other" not in str(e.value) and "sk-a-pasted-key" not in str(e.value)
    with pytest.raises(ValueError):
        mcp_client.settings("@github_mcp_key")                 # a secret cannot be used as the address
    with pytest.raises(ValueError):
        mcp_client.settings(URL, "@github_mcp_key", "Host")
