"""One declaration says which values a guardrail takes, and every place that writes or changes one asks it; and the content
filters (input_filter, result_filter) take out what they name before a model is given it and before an agent returns it."""
import asyncio, json, re
from pathlib import Path

import pytest
from a2a.types import TaskState

import skills
from client import webui
from functions import filters, guards, llm, properties as P, request as requests, results, skillset as ss, task as task_module, tools
from functions.core.llm_agent import LLMAgent
from functions.core.plain_agent import PlainAgent

from test_agent import FakeUp, call, text, work
from test_guardrails import ROLE, area, job, model                      # noqa: F401 (area is a fixture used by every test)

PERSON = "jo.doe@example.com"


# ---------------------------------------------------------------- one rule for every way in

def test_the_ceilings_are_the_limits_of_the_code():
    assert (task_module.MAX_DEPTH, task_module.MAX_CHILDREN, task_module.MAX_AGENTS) == (
        P.MAX_DEPTH.most, P.MAX_CHILDREN.most, P.MAX_AGENTS.most)
    for kind, cls in (("llm", LLMAgent), ("plain", PlainAgent)):
        if kind == "llm":
            assert P.top_of(kind, "max_steps") == cls.max_steps <= P.MAX_STEPS.most


@pytest.mark.parametrize("name, value", [("max_depth", 3), ("max_children", 5), ("max_agents", 13), ("max_tokens", 999),
                                         ("max_tokens", 10_000_001), ("max_steps", 11), ("max_rounds", 11)])
def test_a_task_cannot_ask_for_more_than_the_code_allows(name, value):
    with pytest.raises(ValueError, match=f"{name} is a whole number from"):
        guards.from_dict({name: value})


def test_saving_a_role_says_everything_that_is_wrong_with_its_guardrails():
    with pytest.raises(ValueError) as refused:
        skills.save_user({**ROLE, "name": "greedy", "kind": "loop", "max_depth": 9, "max_agents": 99, "input_filter": "emial"}, "x")
    for problem in ("max_depth must be a number from 0 to 2", "max_agents must be a number from 0 to 12", "input_filter"):
        assert problem in str(refused.value)
    with pytest.raises(ValueError, match="a llm role cannot have it, it starts no agents"):
        skills.save_user({**ROLE, "name": "greedy", "max_depth": 1}, "x")
    with pytest.raises(ValueError, match="max_steps must be a number from 1 to 6"):
        skills.save_user({**ROLE, "name": "greedy", "max_steps": 7}, "x")          # an llm agent takes 6 turns at most


@pytest.mark.parametrize("base, change, problem", [
    ("note_editor", {"max_seconds": 0}, "max_seconds"),
    ("critic", {"max_steps": 9}, "max_steps"),
    ("archivist", {"read_only": "yes"}, "note_add"),                 # its tools change data: the role would not work
    ("researcher", {"input_filter": "emails"}, "input_filter"),
])
def test_a_skillsets_role_is_verified_when_it_is_saved(base, change, problem):
    role = {"name": "mine", "role": base, "description": "Mine.", **change}
    with pytest.raises(ValueError, match=problem):
        ss.validate(ss.from_dict({"name": "work", "overlays": [role]}, files=True))


def test_a_skillsets_role_that_drops_the_writing_tools_may_be_read_only():
    role = {"name": "reader", "role": "archivist", "description": "Reads.", "read_only": "yes", "tools": ["note_list"]}
    ss.validate(ss.from_dict({"name": "work", "overlays": [role]}, files=True))


def test_the_form_and_the_send_box_take_their_numbers_from_the_declaration():
    shown = {g["name"]: g for g in P.role_guards()}
    assert set(shown) == set(P.ROLE_GUARDS)
    assert shown["max_steps"]["kinds"] == {"llm": 6, "loop": 8, "sql": 6, "web": 10}
    assert shown["max_depth"]["kinds"] == {"loop": 2, "repeat": 2}
    page = (Path(webui.__file__).parent / "index.html").read_text(encoding="utf-8")
    for name, guard in (("max_tokens", P.MAX_TOKENS), ("max_agents", P.MAX_AGENTS)):
        tag = re.search(rf'<input[^>]*id="g_{name}"[^>]*>', page)[0]
        assert f'min="{guard.least}"' in tag and f'max="{guard.most}"' in tag


# ---------------------------------------------------------------- what the filters find

def test_each_filter_type_is_found_and_the_rest_is_left():
    sample = (f"{PERSON} +47 22 33 44 55 card 4111 1111 1111 1111 NO93 8601 1117 947 at 10.0.0.12 https://example.com/x "
              "sk-abcdefghijklmnop1234")
    out, count = filters.apply(sample, P.FILTER_TYPES)
    assert count == len(P.FILTER_TYPES) and all(f"[filtered: {kind}]" in out for kind in P.FILTER_TYPES)
    kept = "on 2026-12-17 version 1.2.3, port 9300, total 1500000, order 1234 5678 9012 3456"
    assert filters.apply(kept, P.FILTER_TYPES) == (kept, 0)


def test_words_of_ones_own():
    out, count = filters.apply("Project  FALCON, PRJ-991 and projected", ["text:project falcon", "text:PRJ-*"])
    assert out == "[filtered], [filtered] and projected" and count == 2


def test_filters_add_up_and_a_skillsets_role_cannot_drop_one():
    a, b = guards.from_dict({"result_filter": ["email"]}), guards.from_dict({"result_filter": ["card", "email"]})
    assert guards.combine(a, b).to_dict() == {"result_filter": ["email", "card"]}
    skills.save_user({**ROLE, "name": "private", "result_filter": "email"}, "x")
    role = {"name": "more", "role": "private", "description": "More.", "result_filter": "card"}
    sk = ss.from_dict({"name": "work", "overlays": [role]}, files=True)
    with skills.view(sk.embedded):
        assert skills.get("more").result_filter == ("email", "card")


# ---------------------------------------------------------------- the model is not given it

def test_the_model_is_given_neither_the_tasks_text_nor_a_tools(monkeypatch):
    seen = model(monkeypatch, call("note_search", query="x"), text("done"))
    monkeypatch.setattr(tools, "run", lambda tool, args: asyncio.sleep(0, result=f"found {PERSON}"))
    made = job("archivist", text=f"write to {PERSON}", input_filter=["email"])
    made.messages = [{"role": "user", "content": made.task.text}]
    work(LLMAgent("archivist", 0), made)
    assert PERSON not in json.dumps([turn[0] for turn in seen]) and "[filtered: email]" in json.dumps(seen[-1][0])
    assert PERSON in json.dumps(made.messages)                          # the job keeps the whole of it
    assert made.filtered == 2


# ---------------------------------------------------------------- and it is not returned

def test_a_result_filter_takes_it_out_of_what_is_returned():
    token = filters.use(["email"])
    try:
        agent = LLMAgent("critic", 0)
        assert agent.result_text(f"ask {PERSON}")[0] == "ask [filtered: email]"
        assert PERSON not in agent.log(f"asking {PERSON}")
        assert PERSON not in agent.message(FakeUp(), PERSON).parts[0].text
        assert results.make("people.csv", f"name\n{PERSON}").data == b"name\n[filtered: email]"
        with pytest.raises(ValueError, match="cannot check it"):
            results.make("photo.png", b"\x89PNG\r\n")
    finally:
        filters.reset(token)
    assert agent.result_text(f"ask {PERSON}")[0] == f"ask {PERSON}"


def test_a_call_the_result_filter_would_hide_part_of_cannot_be_approved():
    agent, made = LLMAgent("critic", 0), job("critic")
    write = tools.Tool("server__send", "sends", {"type": "object", "properties": {"to": {"type": "string"}}},
                       lambda **kw: 1, approval=True, writes=True)
    token = filters.use(["email"])
    try:
        out = agent.approval(made, write, llm._call_turn("server__send", {"to": PERSON}).calls[0])
    finally:
        filters.reset(token)
    assert out.error and "cannot be approved" in out.text
