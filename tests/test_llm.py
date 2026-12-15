"""Tests for the offline stand-in paths of functions.llm (no API key, no network)."""
import asyncio
import pytest
from functions import llm


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "LIVE", False)
    monkeypatch.setattr(llm.random, "uniform", lambda a, b: 0)


def step(role, task, qa=(), can_spawn=True):
    return asyncio.run(llm.step(role, task, list(qa), can_spawn))


def test_lead_splits_request_into_parts():
    kind, subtasks = step("lead", "Compare SQLite and Postgres, and suggest which to pick")
    assert kind == "spawn" and [s["role"] for s in subtasks] == ["worker1", "worker2", "worker3"]


def test_lead_falls_back_to_default_roles():
    kind, subtasks = step("lead", "hello")
    assert [s["role"] for s in subtasks] == ["researcher", "analyst", "critic"]


def test_lead_caps_subagents():
    kind, subtasks = step("lead", "one thing; two thing; three thing; four thing; five thing; six thing")
    assert len(subtasks) == llm.MAX_SUBAGENTS


def test_agent_asks_when_task_needs_a_choice():
    kind, out = step("analyst", "suggest which database to pick")
    assert kind == "ask" and "constraints" in out


def test_agent_answers_after_user_reply():
    kind, out = step("analyst", "suggest which database to pick", qa=[("Any constraints?", "must be free")])
    assert kind == "answer" and "must be free" in out


def test_agent_delegates_on_marker():
    kind, subtasks = step("analyst", "Review it [delegate: check facts | check tone]")
    assert kind == "spawn"
    assert [(s["role"], s["task"]) for s in subtasks] == [("generalist", "check facts"), ("generalist_2", "check tone")]


def test_agent_that_cannot_spawn_ignores_the_marker():
    kind, out = step("analyst", "Review it [delegate: a | b]", can_spawn=False)
    assert kind == "answer"


def test_synthesize_merges_all_reports():
    out = asyncio.run(llm.synthesize("req", {"a": "first", "b": "second"}))
    assert "Combined 2 sub-agent reports" in out and "## a\nfirst" in out and "## b\nsecond" in out


def test_system_prompt_offers_the_catalog_only_when_spawning_is_allowed():
    assert "spawn_subagents" in llm.system_prompt("analyst", True)
    assert "spawn_subagents" not in llm.system_prompt("analyst", False)
