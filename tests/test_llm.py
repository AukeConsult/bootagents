"""Tests for the offline stand-in paths of functions.llm (no API key, no network)."""
import asyncio
import pytest
from functions import llm

SPAWN_AND_ASK = [llm.spawn_tool(), llm.ASK_TOOL]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "LIVE", False)
    monkeypatch.setattr(llm.random, "uniform", lambda a, b: 0)


def chat(role, messages, tools):
    return asyncio.run(llm.chat(role, messages, tools))


def first(task):
    return [{"role": "user", "content": task}]


def after_call(task, name, args, result):
    """The history after the model called one tool and got its result."""
    return first(task) + [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": name, "input": args}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": result}]}]


def test_lead_first_turn_spawns_a_plan():
    turn = chat("lead", first("Compare SQLite and Postgres, and suggest which to pick"), SPAWN_AND_ASK)
    assert [c.name for c in turn.calls] == ["spawn_subagents"]
    assert [s["role"] for s in turn.calls[0].input["subagents"]] == ["worker1", "worker2", "worker3"]


def test_lead_falls_back_to_default_roles():
    turn = chat("lead", first("hello"), SPAWN_AND_ASK)
    assert [s["role"] for s in turn.calls[0].input["subagents"]] == ["researcher", "analyst", "critic"]


def test_lead_caps_subagents():
    turn = chat("lead", first("one thing; two thing; three thing; four thing; five thing; six thing"), SPAWN_AND_ASK)
    assert len(turn.calls[0].input["subagents"]) == llm.MAX_SUBAGENTS


def test_agent_asks_when_task_needs_a_choice():
    turn = chat("analyst", first("suggest which database to pick"), [llm.ASK_TOOL])
    assert [c.name for c in turn.calls] == ["ask_user"] and "constraints" in turn.calls[0].input["question"]


def test_agent_answers_after_user_reply():
    turn = chat("analyst", after_call("suggest which database to pick", "ask_user", {"question": "?"}, "must be free"), [llm.ASK_TOOL])
    assert not turn.calls and "must be free" in turn.text


def test_agent_delegates_on_marker_when_it_can_spawn():
    turn = chat("analyst", first("Review it [delegate: check facts | check tone]"), SPAWN_AND_ASK)
    subagents = turn.calls[0].input["subagents"]
    assert [(s["role"], s["task"]) for s in subagents] == [("generalist", "check facts"), ("generalist_2", "check tone")]


def test_delegate_marker_can_name_a_catalog_role():
    turn = chat("analyst", first("Go [delegate: word_counter -> One two. | nonsense -> x | check tone]"), SPAWN_AND_ASK)
    assert [(s["role"], s["task"]) for s in turn.calls[0].input["subagents"]] == [
        ("word_counter", "One two."), ("generalist", "nonsense -> x"), ("generalist_2", "check tone")]


def test_agent_without_the_spawn_tool_ignores_the_marker():
    turn = chat("analyst", first("Review it [delegate: a | b]"), [llm.ASK_TOOL])
    assert not turn.calls and "finished" in turn.text


def test_use_marker_calls_the_named_tool():
    tool = {"name": "note_add", "description": "", "input_schema": {}}
    turn = chat("archivist", first('Remember [use: note_add {"text": "buy milk"}]'), [tool])
    assert [(c.name, c.input) for c in turn.calls] == [("note_add", {"text": "buy milk"})]


def test_use_marker_is_ignored_for_a_tool_the_agent_does_not_have():
    turn = chat("analyst", first('Remember [use: note_add {"text": "x"}]'), [llm.ASK_TOOL])
    assert not turn.calls


def test_agent_reports_what_a_tool_returned():
    turn = chat("archivist", after_call("Remember it", "note_add", {"text": "x"}, '{"id": 1}'), [])
    assert not turn.calls and "tool note_add returned" in turn.text and '{"id": 1}' in turn.text


def test_lead_merges_the_sub_agent_reports_after_the_spawn_call():
    history = after_call("req", "spawn_subagents", {"subagents": [{"role": "a", "task": "x"}, {"role": "b", "task": "y"}]},
                         "## a\nfirst\n\n## b\nsecond")
    turn = chat("lead", history, SPAWN_AND_ASK)
    assert not turn.calls
    assert turn.text.startswith("Combined 2 sub-agent reports for: req") and "## a\nfirst" in turn.text


def test_chat_turn_blocks_are_ready_to_append_to_the_history():
    turn = chat("lead", first("hello"), SPAWN_AND_ASK)
    assert [b["type"] for b in turn.blocks] == ["tool_use"] and turn.blocks[0]["id"] == turn.calls[0].id


def test_system_prompt_offers_the_catalog_only_when_spawning_is_allowed():
    assert "spawn_subagents" in llm.system_prompt("analyst", True)
    assert "spawn_subagents" not in llm.system_prompt("analyst", False)
