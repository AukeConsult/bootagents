"""Tests for the offline stand-in paths of bootagents.llm (no API key, no network)."""
import asyncio
import pytest
from bootagents import llm


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "LIVE", False)
    monkeypatch.setattr(llm.random, "uniform", lambda a, b: 0)


def test_plan_splits_request_into_parts():
    subtasks = asyncio.run(llm.plan("Compare SQLite and Postgres, and suggest which to pick"))
    assert [s["role"] for s in subtasks] == ["worker1", "worker2", "worker3"]


def test_plan_falls_back_to_default_roles():
    subtasks = asyncio.run(llm.plan("hello"))
    assert [s["role"] for s in subtasks] == ["researcher", "analyst", "critic"]


def test_plan_caps_subagents():
    subtasks = asyncio.run(llm.plan("one thing; two thing; three thing; four thing; five thing; six thing"))
    assert len(subtasks) == llm.MAX_SUBAGENTS


def test_work_asks_when_task_needs_a_choice():
    kind, out = asyncio.run(llm.work("analyst", "suggest which database to pick", []))
    assert kind == "ask" and "constraints" in out


def test_work_answers_after_user_reply():
    qa = [("Any constraints?", "must be free")]
    kind, out = asyncio.run(llm.work("analyst", "suggest which database to pick", qa))
    assert kind == "answer" and "must be free" in out


def test_synthesize_merges_all_reports():
    out = asyncio.run(llm.synthesize("req", {"a": "first", "b": "second"}))
    assert "Combined 2 sub-agent reports" in out and "## a\nfirst" in out and "## b\nsecond" in out
