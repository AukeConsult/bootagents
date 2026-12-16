"""Roles a skillset defines, each an overlay of a standard role: how they are stored, what travels (names, never definitions), how an
agent gets them (a top-level agent from the file, a sub-agent from its parent's stdin), what they can do when they run, and the
monitor's routes. What an overlay may set is in tests/test_properties.py."""
import asyncio, dataclasses, io, json, sqlite3
import pytest
from a2a.types import TaskState
from starlette.testclient import TestClient
import skills
from bootagents import monitor
from bootagents.sql_worker import SQLWorker
from bootagents.worker import Worker
from functions import llm, skillset as ss, sql, vault
from functions.core.loop_agent import LoopAgent
from functions.core.runnable import EMBEDDED_FLAG, free_port
from functions.core.agent import wait_for_card
from functions.core.sql_agent import SQLAgent
from functions.serve import send_task
from functions.task import Task
from test_agent import job_for, script, text, tool_results, work

LOCAL = "http://127.0.0.1:9000"
CANARY = "SECRET-4b1d9e77c2a0"


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    skills.refresh()
    vault.clear()
    yield
    vault.clear()
    skills.refresh()


def role(name="my_critic", base="critic", **more):
    return {"name": name, "role": base, "description": f"{name} of this skillset", **more}


def db_role(name="orders", **more):
    return role(name, "sql", **{"database": f"{name}.db", **more})


def skillset(*defs, **kw):
    return ss.from_dict({"name": "own", **kw, "overlays": list(defs)}, files=True)


def make_db(name: str, value: str):
    db = sql.SQLite(sql.database_path(f"{name}.db"))
    db.ensure_table("items", [{"name": "label", "type": "text", "required": True}], key=["label"])
    db.insert("items", [{"label": value}])
    return db


def rows(name: str) -> list:
    with sqlite3.connect(sql.database_path(f"{name}.db")) as c:
        return [r[0] for r in c.execute("SELECT label FROM items ORDER BY label")]


# ---------------------------------------------------------------- where they exist

def test_the_roles_exist_only_inside_the_view_and_the_task_that_set_them():
    base = skills.load()
    assert "my_critic" not in base and skills.embedded_wire() == ""
    with skills.view([role()]):
        assert skills.get("my_critic").based_on == "critic" and "my_critic" in skills.spawnable_names()
        assert "- my_critic [" in skills.catalog_text()
        assert json.loads(skills.embedded_wire()) == [role()]
    assert "my_critic" not in skills.load() and skills.load() is base                    # the cached built-in dict again


def test_two_tasks_in_one_process_do_not_see_each_others_roles():
    async def task(name, other):
        token = skills.use_embedded([role(name)])
        await asyncio.sleep(0.05)
        seen = (name in skills.load(), other in skills.load())
        skills.reset_embedded(token)
        return seen
    async def both():
        return await asyncio.gather(task("role_a", "role_b"), task("role_b", "role_a"))
    assert asyncio.run(both()) == [(True, False), (True, False)]


def test_a_child_process_adopts_the_roles_its_parent_hands_it(monkeypatch):
    monkeypatch.setattr(skills, "_adopted", {"defs": (), "skills": {}})
    skills.adopt(json.dumps([role()]))
    assert "my_critic" in skills.load()
    for bad in ("not json", "{}", json.dumps([role("writer")]), json.dumps([role(tools=["note_add"])]),
                json.dumps([{"fields": {}, "instructions": ""}])):
        with pytest.raises(ValueError):
            skills.adopt(bad)


def test_an_overlay_has_one_strict_shape():
    for bad in ("x", {}, {"name": "a"}, {"role": "critic"}, role(extra=1), role(name=["a"]), role(description="two\nlines"),
                role(max_requests="many"), role(max_requests=True), role(tools={"a": 1}), role(tools=[1]), role(params=[1]),
                role(params={"Bad Name": "x"}), role(notes="x" * 4001), role(notes="a\n=== overlay ===\nb"), role(use_when="x" * 401)):
        with pytest.raises(ValueError):
            skills.normalize_def(bad)
    with pytest.raises(ValueError, match="no longer holds a full copy"):
        skills.normalize_def({"fields": {"name": "a"}, "instructions": "x"})
    with pytest.raises(ValueError, match="at most 25 roles"):
        skills.embedded_skills([role(f"r{chr(97 + i)}") for i in range(26)])
    assert skills.normalize_def(role(tools="a, b", connection="@x", max_requests="3", notes="  \n ")) == {
        "name": "my_critic", "role": "critic", "description": "my_critic of this skillset", "connection": "@x",
        "tools": ["a", "b"], "max_requests": 3}


# ---------------------------------------------------------------- the skillset

def test_a_role_a_skillset_defines_is_allowed_by_it_and_refused_by_deny_roles():
    sk = skillset(role(), roles=["writer"])
    assert sk.allows_role("my_critic") and sk.allows_role("writer") and not sk.allows_role("critic") and not sk.is_open
    assert not skillset(role(), roles=["writer"], deny_roles=["my_critic"]).allows_role("my_critic")
    assert "defines: my_critic" in sk.summary()


def test_only_the_names_travel_and_a_message_cannot_define_a_role():
    sk = skillset(role(notes=CANARY), db_role(database="", connection="@my_db"))
    d = sk.to_dict()
    assert d["embedded_names"] == ["my_critic", "orders"] and "overlays" not in d
    assert CANARY not in sk.to_wire() and "my_db" not in sk.to_wire()
    assert ss.from_wire(sk.to_wire()).embedded_names == {"my_critic", "orders"} and ss.from_wire(sk.to_wire()).embedded == ()
    for bad in ({"name": "x", "overlays": [role()]}, {"name": "x", "skills": [role()]}):
        with pytest.raises(ValueError, match="unknown skillset field"):
            ss.from_dict(bad)
        with pytest.raises(ValueError, match="unknown skillset field"):
            ss.from_wire(json.dumps(bad))


def test_the_old_full_copies_are_refused_with_what_to_do_instead():
    with pytest.raises(ValueError, match="define overlays of standard roles"):
        ss.from_dict({"name": "x", "skills": [{"fields": {"name": "a"}, "instructions": "x"}]}, files=True)
    with pytest.raises(ValueError, match="define overlays of standard roles"):
        ss.parse("---\nname: x\n---\ntext\n=== skill ===\n---\nname: a\n---\nbody\n")


def test_the_roles_are_stored_in_both_forms_and_read_back():
    sk = skillset(role(notes="One.\n\nTwo."), db_role(table=["items"], tools=["sql_select"]),
                  role("api", "web_reader", endpoint="https://api.example.com/v1", auth_header="X-API-Key", auth_token="@my_key"),
                  text="Planner text.", roles=["critic"])
    assert ss.parse_json(ss.dump_json(sk)).embedded == sk.embedded
    md = ss.dump(sk)
    assert md.count("=== overlay ===") == 3 and md.index("Planner text.") < md.index("=== overlay ===")
    back = ss.parse(md)
    assert back.embedded == sk.embedded and back.text == "Planner text." and back.embedded_names == {"my_critic", "orders", "api"}
    assert ss.parse_any(ss.dump_json(sk)).embedded == sk.embedded
    with pytest.raises(ValueError, match="must not have a line that starts with"):
        ss.dump(ss.Skillset(name="x", text="a\n=== overlay ===\nb"))


def test_a_skillset_with_roles_is_saved_checked_and_its_snapshot_has_their_hashes():
    sk = skillset(role())
    ss.save(sk)
    assert ss.get("own").embedded == sk.embedded
    with pytest.raises(ValueError, match="the role writer of the skillset"):
        ss.save(skillset(role("writer")))
    with pytest.raises(ValueError, match="no such role to start as a sub-agent: nothing"):
        ss.save(skillset(role(), roles=["nothing"]))
    snap = ss.snapshot(sk)
    assert snap["embedded"] == {"my_critic": skills.def_hash(skills.normalize_def(role()))}
    assert snap["policy"]["embedded_names"] == ["my_critic"] and "embedded" not in ss.snapshot(ss.Skillset(name="plain"))
    assert ss.snapshot(skillset(role(notes="changed")))["embedded"]["my_critic"] != snap["embedded"]["my_critic"]


def test_the_credentials_of_the_roles_are_listed_and_their_values_stay_in_the_env_file(dotenv):
    dotenv(api_auth_token=CANARY, my_db="sqlite:///x.db")
    api = role("api", "web_reader", endpoint="https://api.example.com/v1")
    sk = skillset(api, db_role(database="", connection="@my_db"), credentials=["api_auth_token", "my_db"])
    ss.save(sk)
    status = {c["name"]: c for c in ss.credential_status(ss.get("own"))}
    assert status["api_auth_token"]["set"] and status["api_auth_token"]["roles"] == ["api"]
    assert status["my_db"]["set"] and status["my_db"]["allowed"]
    assert CANARY not in ss.get("own").to_wire() and CANARY not in ss.dump_json(ss.get("own")) and CANARY not in str(status)


def test_what_a_skillset_reaches_is_listed_for_the_person_who_imports_it():
    sk = skillset(role("api", "web_reader", endpoint="https://api.example.com/v1", auth_token="@my_key"),
                  role("other", "web_reader", endpoint="https://b.example.org/"), db_role(), role(), values={"connection": "@their_db"})
    out = ss.reaches(sk)
    assert "api (based on web_reader): calls https://api.example.com/v1; uses @my_key" in out
    assert "other (based on web_reader): calls https://b.example.org/; uses @other_auth_token" in out
    assert "orders (based on sql): works on the file orders.db" in out
    assert "my_critic (based on critic): nothing of its own" in out
    assert "every role: connection = @their_db" in out and CANARY not in json.dumps(out)


def test_what_a_task_gets_is_what_its_message_names_read_from_the_file():
    ss.save(skillset(role(), db_role()))
    named = ss.from_dict({"name": "own", "embedded_names": ["my_critic"]})
    assert [d["name"] for d in ss.embedded_defs(named)] == ["my_critic"]               # a role added since is not in the snapshot
    with pytest.raises(ValueError, match="no longer defines the role.*gone"):
        ss.embedded_defs(ss.from_dict({"name": "own", "embedded_names": ["gone"]}))
    with pytest.raises(ValueError, match="is gone"):
        ss.embedded_defs(ss.from_dict({"name": "nofile", "embedded_names": ["my_critic"]}))
    assert ss.embedded_defs(ss.from_dict({"name": "own"})) == []


def test_combining_with_the_stack_skillset_keeps_only_the_roles_the_stack_allows_too():
    mine = skillset(role(), roles=["critic"])
    assert ss.combine(mine, ss.Skillset(name="floor", max_depth=1)).allows_role("my_critic")
    assert not ss.combine(mine, ss.Skillset(name="floor", roles=frozenset({"critic"}))).allows_role("my_critic")
    assert not ss.combine(mine, ss.Skillset(name="floor", deny_roles=frozenset({"my_critic"}))).allows_role("my_critic")


def test_the_planner_and_the_spawn_check_know_the_roles_of_the_task():
    sk = skillset(role(), roles=["critic"])
    with skills.view(sk.embedded):
        assert "- my_critic [" in skills.catalog_text({"critic", "my_critic"})
        agent = LoopAgent("lead", 9300)
        job = job_for("lead")
        job.task = Task("t", "x", "lead", 0, 6, skillset=sk)
        assert agent.allowed_roles(job) == {"critic", "my_critic"}
        assert agent.refusal(job, [{"role": "my_critic", "task": "x"}]) == ""
        assert "does not allow the role(s) researcher" in agent.refusal(job, [{"role": "researcher", "task": "x"}])
    assert [t["name"] for t in [llm.spawn_tool({"my_critic"})]] == [llm.SPAWN]


# ---------------------------------------------------------------- what they can do when they run

def test_two_sql_roles_in_one_skillset_each_work_on_their_own_database():
    make_db("orders", "order-1"); make_db("stock", "stock-1")
    with skills.view([db_role("orders"), db_role("stock")]):
        for name, mine in (("orders", "order-1"), ("stock", "stock-1")):
            agent, job = SQLAgent(name, 0), job_for(name, "read")
            script_calls = [llm._call_turn("sql_select", {"table": "items"}), text("done")]
            with pytest.MonkeyPatch.context() as mp:
                script(mp, *script_calls)
                work(agent, job)
            assert mine in tool_results(job)[0]["content"] and len(json.loads(tool_results(job)[0]["content"])["rows"]) == 1


@pytest.mark.parametrize("tool, args", [("sql_insert", {"table": "items", "rows": [{"label": "new"}]}),
                                        ("sql_update", {"table": "items", "values": {"label": "new"}, "where": {"label": "order-1"}}),
                                        ("sql_ensure_table", {"table": "more", "columns": [{"name": "a", "type": "text"}]})])
def test_a_tool_the_overlay_does_not_keep_is_not_offered_and_not_run(tool, args, monkeypatch):
    make_db("orders", "order-1")
    with skills.view([db_role(tools=["sql_describe", "sql_select"])]):
        agent, job = SQLAgent("orders", 0), job_for("orders", "write")
        offered = [t["name"] for t in agent.tool_specs(job)]
        assert "sql_select" in offered and "sql_describe" in offered and tool not in offered
        script(monkeypatch, llm._call_turn(tool, args), text("done"))             # a model that asks for it all the same
        work(agent, job)
    result = tool_results(job)[0]
    assert result["is_error"] and "not one of this role's tools" in result["content"]
    assert rows("orders") == ["order-1"]


def test_the_table_an_overlay_narrows_to_is_the_only_one_it_reads(monkeypatch):
    make_db("orders", "order-1").ensure_table("private", [{"name": "a", "type": "text"}])
    with skills.view([db_role(table=["items"])]):
        agent, job = SQLAgent("orders", 0), job_for("orders", "read")
        script(monkeypatch, llm._call_turn("sql_select", {"table": "private"}), text("done"))
        work(agent, job)
    assert tool_results(job)[0]["is_error"]


# ---------------------------------------------------------------- the hand-off to a child

def test_the_roles_go_down_the_childs_stdin_after_the_credentials_and_never_on_its_command_line(monkeypatch):
    seen = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: seen.append((cmd, kw)) or object())
    monkeypatch.setattr("functions.vault.hand_over", lambda proc, creds, extra=None: seen.append(("handed", dict(creds), extra)))
    wire = json.dumps([role(notes="Only in the definition.")])
    Worker.popen("my_critic", 9401, embedded=wire)
    (cmd, kw), (_, creds, extra) = seen
    assert cmd[-2:] == [vault.FLAG, EMBEDDED_FLAG] and kw["stdin"] is not None and creds == {} and extra == wire
    assert "my_critic" in " ".join(map(str, cmd)) and "Only in the definition" not in " ".join(map(str, cmd))


def test_hand_over_writes_the_credentials_line_then_the_roles_line():
    class Pipe(io.BytesIO):
        def close(self): self.closed_with = self.getvalue()
    proc = type("P", (), {"stdin": Pipe()})()
    vault.hand_over(proc, {"a_key": "value-1234"}, extra='[{"x": 1}]')
    import time; time.sleep(0.3)
    first, second = proc.stdin.closed_with.decode().splitlines()
    assert json.loads(first) == {"a_key": "value-1234"} and json.loads(second) == [{"x": 1}]


def test_a_sub_agent_is_handed_only_the_roles_it_can_need():
    defs = [db_role("orders"), role("my_critic"), role("my_planner", "generalist")]
    with skills.view(defs):
        names = lambda r: sorted(d["name"] for d in json.loads(skills.embedded_wire(r) or "[]"))
        assert names("my_critic") == ["my_critic"] and names("orders") == ["orders"]          # a leaf role: its own definition only
        assert names("critic") == [] and skills.embedded_wire("critic") == ""                  # a catalog role: none
        assert names("my_planner") == ["my_critic", "my_planner", "orders"]                    # a loop role may start any of them
        assert len(json.loads(skills.embedded_wire())) == 3


# ---------------------------------------------------------------- real processes

def lead_run(monkeypatch, tmp_path, task, sk, timeout=120, role_name="lead"):
    monkeypatch.delenv("LLM_CORE_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    port = free_port()
    proc = Worker.popen(role_name, port)
    async def go():
        await wait_for_card(port)
        lines = []
        r = await send_task(f"http://127.0.0.1:{port}", task, on_status=lambda s, t: lines.append(t), skillset=sk)
        return r, lines
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout))
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_an_agent_starts_two_database_roles_of_a_skillset(tmp_path, monkeypatch):
    """generalist (reads the file) -> a sql process for each role, handed its own definition on its stdin."""
    make_db("orders", "order-1"); make_db("stock", "stock-1")
    sk = skillset(db_role("orders"), db_role("stock"))
    ss.save(sk)
    r, lines = lead_run(monkeypatch, tmp_path, "Read both [delegate: orders -> list the orders | stock -> list the stock]",
                        ss.from_wire(sk.to_wire()), role_name="generalist")                # what a session sends: names only
    assert r["state"] == TaskState.TASK_STATE_COMPLETED, (r, lines)
    assert any("spawning 2 sub-agent(s): orders, stock" in l for l in lines), lines
    out = "\n".join(r["artifacts"])
    assert "orders finished" in out and "stock finished" in out, out


def child_run(monkeypatch, tmp_path, name, defs, task):
    """A role's own process, started the way a parent starts it: the definitions on its stdin."""
    monkeypatch.delenv("LLM_CORE_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    port = free_port()
    with skills.view(defs):
        proc = SQLWorker.popen(name, port, embedded=skills.embedded_wire(name))
    async def go():
        await wait_for_card(port)
        return await send_task(f"http://127.0.0.1:{port}", task)
    try:
        return asyncio.run(asyncio.wait_for(go(), 120))
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_each_database_role_process_reads_its_own_database_and_runs_only_the_tools_it_keeps(tmp_path, monkeypatch):
    make_db("orders", "order-1"); make_db("stock", "stock-1")
    defs = [db_role("orders", tools=["sql_select"]), db_role("stock", tools=["sql_select"])]
    read = 'List them [use: sql_select {"table": "items"}]'
    for name, mine, theirs in (("orders", "order-1", "stock-1"), ("stock", "stock-1", "order-1")):
        r = child_run(monkeypatch, tmp_path, name, defs, read)
        out = r["text"] + "".join(r["artifacts"])
        assert r["state"] == TaskState.TASK_STATE_COMPLETED and mine in out and theirs not in out, r
    write = 'Change it [use: sql_update {"table": "items", "values": {"label": "x"}, "where": {"label": "stock-1"}}]'
    child_run(monkeypatch, tmp_path, "stock", defs, write)
    assert rows("stock") == ["stock-1"] and rows("orders") == ["order-1"]


def test_a_task_under_a_skillset_whose_file_lost_the_role_fails_instead_of_running(tmp_path, monkeypatch):
    ss.save(ss.Skillset(name="own"))
    r, lines = lead_run(monkeypatch, tmp_path, "Count it [delegate: my_critic -> One two]",
                        ss.from_dict({"name": "own", "embedded_names": ["my_critic"]}))
    assert r["state"] == TaskState.TASK_STATE_FAILED and "no longer defines the role(s) my_critic" in r["text"]


# ---------------------------------------------------------------- the monitor

@pytest.fixture
def client():
    return TestClient(monitor.app, base_url=LOCAL)


def test_the_page_saves_reads_previews_and_imports_a_skillset_with_roles(client):
    api = role("api", "web_reader", endpoint="https://api.example.com/v1")
    body = {"name": "own", "roles": ["critic"], "overlays": [role(), api]}
    r = client.post("/api/skillsets", json=body)
    assert r.status_code == 200, r.text
    got = client.get("/api/skillsets/own").json()
    assert got["embedded_names"] == ["api", "my_critic"] and got["overlays"] == [role(), api] and got["roles"] == ["critic"]
    assert '"overlays"' in got["json"] and "=== overlay ===" in got["md"]
    pre = client.post("/api/skillset-preview", json={**body, "embedded_names": ["stale"]}).json()
    assert pre["problems"] == [] and '"my_critic"' in pre["json"] and "stale" not in pre["json"]
    bad = client.post("/api/skillset-preview", json={**body, "overlays": [role("writer")]}).json()
    assert any("the role writer of the skillset" in p for p in bad["problems"])
    assert client.post("/api/skillsets", json={**body, "overlays": [role("writer")]}).status_code == 400
    imp = client.post("/api/skillset-import", json={"text": got["md"]}).json()
    assert imp["skillset"]["overlays"] == [role(), api] and imp["problems"] == []
    assert any("calls https://api.example.com/v1" in line and "@api_auth_token" in line for line in imp["reaches"])


def test_the_form_is_told_what_a_role_based_on_each_standard_role_may_set(client):
    found = {r["name"]: [p["name"] for p in r["settable"]] for r in client.get("/api/skillset-options").json()["roles"]}
    assert "endpoint" in found["web_reader"] and "auth_token" in found["web_reader"] and "endpoint" not in found["sql"]
    assert "database" in found["sql"] and "connection" in found["sql"] and "database" not in found["critic"]
    assert all("kind" not in v and "runnable" not in v for v in found.values())


def test_a_document_with_roles_is_listed_downloaded_and_exported(client):
    ss.save(skillset(role()))
    assert "defines: my_critic" in [x for x in client.get("/api/skillsets").json() if x["name"] == "own"][0]["summary"]
    assert '"overlays"' in client.get("/api/skillsets/own/json").text and "=== overlay ===" in client.get("/api/skillsets/own/md").text
    assert '"overlays"' in client.get("/api/skillset-export").text


def test_a_session_under_the_skillset_sends_the_names_and_the_snapshot_keeps_the_hashes():
    from functions.session import Session
    ss.save(skillset(role()))
    s = Session(); s.new("s1", "own")
    snap = s.settings["skillset"]
    assert snap["embedded"] == {"my_critic": skills.def_hash(skills.normalize_def(role()))}
    assert snap["policy"]["embedded_names"] == ["my_critic"]
    assert s.rules().embedded_names == {"my_critic"} and s.rules().embedded == ()
