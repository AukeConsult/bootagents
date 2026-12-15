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
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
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


def test_the_file_in_the_current_directory_is_loaded(clean):
    (clean / ".env").write_text("ANTHROPIC_API_KEY=test-key-1\nANTHROPIC_MODEL=claude-x\n")
    assert env.load() == clean / ".env"
    assert os.environ["ANTHROPIC_API_KEY"] == "test-key-1" and os.environ["ANTHROPIC_MODEL"] == "claude-x"
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"):
        os.environ.pop(name)


def test_the_project_root_is_used_when_the_current_directory_has_none(clean):
    (env.ROOT / ".env").write_text("ANTHROPIC_MODEL=from-root\n")
    assert env.load() == env.ROOT / ".env" and os.environ.pop("ANTHROPIC_MODEL") == "from-root"


def test_a_variable_that_is_already_set_wins_over_the_file(clean, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_MODEL", "from-terminal")
    (clean / ".env").write_text("ANTHROPIC_MODEL=from-file\n")
    env.load()
    assert os.environ["ANTHROPIC_MODEL"] == "from-terminal"


def test_a_blank_value_in_the_file_sets_nothing(clean):
    (clean / ".env").write_text("ANTHROPIC_API_KEY=\n")
    env.load()
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_bootagents_env_names_the_file_to_use(clean, monkeypatch, tmp_path):
    (clean / ".env").write_text("ANTHROPIC_MODEL=ignored\n")
    other = tmp_path / "elsewhere.env"; other.write_text("ANTHROPIC_MODEL=named\n")
    monkeypatch.setenv(env.PATH_VAR, str(other))
    assert env.load() == other and os.environ.pop("ANTHROPIC_MODEL") == "named"


def test_the_switch_turns_loading_off(clean, monkeypatch):
    (clean / ".env").write_text("ANTHROPIC_API_KEY=test-key-1\n")
    monkeypatch.setenv(env.DISABLE, "1")
    assert env.load() is None and "ANTHROPIC_API_KEY" not in os.environ


def test_no_file_or_an_unreadable_file_is_not_an_error(clean):
    assert env.load() is None
    (clean / ".env").write_bytes(b"\xff\xfe\x00bad bytes \x80\x81")
    assert env.load() is None


def test_the_test_suite_itself_runs_with_loading_off():
    assert os.environ.get(env.DISABLE) == "1"                                  # set in tests/conftest.py


def test_a_new_process_picks_up_the_file_and_the_example_file_is_inert(tmp_path):
    """What an agent process does: starts in a folder with a .env, with the switch not set, and is live."""
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=placeholder-not-a-real-key\nANTHROPIC_MODEL=claude-from-file\n")
    child = {k: v for k, v in os.environ.items() if k not in (env.DISABLE, "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")}
    code = "import functions.llm as l; print(l.LIVE, l.MODEL)"
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, env=child, capture_output=True, text=True)
    assert out.stdout.strip() == "True claude-from-file", out.stderr
    (tmp_path / ".env").unlink()
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, env={**child, env.PATH_VAR: str(env.ROOT / ".env.example")},
                         capture_output=True, text=True)
    assert out.stdout.strip() == "False claude-sonnet-5-5", out.stderr       # the example has no key and no active settings
