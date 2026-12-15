"""Tests for the worker skill catalog (src/skills) and how llm uses it."""
import pytest
import skills
from functions import llm

ROLES = {"researcher", "analyst", "critic", "summarizer", "writer", "coder", "fact_checker", "generalist"}


def test_catalog_has_the_expected_roles():
    assert ROLES <= set(skills.names())


def test_every_skill_is_complete():
    for s in skills.load().values():
        assert all([s.name, s.description, s.use_when, s.avoid_when, s.asks_user, s.instructions]), s.name


def test_get_unknown_role_falls_back_to_generalist():
    assert skills.get("worker1").name == "generalist"


def test_get_resolves_deduplicated_role():
    assert skills.get("researcher_2").name == "researcher"


def test_parse_rejects_missing_frontmatter():
    with pytest.raises(ValueError):
        skills.parse("no frontmatter here")


def test_parse_rejects_missing_fields():
    with pytest.raises(ValueError, match="missing fields"):
        skills.parse("---\nname: x\n---\nbody")


def test_parse_handles_crlf():
    text = "---\r\nname: x\r\ndescription: d\r\nuse_when: u\r\navoid_when: a\r\nasks_user: q\r\n---\r\nBody\r\n"
    assert skills.parse(text).instructions == "Body"


def test_catalog_documents_render():
    text, md = skills.catalog_text(), skills.catalog_markdown()
    for name in skills.names():
        assert name in text and f"## {name}" in md


def test_planner_tool_only_offers_catalog_roles():
    enum = llm.spawn_tool()["input_schema"]["properties"]["subagents"]["items"]["properties"]["role"]["enum"]
    assert enum == skills.names()


def test_planner_prompt_lists_every_role():
    prompt = llm.plan_system()
    assert all(name in prompt for name in skills.names())


def test_unique_roles_renames_repeats():
    out = llm.unique_roles([{"role": "critic", "task": "a"}, {"role": "critic", "task": "b"}, {"role": "writer", "task": "c"}])
    assert [s["role"] for s in out] == ["critic", "critic_2", "writer"]
