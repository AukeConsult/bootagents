"""Tests for the worker skill catalog (src/skills) and how llm uses it."""
import pytest
import skills
from functions import llm

ROLES = {"researcher", "analyst", "critic", "summarizer", "writer", "coder", "fact_checker", "generalist"}


def test_catalog_has_the_expected_roles():
    assert ROLES <= set(skills.names())


def test_every_skill_is_complete():
    for s in skills.load().values():
        assert all([s.name, s.description, s.use_when, s.avoid_when, s.asks_user, s.runnable, s.instructions]), s.name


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
    text = ("---\r\nname: x\r\ndescription: d\r\nuse_when: u\r\navoid_when: a\r\nasks_user: q\r\n"
            "runnable: bootagents.worker:Worker\r\n---\r\nBody\r\n")
    assert skills.parse(text).instructions == "Body"


def test_catalog_documents_render():
    text, md = skills.catalog_text(), skills.catalog_markdown()
    for name in skills.names():
        assert f"## {name}" in md                                   # the full document lists every role
    for name in skills.spawnable_names():
        assert f"- {name} [" in text                                # the prompt lists the ones that can be spawned


def test_lead_is_root_only():
    assert "lead" in skills.names() and "lead" not in skills.spawnable_names()
    assert skills.get("lead").spawnable is False


def test_spawn_tool_only_offers_spawnable_roles():
    enum = llm.spawn_tool()["input_schema"]["properties"]["subagents"]["items"]["properties"]["role"]["enum"]
    assert enum == skills.spawnable_names() and ROLES <= set(enum)


def test_delegating_prompt_lists_every_spawnable_role():
    prompt = llm.system_prompt("lead", True)
    assert all(name in prompt for name in skills.spawnable_names())
    assert "- lead [" not in prompt


BASE = "name: x\ndescription: d\nuse_when: u\navoid_when: a\nasks_user: q\nrunnable: bootagents.worker:Worker\n"

def skill_text(extra=""):
    return f"---\n{BASE}{extra}---\nBody\n"


def test_each_skill_has_the_expected_kind():
    assert skills.get("lead").kind == "loop" and skills.get("generalist").kind == "loop"
    assert skills.get("critic").kind == "llm"
    assert skills.get("dummy").kind == "plain" and skills.get("dummy").spawnable
    word_counter = skills.get("word_counter")
    assert word_counter.kind == "plain" and word_counter.handler == "handlers.text:word_stats"
    assert skills.get("archivist").tools == ("note_add", "note_update", "note_search", "note_list")


def test_every_skill_names_the_runnable_to_start():
    assert skills.get("critic").runnable == "bootagents.worker:Worker"
    assert skills.get("lead").runnable == "bootagents.lead:Lead"
    assert skills.get("dummy").runnable == "bootagents.dummy:Dummy"


def test_runnable_is_required_and_must_be_module_path_and_class():
    with pytest.raises(ValueError, match="missing fields: runnable"):
        skills.parse(skill_text().replace("runnable: bootagents.worker:Worker\n", ""))
    for bad in ("worker", "bootagents.worker", "bootagents/worker:Worker", ":Worker"):
        with pytest.raises(ValueError, match="runnable must look like"):
            skills.parse(skill_text().replace("bootagents.worker:Worker", bad))


def test_every_runnable_named_in_the_catalog_resolves_to_a_runnable():
    from functions.core.runnable import Runnable, resolve_runnable
    for s in skills.load().values():
        assert issubclass(resolve_runnable(s.runnable), Runnable), s.name


def test_catalog_shows_the_planner_which_runnable_each_role_starts():
    text, md = skills.catalog_text(), skills.catalog_markdown()
    assert "- critic [llm; starts bootagents.worker:Worker]:" in text
    assert "- dummy [plain: Python function, no LLM; starts bootagents.dummy:Dummy]:" in text
    assert "- **Runnable:** `bootagents.lead:Lead`" in md                      # the full document shows the root-only role too


def test_kind_defaults_to_llm():
    s = skills.parse(skill_text())
    assert (s.kind, s.handler, s.tools) == ("llm", "", ())


def test_plain_skill_needs_a_handler():
    with pytest.raises(ValueError, match="handler"):
        skills.parse(skill_text("kind: plain\n"))
    assert skills.parse(skill_text("kind: plain\nhandler: pkg.mod:func\n")).handler == "pkg.mod:func"


def test_plain_skill_takes_no_tools():
    with pytest.raises(ValueError, match="no tools"):
        skills.parse(skill_text("kind: plain\nhandler: pkg.mod:func\ntools: a\n"))


def test_only_plain_skills_have_a_handler():
    with pytest.raises(ValueError, match="only a plain skill"):
        skills.parse(skill_text("kind: llm\nhandler: pkg.mod:func\n"))


def test_unknown_kind_is_rejected():
    with pytest.raises(ValueError, match="kind must be"):
        skills.parse(skill_text("kind: robot\n"))


def test_tools_are_parsed_from_a_comma_separated_list():
    assert skills.parse(skill_text("tools: a, b ,c\n")).tools == ("a", "b", "c")


def test_every_handler_and_tool_named_in_the_catalog_exists():
    from functions import tools
    for s in skills.load().values():
        if s.kind == "plain": tools.resolve_handler(s.handler)
        for name in s.tools: tools.get(name)


def test_prompt_catalog_shows_each_roles_kind():
    text = skills.catalog_text()
    assert "- word_counter [plain: Python function, no LLM; starts " in text and "- critic [llm; starts " in text


def test_unique_roles_renames_repeats():
    out = llm.unique_roles([{"role": "critic", "task": "a"}, {"role": "critic", "task": "b"}, {"role": "writer", "task": "c"}])
    assert [s["role"] for s in out] == ["critic", "critic_2", "writer"]
