"""Tests for functions.core.runnable.Runnable and the runnables built on it."""
import os, subprocess, sys, types
import pytest
from functions.core import runnable
from functions.core.runnable import Runnable


class Echo(Runnable):
    ran = []

    def __init__(self, *args):
        super().__init__()
        self.args = args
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


def test_label_defaults_to_the_lowercase_class_name():
    assert Echo().label == "echo"


def test_log_formats_with_label_and_depth_and_keeps_lines():
    e = Echo()
    e.depth = 1
    assert e.log("hi") == "  [echo] hi"
    assert e.record("raw line") == "raw line"
    assert list(e.logs) == ["  [echo] hi", "raw line"]


def test_log_buffer_is_bounded_and_per_instance():
    a, b = Echo(), Echo()
    for i in range(80): a.log(str(i))
    assert len(a.logs) == a.logs.maxlen == 50 and len(b.logs) == 0


def test_context_parser_knows_the_context_flags():
    p = Runnable.context_parser()
    assert vars(p.parse_args([])) == {"depth": 0, "budget": runnable.MAX_AGENTS, "parent_port": None}
    a = p.parse_args(["--depth", "2", "--budget", "3", "--parent-port", "9300"])
    assert (a.depth, a.budget, a.parent_port) == (2, 3, 9300)


def test_spawn_child_passes_context_one_level_deeper(monkeypatch):
    calls = []
    monkeypatch.setattr(runnable.subprocess, "Popen", lambda cmd: calls.append(cmd) or "proc")
    parent = Echo()
    parent.port, parent.depth = 9300, 1
    assert parent.spawn_child(Echo, "researcher", port=9401, budget=5) == "proc"
    assert calls == [[sys.executable, "-m", Echo.__module__, "researcher", "9401",
                      "--depth", "2", "--budget", "5", "--parent-port", "9300", "--parent-pid", str(os.getpid())]]


def test_stop_terminates_waits_and_kills_stragglers():
    class P:
        def __init__(self, hangs): self.hangs, self.events = hangs, []
        def terminate(self): self.events.append("terminate")
        def wait(self, timeout):
            self.events.append("wait")
            if self.hangs: raise TimeoutError
        def kill(self): self.events.append("kill")
    ok, stuck = P(False), P(True)
    Runnable.stop([ok, stuck])
    assert ok.events == ["terminate", "wait"] and stuck.events == ["terminate", "wait", "kill"]


def test_main_watches_the_parent_when_there_is_one(monkeypatch):
    watched = []
    monkeypatch.setattr(runnable, "watch_parent", watched.append)
    class Child(Echo):
        parent_port = 9300
    Echo.ran.clear()
    Child.main([])
    assert watched == [9300] and Echo.ran == [()]
    watched.clear(); Echo.main([])
    assert watched == []


def test_watch_parent_exits_after_repeated_misses():
    import threading
    dead = threading.Event()
    runnable.watch_parent(1, interval=0.01, misses=3, check=lambda: False, on_dead=dead.set)
    assert dead.wait(2)


def test_watch_parent_stays_alive_while_the_parent_answers():
    import threading
    dead = threading.Event()
    runnable.watch_parent(1, interval=0.01, misses=3, check=lambda: True, on_dead=dead.set)
    assert not dead.wait(0.2)


def test_main_hands_the_watch_the_parents_process_and_takes_it_off_the_command_line(monkeypatch):
    watched = []
    monkeypatch.setattr(runnable, "watch_parent", lambda port, **more: watched.append((port, more)))
    class Child(Echo):
        parent_port = 9300
    Echo.ran.clear()
    Child.main(["--parent-pid", "4321"])
    assert watched == [(9300, {"pid": 4321})] and Echo.ran == [()]


def test_a_new_process_on_the_parents_port_is_not_the_parent(monkeypatch):
    import threading
    gone = subprocess.Popen([sys.executable, "-c", "pass"]); gone.wait(30)
    monkeypatch.setattr(runnable.httpx, "get", lambda url, timeout: types.SimpleNamespace(status_code=200))   # it answers
    dead, alive = threading.Event(), threading.Event()
    runnable.watch_parent(1, interval=0.01, pid=gone.pid, on_dead=dead.set)
    runnable.watch_parent(1, interval=0.01, pid=os.getpid(), on_dead=alive.set)
    assert dead.wait(5) and not alive.wait(0.2)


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
    from client.demo import Demo
    from bootagents.lead import Lead
    from client.monitor import Monitor
    from bootagents.worker import Worker
    for cls in (Demo, Lead, Monitor, Worker):
        assert issubclass(cls, Runnable)


def test_worker_from_argv():
    from bootagents.worker import Worker
    w = Worker.from_argv(["critic", "9400"])
    assert (w.role, w.port) == ("critic", 9400)


def test_demo_from_argv_defaults():
    from client.demo import Demo, DEFAULT_REQUEST
    assert Demo.from_argv([]).request == DEFAULT_REQUEST
    assert Demo.from_argv(["hi"]).request == "hi"
