"""Tests for the bootagents-send command: argument handling, and real runs against live agent processes."""
import asyncio, contextlib, io, json, subprocess, sys
import pytest
from bootagents.dummy import Dummy
from bootagents.send import Send
from bootagents.worker import Worker
from functions.core.agent import wait_for_card
from functions.core.runnable import free_port


# ---------------------------------------------------------------- arguments

def test_a_port_becomes_a_local_url_and_the_words_are_the_task():
    s = Send.from_argv(["9400", "hello", "there"])
    assert (s.url, s.task, s.quiet) == ("http://127.0.0.1:9400", "hello there", False)


def test_a_full_url_is_used_as_given():
    assert Send.from_argv(["http://example.test:81/", "x"]).url == "http://example.test:81"


def test_quiet_flag():
    assert Send.from_argv(["9400", "x", "-q"]).quiet is True


def test_the_task_is_read_from_stdin_when_none_is_given(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("from stdin\n"))
    assert Send.from_argv(["9400"]).task == "from stdin"
    monkeypatch.setattr(sys, "stdin", io.StringIO("again\n"))
    assert Send.from_argv(["9400", "-"]).task == "again"


def test_a_byte_order_mark_from_a_powershell_pipe_is_dropped(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("﻿piped task\r\n"))
    assert Send.from_argv(["9400"]).task == "piped task"


@pytest.mark.parametrize("argv", [[], ["notaport", "x"], ["9400", " "]])
def test_bad_arguments_are_refused(argv, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(SystemExit) as e:
        Send.from_argv(argv)
    assert e.value.code == 2


# ---------------------------------------------------------------- against real agents

@contextlib.contextmanager
def agent(runnable, role, tmp_path, monkeypatch):
    """A real agent process (offline stand-in), up and answering; yields its port."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    port = free_port()
    proc = runnable.popen(role, port)
    try:
        asyncio.run(wait_for_card(port, proc))
        yield port
    finally:
        proc.terminate(); proc.wait(timeout=10)


def send(*args, stdin=""):
    """Run `bootagents-send` as a process, as a user would; returns the CompletedProcess."""
    return subprocess.run([sys.executable, "-m", "bootagents.send", *map(str, args)], input=stdin,
                          capture_output=True, text=True, timeout=90)


def test_sends_a_task_and_prints_only_the_result_on_stdout(tmp_path, monkeypatch):
    with agent(Dummy, "dummy", tmp_path, monkeypatch) as port:
        r = send(port, "hello there")
    assert r.returncode == 0
    assert json.loads(r.stdout) == {"echo": "hello there", "length": 11}
    assert r.stdout.count("\n") == 1                                  # nothing but the result, so it can be piped
    assert "[dummy] running handlers.dummy:dummy_echo" in r.stderr    # the agent's log goes to stderr


def test_quiet_hides_the_agents_log_lines(tmp_path, monkeypatch):
    with agent(Dummy, "dummy", tmp_path, monkeypatch) as port:
        r = send(port, "hi", "-q")
    assert r.returncode == 0 and "[dummy]" not in r.stderr and json.loads(r.stdout)["echo"] == "hi"


def test_the_task_can_be_piped_in(tmp_path, monkeypatch):
    with agent(Dummy, "dummy", tmp_path, monkeypatch) as port:
        r = send(port, stdin="piped text\n")
    assert r.returncode == 0 and json.loads(r.stdout)["echo"] == "piped text"


def test_a_question_from_the_agent_is_answered_from_stdin(tmp_path, monkeypatch):
    with agent(Worker, "critic", tmp_path, monkeypatch) as port:
        r = send(port, "suggest which database to pick", stdin="it must be free\n")
    assert r.returncode == 0
    assert "it must be free" in r.stdout                              # the answer reached the agent and shaped its result
    assert "? " in r.stderr and "constraints" in r.stderr             # the question was shown to the human


def test_a_failed_task_exits_with_1_and_says_why(tmp_path, monkeypatch):
    with agent(Worker, "note_editor", tmp_path, monkeypatch) as port:
        r = send(port, "just words")                                  # this agent needs a JSON object
    assert r.returncode == 1 and r.stdout == ""
    assert "FAILED" in r.stderr and "JSON object with the fields: id, text" in r.stderr


def test_no_agent_on_the_port_exits_with_2_and_a_hint():
    r = send(free_port(), "hello")
    assert r.returncode == 2 and r.stdout == ""
    assert "no agent answering" in r.stderr and "bootagents-dummy" in r.stderr
