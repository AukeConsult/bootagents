"""Saved MCP server definitions (functions.mcp_definitions) and the monitor's routes for them."""
import json

import pytest
from starlette.testclient import TestClient

from bootagents import monitor
from functions import env, mcp_definitions, setup

KEY = "canary-51b0-mcp-key"
TOOL = {"title": "", "description": "Read one issue.", "input_schema": {"type": "object"}, "annotations": {}, "access": "read"}


@pytest.fixture(autouse=True)
def own_folder(monkeypatch, tmp_path, dotenv):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    dotenv(github_mcp_key=KEY)


def server(**changes):
    return {"name": "github", "mode": "client", "url": "https://mcp.example.com/mcp", "auth_key": "@github_mcp_key",
            "auth_header": "", "protocol": "2026-07-28", "server": {"name": "Issues"}, "tools": {"get_issue": dict(TOOL)},
            **changes}


def test_save_load_list_delete():
    mcp_definitions.save(server())
    path = env.works_dir() / "mcp" / "github.json"
    assert mcp_definitions.load("github")["tools"]["get_issue"]["access"] == "read" and KEY not in path.read_text(encoding="utf-8")
    with pytest.raises(mcp_definitions.Exists):
        mcp_definitions.save(server())
    mcp_definitions.save(server(tools={"get_issue": {**TOOL, "access": ""}}), replace=True)
    (row,) = mcp_definitions.listing()
    assert (row["name"], row["read"], row["tools"], row["error"]) == ("github", 0, 1, "")
    mcp_definitions.delete("github")
    assert mcp_definitions.listing() == []
    with pytest.raises(ValueError):
        mcp_definitions.load("github")


@pytest.mark.parametrize("changes", [
    {"name": "../x"}, {"name": "a__b"}, {"name": "Git"}, {"name": "con"},
    {"mode": "other"},
    {"url": "ftp://mcp.example.com"}, {"mode": "api", "url": "http://mcp.example.com"}, {"url": "https://u:p@mcp.example.com"}, {"url": "@github_mcp_key"},
    {"auth_key": "", "auth_header": "X-API-Key"}, {"auth_key": KEY}, {"auth_key": "@llm_key"}, {"auth_key": "@github_token"},
    {"auth_header": "Host"},
    {"mode": "api", "auth_header": "X-API-Key"},
    {"mode": "api", "tools": {"add": {**TOOL, "access": "write"}}},
    {"tools": {"a.b": TOOL}}, {"tools": {"x" * 60: TOOL}}, {"tools": {"a": {**TOOL, "access": "yes"}}},
    {"tools": {"a": {**TOOL, "description": "x" * (mcp_definitions.MAX_TEXT + 1)}}},
    {"tools": {"a": {**TOOL, "description": f"the key is {KEY}"}}},
])
def test_what_is_refused(changes):
    with pytest.raises(ValueError) as e:
        mcp_definitions.save(server(**changes))
    assert KEY not in str(e.value) and not list(mcp_definitions.directory().glob("*"))


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/mcp", "http://localhost/mcp", "https://10.0.0.5/mcp", "http://nas/mcp"])
def test_a_local_server_is_for_client_mode_only(url):
    assert mcp_definitions.validate(server(url=url))["url"] == url
    with pytest.raises(ValueError, match="public https"):
        mcp_definitions.validate(server(url=url, mode="api", tools={}))


def test_a_server_without_a_key():
    mcp_definitions.save(server(auth_key=""))
    assert mcp_definitions.load("github")["auth_key"] == "" and mcp_definitions.listing()[0]["error"] == ""
    assert "github_mcp_key" not in {r["name"] for r in setup.listing()["names"]}


def test_a_tool_that_cannot_be_offered_is_kept_unmarked():
    mcp_definitions.save(server(tools={"a.b": {**TOOL, "access": ""}}))
    assert "a.b" in mcp_definitions.load("github")["tools"]


def test_a_broken_file_is_listed_with_why():
    mcp_definitions.directory().mkdir(parents=True)
    (mcp_definitions.directory() / "broken.json").write_text("{", encoding="utf-8")
    (row,) = mcp_definitions.listing()
    assert row["name"] == "broken" and row["error"]


def test_the_setup_page_lists_the_key():
    mcp_definitions.save(server(url="@github_mcp_url"))
    rows = {r["name"]: r for r in setup.listing()["names"]}
    assert rows["github_mcp_key"]["secret"] and "value" not in rows["github_mcp_key"]
    assert not rows["github_mcp_url"]["secret"]
    assert "MCP server github.auth_key" in json.dumps(rows["github_mcp_key"])


def test_the_routes():
    with TestClient(monitor.app, base_url="http://127.0.0.1:9000") as c:
        assert c.post("/api/mcp/servers", json={"server": server()}).status_code == 200
        assert c.post("/api/mcp/servers", json={"server": server()}).status_code == 409
        assert c.post("/api/mcp/servers", json={"server": server(), "replace": True}).status_code == 200
        assert c.post("/api/mcp/servers", json={"server": server(name="x", auth_key=KEY)}).status_code == 400
        assert [r["name"] for r in c.get("/api/mcp/servers").json()] == ["github"]
        assert c.get("/api/mcp/servers/github").json()["auth_key"] == "@github_mcp_key"
        assert c.get("/api/mcp/servers/nothing").status_code == 404
        foreign = {"Origin": "https://evil.example.org"}
        assert c.post("/api/mcp/servers/github/delete", json={}, headers=foreign).status_code == 403
        assert c.post("/api/mcp/servers/github/delete", content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
        assert c.post("/api/mcp/servers/github/delete", json={}).status_code == 200
        assert c.get("/api/mcp/servers").json() == []
