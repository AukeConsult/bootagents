"""Tests for functions.env: settings from a .env file."""
import os
import subprocess
import sys

import pytest

from functions import env


@pytest.fixture
def clean(monkeypatch, tmp_path):
    """No .env switch off, no settings set, and the project root pointed at an empty folder, so the real .env is never read."""
    monkeypatch.delenv(env.DISABLE, raising=False)
    monkeypatch.delenv(env.PATH_VAR, raising=False)
    monkeypatch.delenv(env.MODEL_VAR, raising=False)
    for name in ("BOOTAGENTS_SERVICE_ID", "A2A_REGISTRY", "LLM_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "root"; root.mkdir()
    monkeypatch.setattr(env, "ROOT", root)
    work = tmp_path / "work"; work.mkdir()
    monkeypatch.chdir(work)
    return work


def test_parse_reads_names_and_values():
    assert env.parse("A=1\nB = two words \nC=\n") == {"A": "1", "B": "two words", "C": ""}


def test_parse_skips_comments_blank_lines_and_lines_that_are_not_settings():
    assert env.parse("# note\n\n  # indented note\njust words\n=novalue\n1BAD=x\nGOOD=y\n") == {"GOOD": "y"}


def test_parse_accepts_export_quotes_and_trailing_comments():
    text = 'export A=1\nB="quoted # not a comment"\nC=\'single\'\nD=plain # a comment\nE=has#hash\n'
    assert env.parse(text) == {"A": "1", "B": "quoted # not a comment", "C": "single", "D": "plain", "E": "has#hash"}


def test_parse_keeps_equals_signs_in_the_value_and_ignores_a_byte_order_mark():
    assert env.parse("﻿KEY=a=b==\n") == {"KEY": "a=b=="}


def test_only_the_programs_own_settings_reach_the_environment(clean):
    (clean / ".env").write_text("BOOTAGENTS_SERVICE_ID=svc-1\nLLM_KEY=test-key-1\nDEMO_TOKEN=abcdef\nLLM_MODEL=claude-x\n")
    assert env.load() == clean / ".env"
    assert os.environ.pop("BOOTAGENTS_SERVICE_ID") == "svc-1"
    assert not {"LLM_KEY", "DEMO_TOKEN", "LLM_MODEL"} & set(os.environ)                # values are not inherited by children
    assert env.values() == {"llm_key": "test-key-1", "demo_token": "abcdef", "llm_model": "claude-x"}
    assert env.value("LLM_Model") == "claude-x" and env.value("bootagents_service_id") == "" and env.value("absent") == ""


def test_the_project_root_is_used_when_the_current_directory_has_none(clean):
    (env.ROOT / ".env").write_text("LLM_MODEL=from-root\n")
    assert env.load() == env.ROOT / ".env" and env.value("llm_model") == "from-root"


def test_values_are_read_from_the_file_when_they_are_needed_and_a_blank_one_is_not_set(clean):
    (clean / ".env").write_text("CRM_URL=https://one.example\nBLANK=\n")
    assert env.values() == {"crm_url": "https://one.example"}
    (clean / ".env").write_text("CRM_URL=https://two.example\n")
    assert env.value("crm_url") == "https://two.example"


def test_a_variable_that_is_already_set_wins_over_the_file(clean, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "from-terminal")
    (clean / ".env").write_text("BOOTAGENTS_SERVICE_ID=from-file\n")
    env.load()
    assert os.environ["BOOTAGENTS_SERVICE_ID"] == "from-terminal"


def test_the_environment_is_never_a_source_of_values(clean, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "from-the-shell")
    (clean / ".env").write_text("OTHER=x\n")
    assert env.value("demo_token") == ""


def test_a_blank_value_in_the_file_sets_nothing(clean):
    (clean / ".env").write_text("BOOTAGENTS_SERVICE_ID=\n")
    env.load()
    assert "BOOTAGENTS_SERVICE_ID" not in os.environ


def test_bootagents_env_names_the_file_to_use(clean, monkeypatch, tmp_path):
    (clean / ".env").write_text("LLM_MODEL=ignored\n")
    other = tmp_path / "elsewhere.env"; other.write_text("LLM_MODEL=named\n")
    monkeypatch.setenv(env.PATH_VAR, str(other))
    assert env.load() == other and env.value("llm_model") == "named"
    monkeypatch.setenv(env.DISABLE, "1")                                        # a named file is used with the search off
    assert env.value("llm_model") == "named"


def test_the_switch_turns_loading_off(clean, monkeypatch):
    (clean / ".env").write_text("LLM_KEY=test-key-1\n")
    monkeypatch.setenv(env.DISABLE, "1")
    assert env.load() is None and env.values() == {}
    with pytest.raises(ValueError, match="no .env file"):
        env.set_values({"llm_key": "x"})


def test_a_second_file_gives_only_the_model_settings_and_the_own_file_wins(clean, monkeypatch, tmp_path):
    model = tmp_path / "model.env"
    model.write_text("LLM_KEY=k1\nLLM_KEY_SALES=k2\nLLM_MODEL=theirs\nDEMO_TOKEN=not-taken\n")
    (clean / ".env").write_text("LLM_MODEL=mine\n")
    monkeypatch.setenv(env.MODEL_VAR, str(model))
    assert env.values() == {"llm_key": "k1", "llm_key_sales": "k2", "llm_model": "mine"}


def test_setting_a_value_keeps_every_other_line(clean):
    path = clean / ".env"
    path.write_text("# my values\nexport CRM_URL=https://one.example  # the api\nOTHER=1\nOTHER=2\nGONE=x\n")
    env.set_values({"crm_url": "https://two.example", "other": "3", "gone": None, "new_one": "n", "absent": None})
    assert path.read_text().splitlines() == ["# my values", "CRM_URL=https://two.example", "OTHER=3", "NEW_ONE=n"]
    assert not list(clean.glob("*.tmp"))


@pytest.mark.parametrize("value", ["plain", "has #hash", "a=b", '"quoted"', "'single'", "  padded  ", 'say "hi"', "x" * 4000])
def test_a_value_is_read_back_exactly_as_it_was_set(clean, value):
    (clean / ".env").write_text("")
    env.set_values({"v": value})
    assert env.value("v") == value


@pytest.mark.parametrize("name,value", [("bootagents_works", "x"), ("A2A_REGISTRY", "x"), ("llm_core_api_key", "x"),
                                        ("bad name", "x"), ("1x", "x"), ("ok", "two\nlines-SECRET"), ("ok", "   "),
                                        ("ok", "SECRET" * 900), ("ok", 5)])
def test_what_cannot_be_set_is_refused_without_repeating_the_value(clean, name, value):
    (clean / ".env").write_text("A=1\n")
    with pytest.raises(ValueError) as e:
        env.set_values({"a": "2", name: value})
    assert "SECRET" not in str(e.value) and (clean / ".env").read_text() == "A=1\n"      # all or nothing


def test_no_file_or_an_unreadable_file_is_not_an_error(clean):
    assert env.load() is None
    (clean / ".env").write_bytes(b"\xff\xfe\x00bad bytes \x80\x81")
    assert env.load() is None


def test_the_test_suite_itself_runs_with_loading_off():
    assert os.environ.get(env.DISABLE) == "1"                                  # set in tests/conftest.py


def test_a_new_process_picks_up_the_file_and_the_example_file_is_inert(tmp_path):
    """What an agent process does: starts in a folder with a .env, with the switch not set, and is live."""
    (tmp_path / ".env").write_text("LLM_KEY=placeholder-not-a-real-key\nLLM_MODEL=claude-from-file\n")
    child = {k: v for k, v in os.environ.items() if k not in (env.DISABLE, env.PATH_VAR, env.MODEL_VAR)}
    code = "import functions.llm as l, os; print(l.configured(), l.model('critic'), 'LLM_KEY' in os.environ)"
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, env=child, capture_output=True, text=True)
    assert out.stdout.strip() == "True claude-from-file False", out.stderr
    (tmp_path / ".env").unlink()
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, env={**child, env.PATH_VAR: str(env.ROOT / ".env.example")},
                         capture_output=True, text=True)
    assert out.stdout.strip() == "False claude-sonnet-5-5 False", out.stderr       # the example has no key
