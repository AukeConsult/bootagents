"""Tests for the monitor web page's API: the local-only guards, and sending tasks to real agent processes."""
import asyncio, contextlib, json, time
import pytest
from starlette.testclient import TestClient
from bootagents import monitor
from bootagents.context import Context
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
    monkeypatch.setattr(monitor, "MISSING", {})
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

def test_an_agent_that_does_not_answer_is_shown_as_down_but_its_entry_is_kept(client, registry):
    """One missed answer (a busy agent) must not remove a healthy agent: it never registers itself again."""
    register(registry, free_port())                                                  # registered, but nothing listens
    port = int(next(registry.glob("*.json")).stem)
    for _ in range(2):
        assert [(i["port"], i["up"]) for i in client.get("/api").json()] == [(port, False)]
    assert (registry / f"{port}.json").exists() and port in monitor.MISSING


def test_a_silent_agent_is_removed_only_after_the_grace_period(client, registry):
    register(registry, free_port())
    port = int(next(registry.glob("*.json")).stem)
    client.get("/api")
    monitor.MISSING[port] -= monitor.GRACE + 1                                       # silent for longer than the grace period
    assert client.get("/api").json()[0]["up"] is False                               # still reported down this time
    assert not (registry / f"{port}.json").exists() and port not in monitor.MISSING  # but the stale entry is gone
    assert client.get("/api").json() == []


def test_an_agent_that_answers_again_is_forgiven(client, registry):
    with agent(Dummy, "dummy", registry) as port:
        monitor.MISSING[port] = time.time() - monitor.GRACE - 5                      # it had been silent for a long time
        item = client.get("/api").json()[0]
        assert item["up"] is True and port not in monitor.MISSING and (registry / f"{port}.json").exists()


def wait_until(check, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = check()
        if value: return value
        time.sleep(0.2)
    pytest.fail("the condition never became true")


def test_the_context_agent_writes_a_summary_after_each_step_of_a_task(client, registry, monkeypatch):
    monkeypatch.setattr(monitor, "RUNS", Runs(summarizer=monitor.summarize))
    with agent(Dummy, "dummy", registry) as port, agent(Context, "context", registry):
        run_id = client.post("/api/tasks", json={"port": port, "text": "hello context"}).json()["id"]
        wait_for(client, run_id, "completed")
        contexts = wait_until(lambda: (lambda c: c if len(c) == 2 else None)(
            [s for s in client.get("/api/document").json()["steps"] if s["type"] == "context"]))
    assert [(c["task_id"], c["role"], c["after"]) for c in contexts] == [(run_id, "context", "input"), (run_id, "context", "result")]
    assert contexts[0]["text"] == "Goal: hello context. Latest: the task was sent to the dummy agent"
    assert contexts[1]["text"].startswith("Goal: hello context. Latest: the run completed with this result: {")
    assert "### Context after input" in client.get("/api/document.md").text


def test_without_a_context_agent_there_are_no_summaries_and_nothing_breaks(client, registry, monkeypatch):
    monkeypatch.setattr(monitor, "RUNS", Runs(summarizer=monitor.summarize))
    assert asyncio.run(monitor.summarize("Goal: x")) is None and monitor.context_agent() is None
    with agent(Dummy, "dummy", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "hello"}).json()["id"]
        wait_for(client, run_id, "completed")
        time.sleep(0.5)
    assert [s["type"] for s in client.get("/api/document").json()["steps"]] == ["input", "log", "result"]


def test_only_a_running_top_level_context_agent_is_used(registry):
    register(registry, 9501, role="context", parent_port=9300, kind="llm")                  # a sub-agent with that role
    assert monitor.context_agent() is None
    register(registry, 9502, role="context", kind="llm")
    assert monitor.context_agent()["port"] == 9502


def test_the_page_shows_context_blocks_and_whether_the_context_agent_runs(client):
    page = client.get("/").text
    assert "id=dctx" in page and "ctxBlock" in page and "context summaries: on" in page and "context summaries: off" in page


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
    assert "<h1>Document</h1>" in page and "api/document.md" in page and "api/document.json" in page
    assert "id=dname" in page and "id=dnew" in page and "api/document/name" in page and "api/document/new" in page


def test_the_document_starts_empty_and_unsaved(client):
    doc = client.get("/api/document").json()
    assert doc["steps"] == [] and doc["name"].startswith("document-20") and doc["file"] is None and doc["error"] is None
    md = client.get("/api/document.md")
    assert md.status_code == 200 and md.text == f"# {doc['name']}\n" and md.headers["content-type"].startswith("text/markdown")
    js = client.get("/api/document.json")
    assert js.status_code == 200 and js.headers["content-type"].startswith("application/json")
    assert js.json() == {"name": doc["name"], "steps": []}
    assert f"filename*=UTF-8''{doc['name']}.json" in js.headers["content-disposition"]


def test_the_document_endpoints_are_local_only_and_changes_must_be_json(registry):
    with TestClient(monitor.app, base_url="http://evil.example:9000") as c:
        assert c.get("/api/document").status_code == 403 and c.get("/api/document.md").status_code == 403
        assert c.get("/api/document.json").status_code == 403
        assert c.post("/api/document/new", json={}).status_code == 403
        assert c.post("/api/document/name", json={"name": "x"}).status_code == 403
    with TestClient(monitor.app, base_url=LOCAL) as c:
        monitor.RUNS.document.start("keep", "lead", "keep me")
        before = c.get("/api/document").json()["name"]
        for path, body in (("/api/document/new", {}), ("/api/document/name", {"name": "changed"})):
            assert c.post(path, content=json.dumps(body), headers={"Content-Type": "text/plain"}).status_code == 415
            assert c.post(path, json=body, headers={"Origin": "http://evil.example"}).status_code == 403
        doc = c.get("/api/document").json()
        assert doc["name"] == before and len(doc["steps"]) == 2                  # none of the refused requests changed it


def test_a_new_document_can_be_started_with_or_without_a_name(client, tmp_path):
    monitor.RUNS.document.store = tmp_path / "area"                              # a saved name is never given out twice
    monitor.RUNS.document.start("t", "lead", "q")
    first = client.get("/api/document").json()["name"]
    r = client.post("/api/document/new", json={})
    assert r.status_code == 200 and r.json()["name"] != first
    assert client.get("/api/document").json()["steps"] == []
    assert client.post("/api/document/new", json={"name": "Weekly review"}).json() == {"name": "Weekly review"}
    assert client.post("/api/document/new", json={"name": "   "}).json()["name"].startswith("document-20")   # blank: automatic
    assert client.post("/api/document/new", content="not json", headers=JSON).status_code == 200         # no body is fine


def test_the_document_can_be_renamed_and_bad_or_used_names_are_refused(client, tmp_path):
    monitor.RUNS.document.store = tmp_path / "area"
    monitor.RUNS.document.start("t", "lead", "q")
    old = client.get("/api/document").json()
    assert old["file"] is not None
    assert client.post("/api/document/name", json={"name": "Final plan"}).json() == {"name": "Final plan"}
    doc = client.get("/api/document").json()
    assert doc["name"] == "Final plan" and doc["file"].endswith("Final plan.json")
    assert [p.name for p in (tmp_path / "area").iterdir()] == ["Final plan.json"]
    for bad in ("../escape", "a/b", "", "con", "x" * 81):
        r = client.post("/api/document/name", json={"name": bad})
        assert r.status_code == 400 and "error" in r.json()
    assert client.post("/api/document/name", json={"nope": 1}).status_code == 400
    assert client.post("/api/document/name", json={"name": 5}).status_code == 400
    (tmp_path / "area" / "other.json").write_text("{}")
    r = client.post("/api/document/name", json={"name": "other"})
    assert r.status_code == 409 and "already exists" in r.json()["error"]
    assert r.json() and client.get("/api/document").json()["name"] == "Final plan"
    assert client.post("/api/document/new", json={"name": "other"}).status_code == 409


def test_the_download_names_follow_the_document_name_even_outside_ascii(client):
    client.post("/api/document/new", json={"name": "møte 日本"})
    r = client.get("/api/document.md")
    assert "filename*=UTF-8''m%C3%B8te%20%E6%97%A5%E6%9C%AC.md" in r.headers["content-disposition"]


def test_a_task_sent_from_the_page_runs_on_a_real_agent(client, registry):
    with agent(Dummy, "dummy", registry) as port:
        r = client.post("/api/tasks", json={"port": port, "text": "hello page"})
        assert r.status_code == 201
        run = wait_for(client, r.json()["id"], "completed")
    assert json.loads(run["result"]) == {"echo": "hello page", "length": 10}
    assert run["role"] == "dummy" and run["text"] == "hello page"
    assert any("[dummy] running handlers.dummy:dummy_echo" in line for line in run["logs"])


def test_a_task_becomes_input_log_and_result_steps_with_its_id_and_is_saved(client, registry, tmp_path):
    monitor.RUNS.document.store = tmp_path / "area"
    with agent(Dummy, "dummy", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "hello document"}).json()["id"]
        wait_for(client, run_id, "completed")
    doc = client.get("/api/document").json()
    assert [(s["type"], s["task_id"], s["role"]) for s in doc["steps"]] == [
        ("input", run_id, "dummy"), ("log", run_id, "dummy"), ("result", run_id, "dummy")]
    input_, log, result = doc["steps"]
    assert input_["text"] == "hello document"
    assert any(l["kind"] == "log" and "[dummy] running handlers.dummy:dummy_echo" in l["text"] for l in log["lines"])
    assert result["ok"] is True and json.loads(result["text"]) == {"echo": "hello document", "length": 14}
    assert result["agent_task_id"] and result["agent_task_id"] != run_id           # the agent's own id is kept beside ours
    saved = json.loads(open(doc["file"], encoding="utf-8").read())                  # the same document is on disk, by name
    assert doc["file"] == str(tmp_path / "area" / f"{doc['name']}.json") and saved == {"name": doc["name"], "steps": doc["steps"]}
    md = client.get("/api/document.md").text
    assert f"## Task {run_id} → dummy\n\n### Input\n\n> hello document\n\n### Log" in md and "### Result" in md
    assert md.index("### Input") < md.index("### Log") < md.index("### Result")


def test_a_failed_task_is_a_result_that_is_not_ok_and_a_second_task_is_a_new_group(client, registry):
    with agent(Worker, "note_editor", registry) as bad, agent(Dummy, "dummy", registry) as good:
        first = client.post("/api/tasks", json={"port": bad, "text": "just words"}).json()["id"]
        wait_for(client, first, "failed")
        second = client.post("/api/tasks", json={"port": good, "text": "second"}).json()["id"]
        wait_for(client, second, "completed")
    steps = client.get("/api/document").json()["steps"]
    assert [(s["type"], s["task_id"]) for s in steps] == [("input", first), ("log", first), ("result", first),
                                                          ("input", second), ("log", second), ("result", second)]
    assert steps[2]["ok"] is False and "JSON object with the fields: id, text" in steps[2]["text"] and steps[5]["ok"] is True


def test_a_question_and_the_human_answer_are_in_the_documents_log(client, registry):
    with agent(Worker, "critic", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "suggest which database to pick"}).json()["id"]
        wait_for(client, run_id, "asking")
        log = next(s for s in client.get("/api/document").json()["steps"] if s["type"] == "log")
        assert log["lines"][-1]["kind"] == "question" and "constraints" in log["lines"][-1]["text"]
        client.post(f"/api/tasks/{run_id}/answer", json={"text": "it must be free"})
        wait_for(client, run_id, "completed")
    steps = client.get("/api/document").json()["steps"]
    lines = next(s for s in steps if s["type"] == "log")["lines"]
    question = next(l["text"] for l in lines if l["kind"] == "question")
    assert [l["text"] for l in lines].count(question) == 1                          # shown once, not as a log line and again as the question
    feedback = [(l["kind"], l["text"]) for l in lines if l["kind"] != "log"]
    assert [k for k, _ in feedback] == ["question", "answer"] and feedback[1][1] == "it must be free"
    assert lines.index(next(l for l in lines if l["kind"] == "answer")) > lines.index(next(l for l in lines if l["kind"] == "question"))
    assert "it must be free" in steps[-1]["text"]


def test_a_new_document_while_a_task_runs_leaves_the_result_in_the_old_one(client, registry, tmp_path):
    monitor.RUNS.document.store = tmp_path / "area"
    with agent(Worker, "critic", registry) as port:
        run_id = client.post("/api/tasks", json={"port": port, "text": "suggest which database to pick"}).json()["id"]
        wait_for(client, run_id, "asking")
        old_name = client.get("/api/document").json()["name"]
        assert client.post("/api/document/new", json={"name": "next"}).status_code == 200
        client.post(f"/api/tasks/{run_id}/answer", json={"text": "free"})
        wait_for(client, run_id, "completed")
    assert client.get("/api/document").json()["steps"] == []                        # the finished task is not in the new document
    saved = json.loads((tmp_path / "area" / f"{old_name}.json").read_text(encoding="utf-8"))
    assert [s["type"] for s in saved["steps"]] == ["input", "log"]                  # and the old file is as it was when we left it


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
