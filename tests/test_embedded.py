"""Roles a skillset defines (embedded): the rules they must keep, how they are stored, what travels (names, never definitions), how an
agent gets them (a top-level agent from the file, a sub-agent from its parent's stdin) and the monitor's routes."""
import asyncio, io, json
import pytest
from a2a.types import TaskState
from starlette.testclient import TestClient
import skills
from bootagents import monitor
from bootagents.worker import Worker
from functions import llm, skillset as ss, vault
from functions.core.loop_agent import LoopAgent
from functions.core.runnable import EMBEDDED_FLAG, Runnable, free_port
from functions.core.agent import wait_for_card
from functions.serve import send_task
from functions.task import SKILLSET_KEY, Task, skillset_of, with_skillset
from test_agent import job_for

LOCAL = "http://127.0.0.1:9000"


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    skills.refresh()


def role(name="my_counter", copy_of="word_counter", **changes):
    """An embedded role: a copy of a catalog role under a new name (what the page's embed button makes)."""
    t = skills.template(copy_of)
    fields = {k: v for k, v in t["fields"].items() if v not in ("", None)}
    fields.pop("spawnable", None)
    return {"fields": {**fields, "name": name, **changes}, "instructions": t["instructions"]}


def skillset(*defs, **kw):
    return ss.from_dict({"name": "own", **kw, "skills": list(defs)}, files=True)


# ---------------------------------------------------------------- what a role may be

def test_an_embedded_role_is_checked_like_a_user_skill():
    found = skills.embedded_skills([role(), role("my_sql", "sql")])
    assert set(found) == {"my_counter", "my_sql"} and found["my_sql"].kind == "sql" and found["my_counter"].kind == "plain"


@pytest.mark.parametrize("change, message", [
    ({"name": "critic"}, "built-in role and cannot be replaced"),
    ({"name": "My Role"}, "a name is lowercase letters"),
    ({"name": "counter_2"}, "a name is lowercase letters"),
    ({"runnable": "os:system"}, "runnable must be one that a built-in role uses"),
    ({"handler": "os:system"}, "handler must be a function of the handlers package"),
    ({"handler": "handlers.text:nothing_here"}, "not a function registered"),
    ({"description": ""}, "missing"),
])
def test_an_embedded_role_cannot_bring_code_or_take_a_name(change, message):
    with pytest.raises(ValueError, match=message):
        skills.embedded_skills([role(**change)])


def test_an_embedded_role_cannot_take_the_name_of_a_user_skill_or_of_another_embedded_role():
    skills.save_user({**role()["fields"], "name": "mine"}, "Count words.")
    with pytest.raises(ValueError, match="mine.*built-in role and cannot be replaced"):
        skills.embedded_skills([role("mine")])
    with pytest.raises(ValueError, match="defined twice"):
        skills.embedded_skills([role(), role()])


def test_an_embedded_repeat_role_may_use_the_roles_of_the_skillset_and_the_catalog():
    rep = {"fields": {"name": "loop_it", "kind": "repeat", "runnable": "bootagents.worker:Worker", "worker": "my_counter", "check": "json_check",
                      "description": "d", "use_when": "u", "avoid_when": "a", "asks_user": "never", "input": "i", "output": "o"}, "instructions": "Repeat."}
    assert "loop_it" in skills.embedded_skills([role(), rep])
    with pytest.raises(ValueError, match="'my_counter' must be a role of the catalog"):
        skills.embedded_skills([rep])


def test_the_shape_and_size_of_a_role_are_limited():
    for bad in ("x", {"fields": {}}, {"fields": [], "instructions": ""}, {"fields": {"nope": "x"}, "instructions": ""},
                {"fields": {"name": ["a", 1]}, "instructions": ""}, {"fields": {"name": "a"}, "instructions": "x", "extra": 1}):
        with pytest.raises(ValueError):
            skills.normalize_def(bad)
    with pytest.raises(ValueError, match="at most 8000 characters"):
        skills.normalize_def({**role(), "instructions": "x" * 8001})
    with pytest.raises(ValueError, match="at most 10 roles"):
        skills.embedded_skills([role(f"r{chr(97 + i)}") for i in range(11)])


# ---------------------------------------------------------------- where they exist

def test_the_roles_exist_only_inside_the_view_and_the_task_that_set_them():
    base = skills.load()
    assert "my_counter" not in base and skills.embedded_wire() == ""
    with skills.view([role()]):
        assert "my_counter" in skills.load() and skills.get("my_counter").handler == "handlers.text:word_stats"
        assert "my_counter" in skills.spawnable_names() and "- my_counter [" in skills.catalog_text()
        assert json.loads(skills.embedded_wire())[0]["fields"]["name"] == "my_counter"
    assert "my_counter" not in skills.load() and skills.load() is base                   # the cached built-in dict again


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
    wire = json.dumps([role()])
    skills.adopt(wire)
    assert "my_counter" in skills.load() and skills.embedded_wire() == json.dumps(skills.embedded_defs(), separators=(",", ":"), ensure_ascii=False)
    for bad in ("not json", "{}", json.dumps([role("critic")])):
        with pytest.raises(ValueError):
            skills.adopt(bad)


# ---------------------------------------------------------------- the skillset

def test_a_role_a_skillset_defines_is_allowed_by_it_and_refused_by_deny_roles():
    sk = skillset(role(), roles=["critic"])
    assert sk.allows_role("my_counter") and sk.allows_role("critic") and not sk.allows_role("researcher") and not sk.is_open
    assert not skillset(role(), roles=["critic"], deny_roles=["my_counter"]).allows_role("my_counter")
    assert "defines: my_counter" in sk.summary()


def test_only_the_names_travel_and_a_message_cannot_define_a_role():
    sk = skillset(role())
    d = sk.to_dict()
    assert d["embedded_names"] == ["my_counter"] and "skills" not in d and "instructions" not in sk.to_wire()
    assert ss.from_wire(sk.to_wire()).embedded_names == {"my_counter"} and ss.from_wire(sk.to_wire()).embedded == ()
    with pytest.raises(ValueError, match="unknown skillset field 'skills'"):
        ss.from_dict({"name": "x", "skills": [role()]})
    with pytest.raises(ValueError, match="unknown skillset field 'skills'"):
        ss.from_wire(json.dumps({"name": "x", "skills": [role()]}))


def test_the_roles_are_stored_in_both_forms_and_read_back():
    sk = skillset(role(), role("my_sql", "sql", database="own.db"), text="Planner text.", roles=["critic"])
    assert ss.parse_json(ss.dump_json(sk)).embedded == sk.embedded
    md = ss.dump(sk)
    assert "=== skill ===" in md and md.index("Planner text.") < md.index("=== skill ===")
    back = ss.parse(md)
    assert back.embedded == sk.embedded and back.text == "Planner text." and back.embedded_names == {"my_counter", "my_sql"}
    assert ss.parse_any(ss.dump_json(sk, mask=True)).embedded == sk.embedded               # the shown copy has the roles (names of credentials only)
    with pytest.raises(ValueError, match="must not have a line that starts with"):
        ss.dump(ss.Skillset(name="x", text="a\n=== skill ===\nb"))


def test_a_skillset_with_roles_is_saved_checked_and_its_snapshot_has_their_hashes():
    sk = skillset(role())
    ss.save(sk)
    assert ss.get("own").embedded == sk.embedded
    with pytest.raises(ValueError, match="the role critic of the skillset"):
        ss.save(skillset(role("critic")))
    with pytest.raises(ValueError, match="no such role to start as a sub-agent: nothing"):
        ss.save(skillset(role(), roles=["nothing"]))
    snap = ss.snapshot(sk)
    assert snap["embedded"] == {"my_counter": skills.def_hash(role())} and snap["policy"]["embedded_names"] == ["my_counter"]
    assert "embedded" not in ss.snapshot(ss.Skillset(name="plain"))
    edited = ss.snapshot(skillset(role(description="changed")))
    assert edited["embedded"]["my_counter"] != snap["embedded"]["my_counter"]


def test_what_a_task_gets_is_what_its_message_names_read_from_the_file():
    ss.save(skillset(role(), role("my_sql", "sql")))
    named = ss.from_dict({"name": "own", "embedded_names": ["my_counter"]})
    assert [d["fields"]["name"] for d in ss.embedded_defs(named)] == ["my_counter"]            # a role added since is not in the snapshot
    with pytest.raises(ValueError, match="no longer defines the role.*gone"):
        ss.embedded_defs(ss.from_dict({"name": "own", "embedded_names": ["gone"]}))
    with pytest.raises(ValueError, match="is gone"):
        ss.embedded_defs(ss.from_dict({"name": "nofile", "embedded_names": ["my_counter"]}))
    assert ss.embedded_defs(ss.from_dict({"name": "own"})) == []


def test_combining_with_the_stack_skillset_keeps_only_the_roles_the_stack_allows_too():
    mine = skillset(role(), roles=["critic"])
    assert ss.combine(mine, ss.Skillset(name="floor", max_depth=1)).allows_role("my_counter")
    assert not ss.combine(mine, ss.Skillset(name="floor", roles=frozenset({"critic"}))).allows_role("my_counter")   # the stack's list does not name it
    assert not ss.combine(mine, ss.Skillset(name="floor", deny_roles=frozenset({"my_counter"}))).allows_role("my_counter")


def test_the_planner_and_the_spawn_check_know_the_roles_of_the_task():
    sk = skillset(role(), roles=["critic"])
    with skills.view(sk.embedded):
        assert "- my_counter [" in skills.catalog_text({"critic", "my_counter"})
        agent = LoopAgent("lead", 9300)
        job = job_for("lead")
        job.task = Task("t", "x", "lead", 0, 6, skillset=sk)
        assert agent.allowed_roles(job) == {"critic", "my_counter"}
        assert agent.refusal(job, [{"role": "my_counter", "task": "x"}]) == ""
        assert "does not allow the role(s) researcher" in agent.refusal(job, [{"role": "researcher", "task": "x"}])
    assert [t["name"] for t in [llm.spawn_tool({"my_counter"})]] == [llm.SPAWN]


# ---------------------------------------------------------------- the hand-off to a child

def test_the_roles_go_down_the_childs_stdin_after_the_credentials_and_never_on_its_command_line(monkeypatch):
    seen = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: seen.append((cmd, kw)) or object())
    monkeypatch.setattr("functions.vault.hand_over", lambda proc, creds, extra=None: seen.append(("handed", dict(creds), extra)))
    wire = json.dumps([role()])
    Worker.popen("my_counter", 9401, embedded=wire)
    (cmd, kw), (_, creds, extra) = seen
    assert cmd[-2:] == [vault.FLAG, EMBEDDED_FLAG] and kw["stdin"] is not None and creds == {} and extra == wire
    assert "my_counter" in " ".join(map(str, cmd)) and "word_stats" not in " ".join(map(str, cmd))     # only the role's name is on the command line


def test_hand_over_writes_the_credentials_line_then_the_roles_line():
    class Pipe(io.BytesIO):
        def close(self): self.closed_with = self.getvalue()
    proc = type("P", (), {"stdin": Pipe()})()
    vault.hand_over(proc, {"a_key": "value-1234"}, extra='[{"x": 1}]')
    import time; time.sleep(0.3)
    first, second = proc.stdin.closed_with.decode().splitlines()
    assert json.loads(first) == {"a_key": "value-1234"} and json.loads(second) == [{"x": 1}]


# ---------------------------------------------------------------- real processes

def lead_run(monkeypatch, tmp_path, task, sk, timeout=120):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    port = free_port()
    proc = Worker.popen("lead", port)
    async def go():
        await wait_for_card(port)
        lines = []
        r = await send_task(f"http://127.0.0.1:{port}", task, on_status=lambda s, t: lines.append(t), skillset=sk)
        return r, lines
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout))
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_a_sub_agent_starts_a_role_the_skillset_defines_and_that_child_runs_it(tmp_path, monkeypatch):
    """lead (reads the file) -> a worker (handed the roles on its stdin) -> my_counter (handed them by that worker)."""
    sk = skillset(role())
    ss.save(sk)
    r, lines = lead_run(monkeypatch, tmp_path, "Review the draft and then count it [delegate: my_counter -> One two three. Four five!]",
                        ss.from_wire(sk.to_wire()))                      # what a session sends: names only
    assert r["state"] == TaskState.TASK_STATE_COMPLETED, (r, lines)
    assert '"words": 5' in "\n".join(r["artifacts"])
    assert any("spawning 1 sub-agent(s): my_counter" in l for l in lines), lines
    assert any(l.startswith("    [my_counter] running handlers.text:word_stats") for l in lines), lines


def test_a_task_under_a_skillset_whose_file_lost_the_role_fails_instead_of_running(tmp_path, monkeypatch):
    ss.save(ss.Skillset(name="own"))                                   # the file no longer defines my_counter
    r, lines = lead_run(monkeypatch, tmp_path, "Count it [delegate: my_counter -> One two]", ss.from_dict({"name": "own", "embedded_names": ["my_counter"]}))
    assert r["state"] == TaskState.TASK_STATE_FAILED and "no longer defines the role(s) my_counter" in r["text"]


# ---------------------------------------------------------------- the monitor

@pytest.fixture
def client():
    return TestClient(monitor.app, base_url=LOCAL)


def test_the_page_saves_reads_and_previews_a_skillset_with_roles(client):
    body = {"name": "own", "roles": ["critic"], "skills": [role()]}
    r = client.post("/api/skillsets", json=body)
    assert r.status_code == 200, r.text
    got = client.get("/api/skillsets/own").json()
    assert got["embedded_names"] == ["my_counter"] and got["skills"] == [role()] and got["roles"] == ["critic"]
    assert '"skills"' in got["json"] and "=== skill ===" in got["md"]
    pre = client.post("/api/skillset-preview", json={**body, "embedded_names": ["stale"]}).json()
    assert pre["problems"] == [] and '"my_counter"' in pre["json"] and "stale" not in pre["json"]
    bad = client.post("/api/skillset-preview", json={**body, "skills": [role("critic")]}).json()
    assert any("the role critic of the skillset" in p for p in bad["problems"])
    assert client.post("/api/skillsets", json={**body, "skills": [role("critic")]}).status_code == 400
    imp = client.post("/api/skillset-import", json={"text": got["md"]}).json()
    assert imp["skillset"]["skills"] == [role()] and imp["problems"] == []


def test_a_document_with_roles_is_listed_downloaded_and_exported(client):
    ss.save(skillset(role()))
    assert "defines: my_counter" in [x for x in client.get("/api/skillsets").json() if x["name"] == "own"][0]["summary"]
    assert '"skills"' in client.get("/api/skillsets/own/json").text and "=== skill ===" in client.get("/api/skillsets/own/md").text
    assert '"skills"' in client.get("/api/skillset-export").text


def test_a_session_under_the_skillset_sends_the_names_and_the_snapshot_keeps_the_hashes(tmp_path):
    from functions.session import Session
    ss.save(skillset(role()))
    s = Session(); s.new("s1", "own")
    snap = s.settings["skillset"]
    assert snap["embedded"] == {"my_counter": skills.def_hash(role())} and snap["policy"]["embedded_names"] == ["my_counter"]
    assert s.rules().embedded_names == {"my_counter"} and s.rules().embedded == ()


def test_a_sub_agent_is_handed_only_the_embedded_roles_it_can_need():
    sql_role, counter, loop = role("sub_sql", copy_of="sql"), role("my_counter"), role("my_planner", copy_of="generalist")
    defs = [sql_role, counter, loop]
    with skills.view(defs):
        names = lambda r: sorted(d["fields"]["name"] for d in json.loads(skills.embedded_wire(r) or "[]"))
        assert names("my_counter") == ["my_counter"] and names("sub_sql") == ["sub_sql"]      # a leaf role: its own definition only
        assert names("critic") == []                                                         # a catalog role: none, so no second line at all
        assert skills.embedded_wire("critic") == ""
        assert names("my_planner") == ["my_counter", "my_planner", "sub_sql"]                # a loop role may start any role of the set
        assert len(json.loads(skills.embedded_wire())) == 3                                  # (no role: everything, as before)
