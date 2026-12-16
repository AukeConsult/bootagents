"""Parameters (functions.params): declared by roles, given by a role's default or the task's skillset, `@name` read from .env."""
import asyncio

import pytest
import skills
from starlette.testclient import TestClient

from bootagents import monitor
from bootagents.worker import Worker
from functions import llm, params, skillset as ss
from functions.core.agent import wait_for_card
from functions.core.runnable import free_port
from functions.serve import send_task

LOCAL = "http://127.0.0.1:9000"
ROLE = dict(name="counter_of_items", runnable="bootagents.worker:Worker", kind="llm", description="Lists items.",
            use_when="items are wanted.", avoid_when="they are not.", asks_user="never", input="the topic", output="a list")
DECLARATIONS = {"param.max_items": "int; required; min=1; max=50; How many items to list",
                "param.tone": "choice; default=plain; choices=plain|formal; The tone; in one word",
                "param.region": "string; default=@home_region; Where"}


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    skills.refresh()
    yield tmp_path
    skills.refresh()


@pytest.fixture
def role():
    skills.save_user({**ROLE, **DECLARATIONS}, "List items.")
    return ROLE["name"]


@pytest.fixture
def client():
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def resolved(role, values):
    return params.resolve(skills.raw(role).params, role, values)


def test_a_declaration_is_read_from_the_skill_and_kept_by_the_form(role):
    tone = {p.name: p for p in skills.get(role).params}["tone"]
    assert tone.choices == ("plain", "formal") and tone.default == "plain" and tone.description == "The tone; in one word"
    assert skills.user_source(role)["fields"]["param.max_items"] == DECLARATIONS["param.max_items"]


@pytest.mark.parametrize("text", ["text; x", "int; default=a", "choice; x", "string; min=1", "int; min=a",
                                  "secret; default=typed-key-1234", "#mainkey", "@mainkey", "secret; default=@A"])
def test_a_bad_declaration_is_refused(text):
    with pytest.raises(ValueError) as e:
        params.parse_declaration("x", text)
    assert "typed-key-1234" not in str(e.value)


def test_values_come_from_the_skillset_else_the_default_and_a_reference_is_read_from_the_env_file(role, dotenv):
    dotenv(home_region="north", item_count="7")
    values, problems = resolved(role, {})
    assert values == {"tone": "plain", "region": "north"} and len(problems) == 1 and "max_items" in problems[0]
    assert resolved(role, {"max_items": "@item_count", "tone": "formal", "region": "south"}) == (
        {"max_items": 7, "tone": "formal", "region": "south"}, [])


@pytest.mark.parametrize("values,expect", [
    ({"max_items": "@item_count"}, "not in .env"),
    ({"max_items": "@too_many"}, "at most 50"),
    ({"max_items": 2, "tone": "@crm_key"}, "names a secret"),
    ({"max_items": 2, "region": "@llm_key"}, "names a secret"),
    ({"max_items": 2, "region": "@bootagents_works"}, "cannot be referenced"),
])
def test_a_value_that_cannot_be_used_is_a_problem_and_shows_no_value(role, dotenv, values, expect):
    dotenv(too_many="99", crm_key="SECRET-1234", llm_key="SECRET-5678", home_region="north")
    out, problems = resolved(role, values)
    assert any(expect in p for p in problems) and "SECRET" not in str((out, problems))


@pytest.mark.parametrize("change", [{"max_items": "99"}, {"max_items": "x"}, {"tone": "loud"}, {"nobody": "1"}, {"Bad": "1"},
                                    {"counter_of_items.tone": "formal"}])
def test_a_skillset_with_a_wrong_value_is_not_saved(role, change):
    with pytest.raises(ValueError):
        ss.save(ss.from_dict({"name": "team", "values": {"tone": "formal", **change}}, files=True))
    assert "team" not in [s["name"] for s in ss.listing()]


def test_a_credential_cannot_be_a_parameter():
    with pytest.raises(ValueError, match="both a parameter and a credential"):
        skills.save_user({**ROLE, "credentials": "api_key", "param.api_key": "string; The key"}, "x")


def test_the_model_is_told_only_the_values_of_the_task():
    token = params.use({"language": "German"})
    try: assert "- language: German" in llm.system_prompt("writer", can_spawn=False)
    finally: params.reset(token)
    assert "Parameters for this task" not in llm.system_prompt("writer", can_spawn=False)


def test_the_form_is_offered_every_parameter_a_skillset_may_set(role, client):
    rows = {r["name"]: r for r in client.get("/api/skillset-options").json()["shared"]}
    assert rows["max_items"]["secret"] is False and rows["llm_model"]["default"] == "@llm_model"
    assert rows["llm_key"]["secret"] is True and "auth_token" not in rows and "endpoint" not in rows


def test_an_agent_takes_its_values_and_refuses_without_a_required_one(role, dotenv):
    dotenv(home_region="north")

    async def ask(port, rules):
        await wait_for_card(port, proc)
        return await send_task(f"http://127.0.0.1:{port}", "fruit", skillset=rules)
    ss.save(ss.from_dict({"name": "team", "values": {"max_items": 2}}, files=True))
    for rules, state_has in ((None, "max_items is not set"), (ss.get("team"), None)):
        port = free_port()
        proc = Worker.popen(role, port)
        try: result = asyncio.run(ask(port, rules))
        finally: proc.terminate(); proc.wait(timeout=10)
        if state_has: assert state_has in result["text"]
        else: assert result["artifacts"]
