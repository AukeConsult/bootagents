"""Tests for the worker skill catalog (src/skills) and how llm uses it."""
import pytest
import skills
from functions import llm

ROLES = {"researcher", "analyst", "critic", "summarizer", "writer", "coder", "fact_checker", "generalist"}


def test_catalog_has_the_expected_roles():
    assert ROLES <= set(skills.names())


def test_every_skill_is_complete():
    for s in skills.load().values():
        assert all([s.name, s.description, s.use_when, s.avoid_when, s.asks_user, s.runnable, s.input, s.output,
                    s.instructions]), s.name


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
            "runnable: bootagents.worker:Worker\r\ninput: i\r\noutput: o\r\n---\r\nBody\r\n")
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


BASE = ("name: x\ndescription: d\nuse_when: u\navoid_when: a\nasks_user: q\nrunnable: bootagents.worker:Worker\n"
        "input: i\noutput: o\n")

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


def test_checked_in_skills_document_is_up_to_date():
    from pathlib import Path
    doc = (Path(__file__).parents[1] / "SKILLS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert doc == skills.catalog_markdown(), "SKILLS.md is stale: run  python -m skills --write SKILLS.md"


def test_skills_document_explains_how_to_plan():
    md = skills.catalog_markdown()
    for heading in ("## How agents run", "## Limits", "## How to plan", "## Quick pick", "## Roles", "## Root-only roles"):
        assert heading in md
    from functions.task import MAX_AGENTS, MAX_CHILDREN, MAX_DEPTH
    assert f"At most {MAX_CHILDREN} sub-agents per spawn call" in md and f"at most {MAX_AGENTS} sub-agents" in md
    assert f"nest at most {MAX_DEPTH} levels" in md                                # limits come from functions.task


def test_skills_document_lists_each_role_in_the_right_section():
    md = skills.catalog_markdown()
    roles_part, root_part = md.split("## Root-only roles")
    for name in skills.spawnable_names():
        assert f"| `{name}` |" in md and f"### {name}\n" in roles_part
    assert "### lead\n" in root_part and "| `lead` |" not in md                  # root-only: detailed, never in quick pick


def test_input_and_output_are_required_for_every_skill():
    for field in ("input", "output"):
        with pytest.raises(ValueError, match=f"missing fields: {field}"):
            skills.parse(skill_text().replace(f"{field}: {field[0]}\n", ""))


def test_input_hint_adds_the_exact_handler_format_for_plain_skills():
    assert skills.input_hint(skills.get("critic")) == skills.get("critic").input          # llm: just what is declared
    assert skills.input_hint(skills.get("note_finder")) == (
        "the word or phrase to search for. Format: plain text, passed to the function as `query`.")
    assert skills.input_hint(skills.get("note_editor")) == (
        "the id of the note to change and its new text. Format: a JSON object with the fields `id` (integer), `text` (string).")


@pytest.mark.parametrize("role, task", [("note_keeper", "hi"), ("note_editor", '{"id": 1, "text": "x"}'),
                                        ("note_finder", "hi"), ("word_counter", "One two."), ("dummy", "x")])
def test_declared_output_names_the_fields_the_handler_returns(role, task, tmp_path, monkeypatch):
    """Drift guard: every field of what a plain skill's handler really returns appears in its declared output."""
    import asyncio, json
    from functions import tools
    monkeypatch.setenv("BOOTAGENTS_DB", str(tmp_path / "notes.db"))
    tools.ensure_loaded()
    tools.get("note_add").fn("hi")
    s = skills.get(role)
    t = tools.resolve_handler(s.handler)
    out = json.loads(asyncio.run(tools.run(t, tools.args_from_task(t, task))))
    row = out[0] if isinstance(out, list) else out
    assert row and all(f'"{key}"' in s.output for key in row), (role, row, s.output)


def test_skills_document_and_prompts_show_input_and_output():
    md, text = skills.catalog_markdown(), skills.catalog_text()
    assert "| Role | Kind | Use it to | Input | Output |" in md
    assert "- **Output:** a JSON object {\"words\", \"sentences\", \"longest_word\"}." in md
    assert "Input: the text to analyse. Format: plain text, passed to the function as `text`. Output: a JSON object" in text
    assert all(f"Output: {s.output}" in text for s in skills.load().values() if s.spawnable and skills.configured(s))


def test_an_agents_own_prompt_states_the_output_format_it_must_return():
    assert f"The result you return must be: {skills.get('critic').output}" in llm.system_prompt("critic", False)


def test_skills_document_describes_the_tools_of_a_role():
    md = skills.catalog_markdown()
    assert "`note_add` (Store a new note in the database and return it)" in md


def test_multi_line_instructions_stay_inside_the_blockquote():
    md = skills.catalog_markdown()
    section = md.split("### analyst\n")[1].split("\n### ")[0]
    quoted = section.split("Instructions:\n\n")[1].strip().splitlines()
    assert len(quoted) > 1 and all(line.startswith(">") for line in quoted)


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
