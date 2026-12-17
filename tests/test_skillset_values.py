"""The `values` of a skillset and the guards on `@name`: a skillset only ever names a value of .env; the value reaches the agent
that needs it through the vault and is nowhere else. CANARY stands for a real secret."""
import asyncio
import json
from types import SimpleNamespace

import pytest
import skills
from a2a.helpers import new_text_message
from a2a.types import TaskState
from starlette.testclient import TestClient

from client import clientapi, monitor
from bootagents.worker import Worker
from functions import env, llm, params, properties, refs, skillset as ss, vault
from functions.core.agent import wait_for_card
from functions.core.runnable import free_port
from client.runs import Runs
from functions.serve import send_task
from functions.session import Session
from functions.task import skillset_of, with_skillset

CANARY = "CANARY-5b2e90d1c7"
LOCAL = "http://127.0.0.1:9000"


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    skills.refresh()
    vault.clear()
    yield
    vault.clear()
    skills.refresh()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(clientapi, "RUNS", Runs())
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def made(name="team", **kw):
    return ss.from_dict({"name": name, **kw}, files=True)


def saved(**kw):
    ss.save(made(**kw))
    return ss.get(kw.get("name", "team"))


# ---------------------------------------------------------------- what may be written

def test_the_secret_properties_are_the_ones_the_code_declares():
    assert properties.secrets() == {"llm_key", "connection", "auth_token"}
    assert "llm_key" in properties.shared() and "llm_model" in properties.shared()
    assert not {"auth_token", "endpoint", "auth_header", "tools", "kind", "name"} & set(properties.shared())


@pytest.mark.parametrize("key", ["llm_key", "connection", "demo_token"])
@pytest.mark.parametrize("typed", [CANARY, f"@{CANARY}", "#main", "@Main", "@ main", ""])
def test_a_secret_property_takes_only_a_reference_and_what_was_typed_is_not_repeated(key, typed):
    with pytest.raises(ValueError) as e:
        ss.save(made(values={key: typed}))
    assert CANARY not in str(e.value) and "team" not in [s["name"] for s in ss.listing()]


@pytest.mark.parametrize("values, message", [
    ({"llm_model": "@crm_key"}, "names a secret"),
    ({"llm_model": "@some_token"}, "names a secret"),
    ({"llm_model": "@db_password"}, "names a secret"),
    ({"llm_model": "@llm_key"}, "names a secret"),
    ({"llm_model": "@main", "demo_token": "@main"}, "names a secret"),      # another property uses that name as a secret
    ({"llm_key": "@crm_key"}, "starts with llm_key"),                       # no other property could be kept off a model key
    ({"demo_token": "@llm_key"}, "only llm_key may refer"),
    ({"connection": "@llm_key_sales"}, "only llm_key may refer"),
    ({"llm_key": "@llm_core_api_key"}, "setting of the program"),
    ({"demo_token": "@bootagents_works"}, "setting of the program"),
    ({"llm_model": "@a2a_registry"}, "setting of the program"),
    ({"auth_token": "@t"}, "each role's own"),
    ({"endpoint": "https://api.example.com"}, "no role has a property called endpoint"),
    ({"kind": "plain"}, "no role has a property called kind"),
])
def test_a_value_that_would_let_a_secret_go_astray_is_refused(values, message):
    with pytest.raises(ValueError, match=message):
        ss.save(made(values=values))


def test_a_model_key_has_its_own_names():
    assert refs.is_model_key("llm_key") and refs.is_model_key("llm_key_sales")
    assert not refs.is_model_key("llm_keys") and not refs.is_model_key("my_llm_key")
    saved(values={"llm_key": "@llm_key_sales", "llm_model": "@cheap_model"})


# ---------------------------------------------------------------- what travels and what is kept

def test_only_the_names_of_the_properties_travel_and_a_message_cannot_bring_values(dotenv, tmp_path):
    dotenv(main_token=CANARY)
    sk = saved(values={"demo_token": "@main_token"})
    wire = sk.to_wire()
    assert sk.value_names == {"demo_token"} and not sk.is_open and "main_token" not in wire and CANARY not in wire
    received = skillset_of(with_skillset(new_text_message("x"), sk))
    assert received.value_names == sk.value_names and received.values == {}
    assert ss.values_of(received.name) == {"demo_token": "@main_token"}             # read from the file, by the name
    with pytest.raises(ValueError, match="unknown skillset field 'values'"):
        ss.from_dict({"name": "x", "values": {"demo_token": "@other"}})
    session = Session(store=tmp_path / "sessions", name="s1")
    session.set_skillset("team")
    session.start("t1", "lead", "do it"); session.finish("t1", "done", ok=True)
    assert "main_token" not in session.markdown() + json.dumps(session.to_json()) and CANARY not in session.markdown()


def test_values_of_never_raises_and_never_reads_outside_the_skillsets_folder():
    saved(values={"llm_model": "@cheap"})
    assert ss.values_of("team") == {"llm_model": "@cheap"}
    for name in ("default", "", None, 5, "../../secrets", "..\\x", "missing", "a/b"):
        assert ss.values_of(name) == {}, name


# ---------------------------------------------------------------- the vault

def test_a_tasks_values_shadow_the_process_ones_are_scrubbed_and_are_gone_after_it():
    vault.hold({"demo_token": "from-the-start-1111"})
    token = vault.use_task_secrets({"demo_token": CANARY, "other_key": "task-key-22222222", "Bad Name": "x"})
    assert vault.held() == ["demo_token", "other_key"] and vault.available("other_key")
    assert vault.grant(["demo_token", "absent"]) == {"demo_token": CANARY}
    assert vault.scrub(f"a {CANARY} b task-key-22222222") == "a [secret:demo_token] b [secret:other_key]"
    vault.reset_task_secrets(token)
    assert vault.held() == ["demo_token"] and vault.grant(["demo_token"]) == {"demo_token": "from-the-start-1111"}


def test_two_tasks_in_one_process_never_see_each_others_values():
    async def task(value, seen):
        token = vault.use_task_secrets({"demo_token": value})
        try:
            await asyncio.sleep(0.05)                                                  # the other task runs meanwhile
            with vault.scope(["demo_token"]):
                seen.append(await asyncio.to_thread(vault.get, "demo_token"))          # (a tool runs in a thread that inherits the context)
        finally:
            vault.reset_task_secrets(token)

    async def both():
        seen = []
        await asyncio.gather(task("first-value-1111", seen), task("second-value-2222", seen))
        return sorted(seen)
    assert asyncio.run(both()) == ["first-value-1111", "second-value-2222"] and vault.held() == []


def agent(role="generalist", parent_port=None):
    a = Worker.from_argv([role, "0"])
    a.parent_port = parent_port
    return a


def test_only_a_top_level_agent_reads_the_file_and_only_what_its_role_declares(dotenv):
    dotenv(demo_token=CANARY, unrelated_token="not-declared-by-anyone")
    assert agent("generalist").task_secrets() == {"demo_token": CANARY}                  # the root loop agent holds every role's
    assert agent("credential_check").task_secrets() == {"demo_token": CANARY}
    assert agent("critic").task_secrets() == {}
    assert agent("generalist", parent_port=1234).task_secrets() == {}                    # a sub-agent is handed its own


def test_a_value_removed_from_the_file_is_let_go_at_the_next_task(dotenv):
    dotenv(demo_token=CANARY)
    vault.hold_from_file(["demo_token"])                                                 # what the process holds from its start
    vault.hold({"handed_down": "given-by-a-parent"})
    dotenv()
    assert agent("credential_check").task_secrets() == {}
    assert vault.held() == ["handed_down"]                                               # only what it had read from the file


# ---------------------------------------------------------------- the model and its key

def test_the_model_of_a_role_comes_from_the_highest_level_that_sets_it(dotenv):
    dotenv(llm_key="default-key", llm_key_sales="sales-key", llm_model="from-env", cheap_model="from-a-reference")
    assert llm.model("critic") == "from-env"                                             # level 1: @llm_model
    token = params.use_layer({"llm_model": "@cheap_model"})                             # level 3: the skillset's values
    try: assert llm.model("critic") == "from-a-reference"
    finally: params.reset_layer(token)
    sk = made(overlays=[{"name": "sales_critic", "role": "critic", "description": "d", "llm_model": "claude-sales", "llm_key": "@llm_key_sales"}],
              values={"llm_model": "@cheap_model"})
    with skills.view(sk.embedded):
        token = params.use_layer(sk.values)
        try:
            assert llm.model("sales_critic") == "claude-sales" and llm.model("critic") == "from-a-reference"   # level 4
            assert skills.model_keys(skills.get("sales_critic")) == {"llm_key_sales"}
            assert skills.model_keys(skills.get("critic")) == {"llm_key"}
        finally:
            params.reset_layer(token)


def test_the_roles_page_says_where_each_value_comes_from(client, dotenv):
    dotenv(llm_model="from-env")
    saved(values={"llm_model": "claude-team"})
    def row(url, name):
        critic = next(s for s in client.get(url).json() if s["name"] == "critic")
        return next(v for v in critic["values"] if v["name"] == name)
    assert (row("/api/skills", "llm_model")["value"], row("/api/skills", "llm_model")["level"]) == ("from-env", "class default")
    under = row("/api/skills?skillset=team", "llm_model")
    assert (under["value"], under["level"]) == ("claude-team", "skillset values")
    assert row("/api/skills", "llm_key")["value"] == "@llm_key"


# ---------------------------------------------------------------- end to end: real agent processes

def one_task(port, text, skillset=None):
    lines = []
    r = asyncio.run(send_task(f"http://127.0.0.1:{port}", text, on_status=lambda s, t: t and lines.append(t), skillset=skillset))
    return r, lines


def start_root(role, monkeypatch, tmp_path):
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    port = free_port()
    proc = Worker.popen(role, port)
    asyncio.run(wait_for_card(port, proc))
    return port, proc


def found(text, role="credential_check"):
    return json.loads(text.split(f"## {role}\n", 1)[1])


def test_a_value_the_skillset_points_at_reaches_the_sub_agent_and_leaks_nowhere(tmp_path, monkeypatch, dotenv):
    dotenv(team_token=CANARY)
    sk = saved(values={"demo_token": "@team_token"})
    port, proc = start_root("generalist", monkeypatch, tmp_path)
    try:
        r, lines = one_task(port, "[delegate: credential_check -> check]", skillset=sk)
        registry = (tmp_path / "registry" / f"{port}.json").read_text(encoding="utf-8")
        r2, _ = one_task(port, "[delegate: credential_check -> check]")                  # no skillset: the slot means @demo_token
    finally:
        proc.terminate(); proc.wait(timeout=10)
    text = "\n".join(r["artifacts"])
    assert r["state"] == TaskState.TASK_STATE_COMPLETED and found(text)["available"] is True
    assert CANARY not in text and not any(CANARY in line for line in lines) and CANARY not in registry
    assert found("\n".join(r2["artifacts"]))["available"] is False


def test_the_skillset_that_does_not_hand_the_credential_down_gives_the_sub_agent_nothing(tmp_path, monkeypatch, dotenv):
    dotenv(demo_token=CANARY)
    sk = saved(credentials=[])
    port, proc = start_root("generalist", monkeypatch, tmp_path)
    try:
        r, lines = one_task(port, "[delegate: credential_check -> check]", skillset=sk)
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert found("\n".join(r["artifacts"]))["available"] is False and CANARY not in "\n".join(lines)


def test_what_a_save_says_is_missing(client, dotenv):
    dotenv()
    r = client.post("/api/skillsets", json={"name": "team", "values": {"demo_token": "@team_token"}})
    row = next(c for c in r.json()["status"] if c["name"] == "team_token")
    assert r.status_code == 200 and row["set"] is False and row["roles"] == ["credential_check"]


def test_the_setup_page_has_masked_inputs_for_secrets():
    page = TestClient(monitor.app, base_url=LOCAL)
    js = page.get("/static/setup.js").text
    assert "type: 'password'" in js and "autocomplete: 'new-password'" in js
    assert "href: 'setup'" in page.get("/static/skillsets.js").text                      # the Skillsets page links to it


def test_a_name_a_role_of_the_skillset_uses_as_a_secret_is_kept_out_of_plain_properties():
    overlay = {"name": "crm_api", "role": "web_reader", "description": "d", "endpoint": "https://api.example.com", "auth_token": "@crm"}
    with pytest.raises(ValueError, match="names a secret"):
        ss.save(made(overlays=[overlay], values={"llm_model": "@crm"}))


def test_a_key_typed_into_a_file_under_a_slot_name_is_never_read_back():
    path = ss.path_of("team")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "name": "team", "values": {"demo_token": CANARY}}), encoding="utf-8")
    with pytest.raises(ValueError, match="never the value itself") as e:
        ss.get("team")
    assert CANARY not in str(e.value) and ss.values_of("team") == {} and CANARY not in json.dumps(ss.listing())


def test_the_stacks_floor_adds_its_values_and_a_task_cannot_change_them(monkeypatch):
    saved(name="floor", values={"llm_model": "claude-floor", "max_requests": 5})
    task = saved(name="team", values={"llm_model": "claude-team", "max_requests": 2, "sites": "example.com"})
    assert ss.task_values(None) == {} and ss.task_values(task)["llm_model"] == "claude-team"
    monkeypatch.setenv(ss.VAR, "floor")
    both = ss.combine(task, ss.floor())
    assert ss.task_values(both) == {"llm_model": "claude-floor", "max_requests": 2, "sites": "example.com"}


def test_a_task_whose_value_is_gone_is_not_run_without_it():
    sk = saved(values={"sites": "example.com"})
    ss.delete("team")
    with pytest.raises(RuntimeError, match="no longer gives a value for sites"):
        ss.task_values(sk)
