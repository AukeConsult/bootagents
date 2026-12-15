"""Tests for the tools registry (functions.tools)."""
import asyncio, json, time
import pytest
from functions import tools
from functions.tools import tool

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}, "n": {"type": "integer"}}, "required": ["text"]}


@tool("t_echo", "Echo the text n times.", SCHEMA)
def t_echo(text, n=1):
    return text * n

@tool("t_data", "Return structured data.")
def t_data():
    return {"ok": True, "items": [1, 2]}

@tool("t_slow", "Sleep.", {"type": "object", "properties": {}})
def t_slow():
    time.sleep(0.5)
    return "late"

@tool("t_pair", "Needs two fields.",
      {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a", "b"]})
def t_pair(a, b):
    return a + b


def run(t, args):
    return asyncio.run(tools.run(t, args))


def test_decorator_registers_and_attaches_the_tool():
    assert tools.get("t_echo") is t_echo.tool and t_echo.tool.name == "t_echo"


def test_spec_is_what_the_llm_api_wants():
    assert t_echo.tool.spec() == {"name": "t_echo", "description": "Echo the text n times.", "input_schema": SCHEMA}


def test_unknown_tool_lists_the_registered_ones():
    with pytest.raises(ValueError, match="unknown tool 'nope'.*t_echo"):
        tools.get("nope")


def test_registering_a_name_twice_from_different_functions_fails():
    with pytest.raises(ValueError, match="already registered"):
        @tool("t_echo", "again")
        def other(): ...


def test_ensure_loaded_registers_the_handlers_package():
    tools.ensure_loaded()
    assert {"note_add", "note_update", "note_search", "note_list", "word_stats"} <= set(tools._REGISTRY)


def test_resolve_handler_finds_a_registered_function():
    assert tools.resolve_handler("handlers.text:word_stats").name == "word_stats"


def test_resolve_handler_rejects_functions_that_are_not_registered():
    with pytest.raises(ValueError, match="not a function registered"):
        tools.resolve_handler("json:dumps")
    with pytest.raises(ValueError):
        tools.resolve_handler("handlers.text:missing")


def test_validate_accepts_good_input_and_reports_every_problem():
    assert tools.validate({"text": "x", "n": 2}, SCHEMA) == []
    errors = tools.validate({"n": "two", "extra": 1}, SCHEMA)
    assert "missing field 'text'" in errors and "unknown field 'extra'" in errors and "field 'n' must be integer" in errors


def test_validate_does_not_treat_booleans_as_numbers():
    assert tools.validate({"text": "x", "n": True}, SCHEMA) == ["field 'n' must be integer"]


def test_validate_requires_an_object():
    assert tools.validate("text", SCHEMA) == ["input must be a JSON object"]


def test_run_returns_strings_as_they_are_and_data_as_json():
    assert run(t_echo.tool, {"text": "ab", "n": 2}) == "abab"
    assert json.loads(run(t_data.tool, {})) == {"ok": True, "items": [1, 2]}


def test_run_rejects_bad_input_before_calling_the_function():
    with pytest.raises(ValueError, match="bad input for t_echo.*missing field 'text'"):
        run(t_echo.tool, {})


def test_run_times_out(monkeypatch):
    monkeypatch.setattr(tools, "TIMEOUT", 0.05)
    with pytest.raises(TimeoutError, match="t_slow did not finish"):
        run(t_slow.tool, {})


def test_task_text_goes_into_the_single_required_string_field():
    assert tools.args_from_task(t_echo.tool, "hello there") == {"text": "hello there"}


def test_task_that_is_a_json_object_is_used_as_the_arguments():
    assert tools.args_from_task(t_pair.tool, '{"a": "x", "b": "y"}') == {"a": "x", "b": "y"}
    assert tools.args_from_task(t_echo.tool, '{"text": "hi", "n": 3}') == {"text": "hi", "n": 3}


def test_task_for_a_multi_field_function_must_be_json():
    with pytest.raises(ValueError, match="JSON object with the fields: a, b"):
        tools.args_from_task(t_pair.tool, "just words")


def test_function_with_no_required_fields_ignores_the_task_text():
    assert tools.args_from_task(t_data.tool, "anything") == {}
