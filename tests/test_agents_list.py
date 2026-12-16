"""The hardcoded agent list (functions.agents) must agree with the skill catalog."""
import pytest
import skills
from functions import agents


def test_same_roles_as_the_catalog():
    assert sorted(agents.AGENTS) == sorted(skills.names())


def test_same_executables_as_the_catalog():
    for name, path in agents.AGENTS.items():
        assert path == skills.get(name).runnable, name


def test_executable_lookup_and_unknown_name():
    assert agents.executable("lead") == "bootagents.lead:Lead"
    with pytest.raises(KeyError, match="unknown agent 'nope'"):
        agents.executable("nope")


def test_table_has_one_line_per_agent():
    lines = agents.table().splitlines()
    assert len(lines) == len(agents.AGENTS)
    assert lines[0].split() == ["lead", "bootagents.lead:Lead"]


# ---------------------------------------------------------------- the worker implementations explain themselves

def test_every_kind_has_one_implementation_with_a_text():
    assert list(agents.IMPLEMENTATIONS) == list(skills.KINDS)
    for kind, i in agents.IMPLEMENTATIONS.items():
        assert len(i["about"].split()) > 25 and agents.about(kind) == i["about"], kind


def test_each_implementation_names_the_class_that_really_runs_and_that_class_carries_the_same_text():
    from functions.core.runnable import resolve_runnable
    for i in agents.implementations():
        host = resolve_runnable(i["runnable"])
        cls = host.agent_class(i["kind"])                       # the class a process for this kind really becomes
        assert f"{cls.__module__}:{cls.__name__}" == i["cls"], i["kind"]
        assert cls.__bases__[0].__name__ == i["base"], i["kind"]
        assert cls.about == i["about"], i["kind"]               # the class says it itself (and so does its registry entry)
        assert i["build"] == (host.executable or "bootagents"), i["kind"]


def test_the_implementations_list_the_roles_of_each_kind():
    by_kind = {i["kind"]: i["roles"] for i in agents.implementations()}
    assert sorted(r for roles in by_kind.values() for r in roles) == sorted(skills.names())
    assert "word_counter" in by_kind["plain"] and "lead" in by_kind["loop"] and by_kind["sql"] == ["sql"]
    assert by_kind["api"] == ["api_reader"] and by_kind["files"] == ["file_reader"]
