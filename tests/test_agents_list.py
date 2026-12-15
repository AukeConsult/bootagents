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
