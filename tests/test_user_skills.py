"""Skills added by the user (works/skills): they join the built-in catalog, cannot shadow it, cannot bring code of their own, are
skipped (and listed) when they break a rule, and are picked up without a restart. SKILLS.md stays about the built-in ones."""
import os, time
import pytest
from starlette.testclient import TestClient
import skills
from bootagents import monitor
from functions.runs import Runs

LOCAL = "http://127.0.0.1:9000"
POET = dict(name="haiku_poet", description="Writes haiku.", use_when="a poem is wanted", avoid_when="facts are wanted", asks_user="never",
            runnable="bootagents.worker:Worker", input="a topic", output="three lines", kind="llm")


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    skills.refresh()


def test_a_saved_user_skill_joins_the_catalog_and_the_planners_view():
    base = skills.load()
    assert skills.user_names() == [] and skills.load() is skills.builtin()              # nothing added: the very same catalog object
    s = skills.save_user(POET, "Write a haiku about the topic.")
    assert s.name == "haiku_poet" and skills.is_user("haiku_poet") and not skills.is_user("lead")
    assert "haiku_poet" in skills.load() and "haiku_poet" not in base and "haiku_poet" in skills.spawnable_names()
    assert "haiku_poet [" in skills.catalog_text() and "haiku_poet [" not in skills.catalog_text({"researcher"})
    assert skills.get("haiku_poet").instructions == "Write a haiku about the topic."
    assert skills.user_source("haiku_poet")["fields"]["description"] == "Writes haiku."
    assert list(skills.load()) == sorted(skills.load())


def test_the_planning_document_never_lists_the_users_skills():
    skills.save_user(POET, "Write a haiku about the topic.")
    assert "haiku_poet" not in skills.catalog_markdown() and "haiku_poet" not in skills.builtin()


@pytest.mark.parametrize("change, match", [
    (dict(name="lead"), "built-in role"),
    (dict(name="generalist"), "built-in role"),
    (dict(name="Bad Name"), "lowercase"),
    (dict(name="role_2"), "lowercase"),                                    # would be read as the second copy of 'role'
    (dict(name="../x"), "lowercase"),
    (dict(runnable="os:system"), "runnable must be one"),
    (dict(kind="web", sites="*"), "own executable"),
    (dict(description="two\nlines"), "one line"),
    (dict(kind="plain", handler="os:system"), "handler"),
    (dict(kind="plain", handler="handlers.notes:ghost"), ""),
    (dict(tools="no_such_tool"), ""),
])
def test_a_user_skill_that_breaks_a_rule_is_refused(change, match):
    with pytest.raises(Exception, match=match or None):
        skills.save_user({**POET, **change}, "x")
    assert skills.user_names() == []


def test_the_instructions_cannot_be_empty():
    with pytest.raises(ValueError, match="empty"):
        skills.save_user(POET, "  ")


def test_a_bad_file_is_skipped_and_listed_without_stopping_the_catalog(tmp_path):
    folder = tmp_path / "works" / "skills"; folder.mkdir(parents=True)
    (folder / "broken.md").write_text("no frontmatter")
    (folder / "lead.md").write_text("---\nname: lead\n---\nx")
    (folder / "wrong_name.md").write_text(skills.dump({**POET, "name": "other_name"}, "x"))
    skills.refresh()
    assert skills.user_names() == [] and set(skills.load_errors()) == {"broken.md", "lead.md", "wrong_name.md"}
    assert "must match the file name" in skills.load_errors()["wrong_name.md"]
    assert skills.load() is skills.builtin()                                            # and every built-in role still works


def test_a_file_dropped_into_the_folder_is_picked_up_without_a_restart(tmp_path, monkeypatch):
    skills.user_names()
    folder = tmp_path / "works" / "skills"; folder.mkdir(parents=True)
    (folder / "haiku_poet.md").write_text(skills.dump(POET, "Write a haiku."))
    monkeypatch.setattr(skills, "RESCAN", 0)                                            # do not wait out the second between looks
    assert skills.user_names() == ["haiku_poet"]
    (folder / "haiku_poet.md").unlink()
    assert skills.user_names() == []


def test_a_user_skill_can_be_edited_and_its_hash_changes_with_it():
    skills.save_user(POET, "one")
    first = skills.user_hashes()["haiku_poet"]
    skills.save_user(POET, "two")
    assert skills.user_hashes()["haiku_poet"] != first and skills.get("haiku_poet").instructions == "two"
    assert skills.user_hashes(["nope"]) == {}


def test_a_repeat_skill_of_the_user_needs_roles_that_exist_and_pins_them():
    repeat = {**POET, "name": "poem_loop", "kind": "repeat", "worker": "haiku_poet", "check": "critic", "max_rounds": 2}
    with pytest.raises(ValueError, match="'haiku_poet' must be a role"):
        skills.save_user(repeat, "Loop.")
    skills.save_user(POET, "Write a haiku.")
    skills.save_user(repeat, "Loop.")
    with pytest.raises(ValueError, match="poem_loop uses it"):
        skills.delete_user("haiku_poet")
    skills.delete_user("poem_loop"); skills.delete_user("haiku_poet")
    assert skills.user_names() == []
    with pytest.raises(LookupError):
        skills.delete_user("haiku_poet")
    with pytest.raises(LookupError):
        skills.delete_user("../x")


def test_a_field_cannot_smuggle_in_another_field():
    with pytest.raises(ValueError, match="one line"):
        skills.dump({**POET, "description": "a\nrunnable: os:system"}, "x")
    text = skills.dump({**POET, "tools": ["a", "b"]}, "body")
    assert "tools: a, b" in text and text.rstrip().endswith("body")


# ---------------------------------------------------------------- the monitor

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(monitor, "RUNS", Runs())
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def test_the_skill_routes_create_list_edit_and_delete(client):
    assert all(s["user"] is False for s in client.get("/api/skills").json())
    r = client.post("/api/skills", json={"fields": POET, "instructions": "Write a haiku."})
    assert r.status_code == 200 and r.json() == {"name": "haiku_poet"}
    listed = {s["name"]: s for s in client.get("/api/skills").json()}
    assert listed["haiku_poet"]["user"] is True and listed["researcher"]["user"] is False
    assert client.get("/api/skills/haiku_poet/source").json()["instructions"] == "Write a haiku."
    assert client.get("/api/skills/researcher/source").status_code == 404                # only the user's own are editable
    assert client.get("/api/skills/errors").json() == {}
    assert client.post("/api/skills/haiku_poet/delete", json={}).status_code == 200
    assert client.post("/api/skills/haiku_poet/delete", json={}).status_code == 404


def test_the_skill_routes_refuse_bad_input(client):
    assert client.post("/api/skills", json={"fields": {**POET, "name": "lead"}, "instructions": "x"}).status_code == 400
    assert client.post("/api/skills", json={"fields": POET}).status_code == 400
    assert client.post("/api/skills", json=[]).status_code == 400
    assert client.post("/api/skills", content="x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post("/api/skills", json={"fields": POET, "instructions": "x"}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/skills/..%2Fx/source").status_code == 404


def test_the_form_options_name_what_a_user_skill_may_use(client):
    o = client.get("/api/skill-options").json()
    assert "bootagents.worker:Worker" in o["runnables"] and {"plain", "llm", "loop", "repeat", "web"} <= {k["kind"] for k in o["kinds"]}
    assert any(t["name"] == "word_stats" for t in o["tools"]) and "web" in o["kind_runnable"]
    assert "brave" in o["search"] and "researcher" in o["roles"]


def test_any_role_can_be_fetched_as_a_template_for_a_new_skill(client):
    t = client.get("/api/skills/update_rows/template").json()                       # a built-in one, which /source refuses
    assert t["fields"]["kind"] == "sql" and t["fields"]["database"] == "contacts.db" and t["fields"]["spawnable"] is True
    assert "## Tables" in t["instructions"] and "- id (integer, key)" in t["instructions"]
    assert client.get("/api/skills/lead/template").json()["fields"]["spawnable"] is False
    skills.save_user(POET, "Write a haiku.")
    assert client.get("/api/skills/haiku_poet/template").json() == client.get("/api/skills/haiku_poet/source").json()   # the user's own too
    for bad in ("nope", "..%2Fx", "Lead", "x" * 60):
        assert client.get(f"/api/skills/{bad}/template").status_code == 404, bad


def test_the_form_is_told_which_roles_of_each_kind_can_be_copied(client):
    by_kind = client.get("/api/skill-options").json()["by_kind"]
    assert list(by_kind) == list(skills.KINDS) and by_kind["sql"] == ["delete_rows", "read_rows", "update_rows"]
    assert "researcher" in by_kind["llm"] and "lead" in by_kind["loop"] and all(by_kind.values())
