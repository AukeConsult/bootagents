"""Credential slots and the Setup page (functions.params, functions.setup, functions.vault): a role reads a secret through a
slot, `@name` says which line of .env it means, and the page sets those lines. A secret typed into the page is never shown,
logged or sent anywhere but to the tool that declared the slot."""
import asyncio
import hashlib

import pytest
import skills
from starlette.testclient import TestClient

from bootagents import monitor
from bootagents.worker import Worker
from functions import env, params, setup, skillset as ss, vault
from functions.core.agent import wait_for_card
from functions.core.runnable import free_port
from functions.serve import send_task
from functions.session import Session

LOCAL = "http://127.0.0.1:9000"
CANARY, OTHER = "canary-main-value-1234", "canary-team-value-5678"
ROLE = dict(name="keyed_reader", runnable="bootagents.worker:Worker", kind="llm", description="Reads with a key.",
            use_when="a key is needed.", avoid_when="it is not.", asks_user="never", input="the topic", output="text")
SLOT = {"param.authkey": "secret; required; default=@mainkey; The API key"}


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    skills.refresh()
    vault.clear()
    yield tmp_path
    vault.clear()
    skills.refresh()


@pytest.fixture
def role():
    skills.save_user({**ROLE, **SLOT}, "Read.")
    return skills.get(ROLE["name"])


@pytest.fixture
def client():
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def team(**values):
    ss.save(ss.from_dict({"name": "team", "values": values}, files=True))
    return ss.get("team")


def rows(client):
    return {r["name"]: r for r in client.get("/api/setup").json()["names"]}


def test_a_slot_means_the_roles_own_name_unless_the_skillset_says_otherwise(role):
    assert skills.own_credentials(role) == ("authkey", "llm_key")
    assert skills.stored_credentials(role) == ("llm_key", "mainkey")
    token = params.use_layer({"authkey": "@skillsetkey", "llm_key": "@llm_key_team"})
    try: assert skills.stored_credentials(role) == ("llm_key_team", "skillsetkey")
    finally: params.reset_layer(token)


def test_the_page_lists_what_is_referred_to_and_never_shows_a_secret(role, client, dotenv):
    dotenv(mainkey=CANARY)
    listed = rows(client)
    assert listed["mainkey"] == {"name": "mainkey", "secret": True, "set": True, "required": True, "used_by": listed["mainkey"]["used_by"]}
    assert "keyed_reader.authkey" in listed["mainkey"]["used_by"]
    assert listed["llm_key"]["secret"] and not listed["llm_key"]["set"]
    assert listed["llm_model"]["secret"] is False and listed["llm_model"]["value"] == ""
    assert CANARY not in client.get("/api/setup").text and client.get("/setup").status_code == 200


def test_the_page_writes_values_into_the_env_file_and_removes_them(role, client, dotenv):
    path = dotenv(keep="me")
    r = client.post("/api/setup", json={"values": {"mainkey": CANARY, "llm_model": "claude-team"}})
    assert r.status_code == 200 and CANARY not in r.text
    assert env.values() == {"keep": "me", "mainkey": CANARY, "llm_model": "claude-team"}
    assert {x["name"]: x.get("value") for x in r.json()["names"]}["llm_model"] == "claude-team"
    assert client.post("/api/setup", json={"values": {"mainkey": None, "llm_model": ""}}).status_code == 200
    assert env.values() == {"keep": "me"} and "KEEP=me" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("values", [{"bootagents_works": "x"}, {"a2a_registry": "x"}, {"llm_core_api_key": CANARY},
                                    {"mainkey": CANARY, "bad name": "x"}, {"mainkey": f"{CANARY}\nLLM_KEY=injected"}, {"mainkey": 5}])
def test_what_the_page_may_not_write_is_refused_without_repeating_it(role, client, dotenv, values):
    path = dotenv(keep="me")
    r = client.post("/api/setup", json={"values": values})
    assert r.status_code == 400 and CANARY not in r.text and path.read_text(encoding="utf-8") == "KEEP=me\n"


def test_only_this_page_may_save(client, dotenv):
    path = dotenv()
    assert client.post("/api/setup", json={"values": {"x": "1"}}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/setup", content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
    assert path.read_text(encoding="utf-8") == ""


def test_a_key_typed_where_a_reference_belongs_is_refused_and_not_repeated(role, client):
    r = client.post("/api/skillsets", json={"name": "team", "values": {"authkey": CANARY}})
    assert r.status_code == 400 and "@name" in r.json()["error"] and CANARY not in r.text
    assert "team" not in [s["name"] for s in ss.listing()]
    path = ss.path_of("team")                                              # and one written by hand is not shown
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{{"format": 1, "name": "team", "values": {{"authkey": "{CANARY}"}}}}', encoding="utf-8")
    for url in ("/api/setup", "/api/skillsets", "/api/skillsets/team", "/api/skillsets/team/json", "/api/skillset-export"):
        assert CANARY not in client.get(url).text, url


def test_a_name_a_skillset_refers_to_is_listed_before_it_has_a_value(role, client, dotenv):
    dotenv()
    team(authkey="@teamkey")
    listed = rows(client)
    assert listed["teamkey"]["secret"] and not listed["teamkey"]["set"]
    assert any("(team)" in u for u in listed["teamkey"]["used_by"])


def test_a_session_started_before_the_value_was_set_still_uses_it(role, dotenv):
    dotenv()
    team(authkey="@teamkey")
    session = Session()
    session.set_skillset("team")
    rules = session.rules()
    assert rules.value_names == {"authkey"} and not rules.is_open
    assert "teamkey" not in str(rules.to_wire())                                    # only the names of the properties travel
    setup.save({"teamkey": OTHER})
    assert vault.gather(["teamkey"]) == {"teamkey": OTHER}


def test_a_role_without_its_credential_is_not_ready_and_the_setup_fixes_it(role, dotenv):
    dotenv()
    agent = Worker.from_argv([role.name, "0"])
    with pytest.raises(Exception, match="mainkey"):
        agent.check_ready()
    setup.save({"mainkey": CANARY})
    token = vault.use_task_secrets(vault.gather(["mainkey"]))
    try: agent.check_ready()
    finally: vault.reset_task_secrets(token)


@pytest.mark.parametrize("who", ["credential_check", "generalist"])
def test_agents_read_the_value_the_slot_points_to(who, dotenv):
    """demo_token is the slot of the credential_check tool; a skillset points it at @mainkey. Asked directly, and through a
    loop agent, which hands the value down to the sub-agent it starts."""
    dotenv(mainkey=CANARY)
    rules = team(demo_token="@mainkey")
    task = "check the credential" if who == "credential_check" else "[delegate: credential_check -> check the credential]"
    port = free_port()
    proc = Worker.popen(who, port)
    logs = []

    async def ask():
        await wait_for_card(port, proc)
        return await send_task(f"http://127.0.0.1:{port}", task, skillset=rules, on_status=lambda text, state: logs.append(text))
    try: result = asyncio.run(ask())
    finally: proc.terminate(); proc.wait(timeout=10)
    answer = str(result["artifacts"])
    assert fingerprint(CANARY) in answer, (result, logs)
    assert CANARY not in answer and not any(CANARY in str(line) for line in logs)
