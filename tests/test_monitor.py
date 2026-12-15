"""Tests for the monitor web page's API: the local-only guards, and sending tasks to real agent processes."""
import asyncio, contextlib, json, time
import pytest
from starlette.testclient import TestClient
from bootagents import monitor
from bootagents.dummy import Dummy
from bootagents.worker import Worker
from functions.core.agent import wait_for_card
from functions.core.runnable import free_port
from functions.runs import Runs

LOCAL = "http://127.0.0.1:9000"
JSON = {"Content-Type": "application/json"}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A private registry the agents (child processes) write to and the monitor reads from."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.setattr(monitor, "REG", tmp_path / "registry")
    monkeypatch.setattr(monitor, "RUNS", Runs())
    (tmp_path / "registry").mkdir()
    return tmp_path / "registry"


@pytest.fixture
def client(registry):
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def register(registry, port, role="dummy", parent_port=None, kind="plain"):
    """A registry entry for an agent that is not actually running (enough for the checks that never contact it)."""
    (registry / f"{port}.json").write_text(json.dumps(
        dict(name=role, port=port, role=role, kind=kind, depth=1 if parent_port else 0, parent_port=parent_port)))


@contextlib.contextmanager
def agent(runnable, role, registry):
    port = free_port()
    proc = runnable.popen(role, port)
    try:
        asyncio.run(wait_for_card(port, proc))
        yield port
    finally:
        proc.terminate(); proc.wait(timeout=10)


def wait_for(client, run_id, state, timeout=60):
    """Poll the page's API until the run is in `state`; returns the run."""
    deadline, run = time.time() + timeout, None
    while time.time() < deadline:
        run = next(r for r in client.get("/api/tasks").json() if r["id"] == run_id)
        if run["state"] == state: return run
        time.sleep(0.2)
    pytest.fail(f"run never reached {state!r}: {run}")


# ---------------------------------------------------------------- the page and the local-only guards

def test_the_page_has_the_task_form(client):
    r = client.get("/")
    assert r.status_code == 200 and "Send a task" in r.text and 'id=sendform' in r.text and "api/tasks" in r.text


def test_the_page_is_served_for_localhost_too(registry):
    with TestClient(monitor.app, base_url="http://localhost:9000") as c:
        assert c.get("/").status_code == 200


def test_another_host_name_is_refused_so_dns_rebinding_cannot_reach_it(registry):
    with TestClient(monitor.app, base_url="http://evil.example:9000") as c:
        assert c.get("/").status_code == 403 and c.get("/api/tasks").status_code == 403
        assert c.post("/api/tasks", json={"port": 1, "text": "x"}).status_code == 403


def test_a_cross_site_origin_is_refused(client, registry):
    register(registry, 9400)
    r = client.post("/api/tasks", json={"port": 9400, "text": "x"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and monitor.RUNS.list() == []


def test_the_pages_own_origin_is_accepted(client, registry):
    register(registry, 9400)
    r = client.post("/api/tasks", json={"port": 9400, "text": "x"}, headers={"Origin": LOCAL})
    assert r.status_code == 201


def test_writes_must_be_json(client, registry):
    register(registry, 9400)
    r = client.post("/api/tasks", content='{"port": 9400, "text": "x"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 415 and monitor.RUNS.list() == []


@pytest.mark.parametrize("body", [None, [], {}, {"port": "x", "text": "t"}, {"port": 9400}, {"port": 9400, "text": "  "},
                                  {"port": 9400, "text": "x" * 20_001}])
def test_a_malformed_task_is_a_400(client, registry, body):
    register(registry, 9400)
    r = client.post("/api/tasks", content=json.dumps(body), headers=JSON)
    assert r.status_code == 400 and "error" in r.json()


def test_a_task_goes_only_to_a_registered_top_level_agent(client, registry):
    register(registry, 9500, role="critic", parent_port=9300, kind="llm")          # a sub-agent
    for port in (9500, 8080):                                                       # a sub-agent, and an unknown port
        r = client.post("/api/tasks", json={"port": port, "text": "x"})
        assert r.status_code == 404
    assert monitor.RUNS.list() == []


def test_the_agent_list_carries_each_roles_input_and_output(client, registry):
    register(registry, 9501, role="word_counter")
    entry = next(e for e in client.get("/api").json() if e["port"] == 9501)
    assert "the text to analyse" in entry["input"] and "longest_word" in entry["output"]


def test_answering_an_unknown_or_idle_run_is_refused(client, registry):
    assert client.post("/api/tasks/nope/answer", json={"text": "x"}).status_code == 404
    assert client.post("/api/tasks/nope/answer", json={"text": 5}).status_code == 400
    assert client.post("/api/tasks/nope/answer", content="x", headers={"Content-Type": "text/plain"}).status_code == 415


# ---------------------------------------------------------------- real agents behind the page

def test_the_page_has_the_mode_banner(client):
    page = client.get("/").text
    assert "<div id=mode></div>" in page and "OFFLINE stand-in" in page and "LIVE Claude" in page


def test_an_agent_without_an_api_key_reports_that_it_is_offline(client, registry):
    with agent(Worker, "critic", registry) as port:
        entry = next(e for e in client.get("/api").json() if e["port"] == port)
    assert entry["live"] is False and entry["model"] is None and entry["up"] is True


def test_an_agent_with_an_api_key_reports_that_it_is_live_and_which_model(client, registry, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-real-key")       # nothing calls Claude until a task arrives
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-test-model")
    with agent(Worker, "critic", registry) as port:
        entry = next(e for e in client.get("/api").json() if e["port"] == port)
    assert entry["live"] is True and entry["model"] == "claude-test-model"


def test_the_page_has_the_document_section(client):
    page = client.get("/").text
    assert "<h1>Document" in page and "api/document.md" in page and "api/document" in page and "id=clr" in page


def test_the_document_starts_empty(client):
    assert client.get("/api/document").json() == []
    r = client.get("/api/document.md")
    assert r.status_code == 200 and r.text == "# Document\n"
    assert r.headers["content-type"].startswith("text/markdown")
    assert 'filename="document.md"' in r.headers["content-disposition"]


def test_the_document_endpoints_are_local_only_and_clearing_must_be_json(registry):
    with TestClient(monitor.app, base_url="http://evil.example:9000") as c:
        assert c.get("/api/document").status_code == 403 and c.get("/api/document.md").status_code == 403
        assert c.post("/api/document/clear", json={}).status_code == 403
    with TestClient(monitor.app, base_url=LOCAL) as c:
        monitor.RUNS.document.add_input("lead", "keep me")
        assert c.post("/api/document/clear", content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
        assert c.post("/api/document/clear", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert len(c.get("/api/document").json()) == 1                       # none of the refused requests cleared it
        assert c.post("/api/document/clear", json={}).status_code == 200
        assert c.get("/api/document").json() == []


def test_a_task_sent_from_the_page_runs_on_a_real_agent(client, registry):
    with agent(Dummy, "dummy", registry) as port:
        r = client.post("/api/tasks", json={"port": port, "text": "hello page"})
        assert r.status_code == 201
        run = wait_for(client, r.json()["id"], "completed")
    assert json.loads(run["result"]) == {"echo": "hello page", "length": 10}
    assert run["role"] == "dummy" and run["text"] == "hello page"
    assert any("[dummy] running handlers.dummy:dummy_echo" in line for line in run["logs"])


def test_the_task_and_then_its_result_are_added_to_the_document(client, registry):
    with agent(Dummy, "dummy", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "hello document"}).json()["id"]
        wait_for(client, run_id, "completed")
    doc = client.get("/api/document").json()
    assert [(e["n"], e["kind"], e["role"]) for e in doc] == [(1, "input", "dummy"), (1, "result", "dummy")]
    assert doc[0]["text"] == "hello document"
    assert json.loads(doc[1]["text"]) == {"echo": "hello document", "length": 14}
    md = client.get("/api/document.md").text
    assert "## Task 1 → dummy\n\n> hello document" in md and "## Result of task 1 (dummy)" in md
    assert md.index("Task 1 →") < md.index("Result of task 1")             # the result comes after the task


def test_a_failed_task_adds_its_reason_and_a_second_task_continues_the_document(client, registry):
    with agent(Worker, "note_editor", registry) as bad, agent(Dummy, "dummy", registry) as good:
        wait_for(client, client.post("/api/tasks", json={"port": bad, "text": "just words"}).json()["id"], "failed")
        wait_for(client, client.post("/api/tasks", json={"port": good, "text": "second"}).json()["id"], "completed")
    doc = client.get("/api/document").json()
    assert [(e["n"], e["kind"]) for e in doc] == [(1, "input"), (1, "failed"), (2, "input"), (2, "result")]
    assert "JSON object with the fields: id, text" in doc[1]["text"]


def test_a_question_from_the_agent_is_answered_on_the_page(client, registry):
    with agent(Worker, "critic", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "suggest which database to pick"}).json()["id"]
        asking = wait_for(client, run_id, "asking")
        assert "constraints" in asking["question"]
        assert client.post(f"/api/tasks/{run_id}/answer", json={"text": "it must be free"}).status_code == 200
        done = wait_for(client, run_id, "completed")
    assert "it must be free" in done["result"] and done["question"] is None


def test_a_task_that_fails_shows_why(client, registry):
    with agent(Worker, "note_editor", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "just words"}).json()["id"]
        run = wait_for(client, run_id, "failed")
    assert "JSON object with the fields: id, text" in run["result"]


def test_an_agent_that_is_no_longer_running_gives_a_failed_run(client, registry):
    register(registry, free_port())                                                  # registered, but nothing listens
    port = int(next(registry.glob("*.json")).stem)
    run_id = client.post("/api/tasks", json={"port": port, "text": "anyone there?"}).json()["id"]
    assert wait_for(client, run_id, "failed")["result"]
