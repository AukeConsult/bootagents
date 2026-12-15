"""Tests for functions.runnable.Runnable and the runnables built on it."""
import sys
import pytest
from functions import runnable
from functions.runnable import Runnable


class Echo(Runnable):
    ran = []

    def __init__(self, *args): self.args = args
    @classmethod
    def from_argv(cls, argv): return cls(*argv)
    def run(self): Echo.ran.append(self.args)


def test_cannot_instantiate_without_run():
    with pytest.raises(TypeError):
        Runnable()


def test_main_builds_from_argv_and_runs():
    Echo.ran.clear()
    Echo.main(["a", "b"])
    assert Echo.ran == [("a", "b")]


def test_main_defaults_to_sys_argv(monkeypatch):
    Echo.ran.clear()
    monkeypatch.setattr(sys, "argv", ["prog", "x"])
    Echo.main()
    assert Echo.ran == [("x",)]


def test_popen_runs_the_class_module_as_a_process(monkeypatch):
    calls = []
    monkeypatch.setattr(runnable.subprocess, "Popen", lambda cmd: calls.append(cmd) or "proc")
    assert Echo.popen("role", 9301) == "proc"
    assert calls == [[sys.executable, "-m", Echo.__module__, "role", "9301"]]


def test_popen_resolves_the_module_name_inside_a_python_dash_m_process(monkeypatch):
    """In `python -m pkg.mod` the class's module is __main__; popen must still start `pkg.mod`."""
    import types
    calls = []
    monkeypatch.setattr(runnable.subprocess, "Popen", lambda cmd: calls.append(cmd))
    monkeypatch.setattr(sys.modules["__main__"], "__spec__", types.SimpleNamespace(name="pkg.mod"), raising=False)
    Main = type("Main", (Runnable,), {"run": lambda self: None, "__module__": "__main__"})
    Main.popen("x")
    assert calls == [[sys.executable, "-m", "pkg.mod", "x"]]


def test_popen_refuses_when_run_as_a_plain_script(monkeypatch):
    monkeypatch.setattr(sys.modules["__main__"], "__spec__", None, raising=False)
    Main = type("Main", (Runnable,), {"run": lambda self: None, "__module__": "__main__"})
    with pytest.raises(RuntimeError):
        Main.popen()


def test_all_bootagents_runnables_share_the_base_class():
    from bootagents.demo import Demo
    from bootagents.lead import Lead
    from bootagents.monitor import Monitor
    from bootagents.worker import Worker
    for cls in (Demo, Lead, Monitor, Worker):
        assert issubclass(cls, Runnable)


def test_worker_from_argv():
    from bootagents.worker import Worker
    w = Worker.from_argv(["critic", "9400"])
    assert (w.role, w.port) == ("critic", 9400)


def test_demo_from_argv_defaults():
    from bootagents.demo import Demo, DEFAULT_REQUEST
    assert Demo.from_argv([]).request == DEFAULT_REQUEST
    assert Demo.from_argv(["hi"]).request == "hi"
