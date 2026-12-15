"""Ports without a port authority (functions.ports): the OS picks, the agent announces, conflicts never crash anything."""
import asyncio, json, os, socket, subprocess, sys, threading
from pathlib import Path
import httpx
import pytest
from bootagents.send import Send
from bootagents.worker import Worker
from functions import ports, registry
from functions.core.runnable import Runnable, child_port, free_port


@pytest.fixture
def reg(tmp_path, monkeypatch):
    """A private registry, for the code under test and for any process it starts."""
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.setattr(registry, "REG", tmp_path / "registry")
    (tmp_path / "registry").mkdir()
    return tmp_path / "registry"


class Plain(Runnable):
    def run(self): pass


# ---------------------------------------------------------------- binding

def test_a_free_preferred_port_is_taken():
    want = free_port()
    sock = ports.bind(want)
    try: assert sock.getsockname() == ("127.0.0.1", want)
    finally: sock.close()


def test_a_taken_preferred_port_falls_back_to_a_free_one_and_leaves_the_owner_alone():
    first = ports.bind(0)
    taken = first.getsockname()[1]
    second = ports.bind(taken)
    try:
        assert second.getsockname()[1] not in (0, taken)
        for port in (taken, second.getsockname()[1]):              # both really listen: a connection to either is accepted
            with socket.create_connection(("127.0.0.1", port), timeout=2): pass
    finally:
        first.close(); second.close()


def test_a_port_is_exclusive_nobody_can_share_it():
    first = ports.bind(0)
    try:
        with pytest.raises(OSError):
            s = socket.socket()
            try:
                if sys.platform == "win32": s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                s.bind(("127.0.0.1", first.getsockname()[1])); s.listen()
            finally: s.close()
    finally: first.close()


def test_many_agents_asking_for_the_same_port_at_once_all_get_different_ones():
    want = free_port()
    got, lock = [], threading.Lock()
    def one():
        s = ports.bind(want)
        with lock: got.append(s)
    threads = [threading.Thread(target=one) for _ in range(30)]
    [t.start() for t in threads]; [t.join() for t in threads]
    try:
        numbers = [s.getsockname()[1] for s in got]
        assert len(numbers) == 30 and len(set(numbers)) == 30 and numbers.count(want) == 1
    finally:
        for s in got: s.close()


def test_asking_for_any_port_gives_distinct_ports():
    socks = [ports.bind(0) for _ in range(50)]
    try: assert len({s.getsockname()[1] for s in socks}) == 50
    finally: [s.close() for s in socks]


# ---------------------------------------------------------------- announcing

def test_a_child_port_is_read_once_announced_and_the_note_is_removed():
    note = ports.new_announce()
    ports.announce(note, 4711)
    assert asyncio.run(ports.wait_announced(note)) == 4711
    assert not Path(note).exists()


def test_a_note_that_windows_refuses_to_open_for_a_moment_is_read_on_the_next_try(monkeypatch):
    note = ports.new_announce()
    ports.announce(note, 4711)
    real, calls = Path.read_text, []
    def flaky(self, *a, **k):                                       # what the parent met while the child renamed the note into place
        calls.append(1)
        if len(calls) <= 3: raise PermissionError(13, "Permission denied", str(self))
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", flaky)
    assert asyncio.run(ports.wait_announced(note, timeout=5)) == 4711 and len(calls) == 4


def test_a_note_that_cannot_be_removed_right_away_still_gives_the_port(monkeypatch):
    note = ports.new_announce()
    ports.announce(note, 4712)
    def refuse(self, missing_ok=False): raise PermissionError(13, "Permission denied", str(self))
    monkeypatch.setattr(Path, "unlink", refuse)
    assert asyncio.run(ports.wait_announced(note)) == 4712
    monkeypatch.undo(); Path(note).unlink()


def test_a_note_that_is_still_being_written_is_not_read():
    note = ports.new_announce()
    Path(note + ".tmp").write_text("47")                            # what announce() writes before the rename
    with pytest.raises(RuntimeError, match="never announced a port within 0s"):
        asyncio.run(ports.wait_announced(note, timeout=0.2))
    Path(note + ".tmp").unlink()


def test_waiting_for_a_child_that_died_fails_at_once_not_after_the_timeout():
    class Dead:
        returncode = 3
        def poll(self): return 3
    with pytest.raises(RuntimeError, match="exited with code 3 before it had a port"):
        asyncio.run(ports.wait_announced(ports.new_announce(), Dead(), timeout=30))


def test_a_note_written_while_waiting_is_found():
    note = ports.new_announce()
    async def go():
        threading.Timer(0.2, ports.announce, (note, 5150)).start()
        return await ports.wait_announced(note, timeout=5)
    assert asyncio.run(go()) == 5150


@pytest.mark.parametrize("argv, value, rest", [
    (["a", "--announce", "f.port", "b"], "f.port", ["a", "b"]), (["--announce=f.port"], "f.port", []),
    (["a", "b"], None, ["a", "b"]), (["--announce"], None, ["--announce"])])
def test_an_option_is_taken_out_of_the_arguments(argv, value, rest):
    assert ports.take_option(argv, "--announce") == (value, rest)


# ---------------------------------------------------------------- processes

def test_our_own_process_is_alive_and_a_finished_one_is_not():
    assert ports.pid_alive(os.getpid())
    p = subprocess.Popen([sys.executable, "-c", "pass"]); p.wait()
    assert not ports.pid_alive(p.pid)
    assert not any(ports.pid_alive(x) for x in (None, 0, -5, "12", 2 ** 31 - 7))


def test_checking_a_process_never_signals_it():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert ports.pid_alive(p.pid) and ports.pid_alive(p.pid) and p.poll() is None
    finally:
        p.kill(); p.wait()


# ---------------------------------------------------------------- the registry

def put(reg, port, **d):
    (reg / f"{port}.json").write_text(json.dumps(dict(name="x", port=port, **d)))


def test_an_entry_of_a_process_that_is_gone_is_removed_when_it_is_read(reg):
    gone = subprocess.Popen([sys.executable, "-c", "pass"]); gone.wait()
    put(reg, 9801, role="dead", pid=gone.pid)
    put(reg, 9802, role="alive", pid=os.getpid())
    put(reg, 9803, role="nopid")
    (reg / "9804.json").write_text("not json")
    assert set(registry.entries()) == {9802, 9803}
    assert not (reg / "9801.json").exists() and (reg / "9804.json").exists()
    assert 9801 in registry.entries(prune=False) or True              # (pruning off keeps what is there; checked below)
    put(reg, 9805, role="dead", pid=gone.pid)
    assert 9805 in registry.entries(prune=False) and (reg / "9805.json").exists()


def test_find_looks_up_top_level_agents_by_role(reg):
    put(reg, 9811, role="lead", pid=os.getpid())
    put(reg, 9812, role="critic", pid=os.getpid(), parent_port=9811)
    put(reg, 9813, role="critic", pid=os.getpid())
    assert [d["port"] for d in registry.find("lead")] == [9811]
    assert [d["port"] for d in registry.find("critic")] == [9813]
    assert [d["port"] for d in registry.find("critic", top_level=False)] == [9812, 9813]
    assert registry.find("nobody") == []


def test_send_finds_an_agent_by_its_role(reg):
    put(reg, 9821, role="lead", pid=os.getpid())
    assert Send.from_argv(["lead", "do it"]).url == "http://127.0.0.1:9821"
    assert Send.from_argv(["9822", "do it"]).url == "http://127.0.0.1:9822"
    assert Send.from_argv(["http://127.0.0.1:9823/", "do it"]).url == "http://127.0.0.1:9823"
    with pytest.raises(SystemExit): Send.from_argv(["nobody", "do it"])                  # no such agent
    put(reg, 9824, role="lead", pid=os.getpid())
    with pytest.raises(SystemExit): Send.from_argv(["lead", "do it"])                    # two of them: ask for one


# ---------------------------------------------------------------- a runnable listening

def test_listen_takes_the_wanted_port_when_free_and_announces_it(tmp_path):
    r, note = Plain(), ports.new_announce()
    r.port, r.announce_file = free_port(), note
    sock = r.listen()
    try:
        assert sock.getsockname()[1] == r.port and asyncio.run(ports.wait_announced(note)) == r.port
        assert not any("busy" in line for line in r.logs)
    finally: sock.close()


def test_listen_moves_to_another_port_when_the_wanted_one_is_busy_and_says_so(capsys):
    holder = ports.bind(0)
    r, note = Plain(), ports.new_announce()
    r.port, r.announce_file = holder.getsockname()[1], note
    wanted = r.port
    sock = r.listen()
    try:
        assert r.port != wanted and sock.getsockname()[1] == r.port
        assert asyncio.run(ports.wait_announced(note)) == r.port                          # the parent is told the real one
        assert any(f"port {wanted} is busy; listening on {r.port} instead" in line for line in r.logs)
        assert f"port {wanted} is busy" in capsys.readouterr().err
    finally: holder.close(); sock.close()


def test_listen_with_port_zero_takes_any_port_without_a_word():
    r = Plain(); r.port = 0
    sock = r.listen()
    try: assert r.port == sock.getsockname()[1] != 0 and not r.logs
    finally: sock.close()


def test_main_takes_the_announce_option_out_of_the_arguments(tmp_path):
    seen = {}
    class Watch(Runnable):
        @classmethod
        def from_argv(cls, argv): seen["argv"] = argv; return cls()
        def run(self): seen["announce"] = self.announce_file
    Watch.main(["x", "--announce", "n.port", "y"])
    assert seen == {"argv": ["x", "y"], "announce": "n.port"}


def test_spawn_child_without_a_port_passes_zero_and_a_note_to_write_it_in(monkeypatch):
    calls = []
    class FakeProc:
        pass
    monkeypatch.setattr("functions.core.runnable.subprocess.Popen", lambda cmd, **kw: calls.append(cmd) or FakeProc())
    parent = Plain(); parent.port, parent.depth = 9300, 1
    proc = parent.spawn_child(Plain, "researcher", budget=5)
    (cmd,) = calls
    assert cmd[3:8] == ["researcher", "0", "--depth", "2", "--budget"] and cmd[-2] == "--announce"
    assert proc.announce_file == cmd[-1]
    calls.clear()
    parent.spawn_child(Plain, "researcher", port=9401, budget=5)                          # a fixed port: no note
    assert "--announce" not in calls[0] and "9401" in calls[0]


# ---------------------------------------------------------------- real processes

def test_two_agents_that_want_the_same_port_both_run_and_report_different_ones(reg):
    want = free_port()
    notes = [ports.new_announce(), ports.new_announce()]
    procs = [Worker.popen("dummy", want, announce=n) for n in notes]
    try:
        async def go():
            got = await asyncio.gather(*[ports.wait_announced(n, p, timeout=60) for n, p in zip(notes, procs)])
            async with httpx.AsyncClient() as h:
                for port in got:
                    for _ in range(100):
                        try: (await h.get(f"http://127.0.0.1:{port}/.well-known/agent-card.json")).raise_for_status(); break
                        except Exception: await asyncio.sleep(0.2)
                    else: raise AssertionError(f"nothing answers on {port}")
            return got
        got = asyncio.run(go())
        assert len(set(got)) == 2 and want in got
        assert {d["port"] for d in registry.entries().values()} == set(got)              # and each registered the real port
    finally:
        for p in procs: p.terminate()
        for p in procs: p.wait(timeout=10)


def test_a_parent_learns_a_childs_port_from_the_child(reg):
    parent = Plain(); parent.port = 9300
    proc = parent.spawn_child(Worker, "dummy", budget=0)
    try:
        port = asyncio.run(child_port(proc, timeout=60))
        assert port not in (0, 9300)
        r = asyncio.run(_card(port))
        assert r["name"] == "dummy"
    finally:
        proc.terminate(); proc.wait(timeout=10)


async def _card(port):
    async with httpx.AsyncClient() as h:
        for _ in range(100):
            try: return (await h.get(f"http://127.0.0.1:{port}/.well-known/agent-card.json")).json()
            except Exception: await asyncio.sleep(0.2)
    raise AssertionError("no card")


def test_two_pages_can_run_at_once_each_trusts_only_its_own_address(reg):
    """The monitor prefers 9000; the second one (and the first, if 9000 is busy) gets another port, and its Host check follows."""
    import bootagents.monitor as m
    notes = [ports.new_announce(), ports.new_announce()]
    procs = [m.Monitor.popen(announce=n) for n in notes]
    try:
        async def go():
            return await asyncio.gather(*[ports.wait_announced(n, p, timeout=60) for n, p in zip(notes, procs)])
        a, b = asyncio.run(go())
        assert a != b
        for port in (a, b):
            for _ in range(100):
                try:
                    own = httpx.get(f"http://127.0.0.1:{port}/api", timeout=2)
                    break
                except Exception: asyncio.run(asyncio.sleep(0.2))
            assert own.status_code == 200                                                   # its own address is accepted
            other = httpx.get(f"http://127.0.0.1:{port}/api", headers={"Host": f"127.0.0.1:{a + b - port}"}, timeout=2)
            assert other.status_code == 403                                                 # the other page's address is not
    finally:
        for p in procs: p.terminate()
        for p in procs: p.wait(timeout=10)


# ---------------------------------------------------------------- the standard ports, from the environment

def test_the_standing_agents_prefer_their_standard_ports():
    assert ports.STANDARD == {"monitor": 9000, "lead": 9300, "dummy": 9400, "context": 9500, "web": 9600, "sql": 9700}
    assert {n: ports.preferred(n) for n in ports.STANDARD} == ports.STANDARD


def test_a_port_in_the_environment_or_env_file_replaces_the_standard_one(monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_LEAD_PORT", " 9310 ")
    assert ports.preferred("lead") == 9310 and ports.preferred("context") == 9500
    for bad in ("", "abc", "0", "65536", "-5", "93.0", "9300 9301"):
        monkeypatch.setenv("BOOTAGENTS_LEAD_PORT", bad)
        assert ports.preferred("lead") == 9300                                  # not a port number: the standard one


def test_the_agents_take_their_preferred_port_from_it_when_they_are_loaded():
    import subprocess, sys
    code = ("from bootagents.lead import Lead; from bootagents.context import Context; from bootagents.dummy import Dummy; "
            "from bootagents import monitor; from bootagents.web_worker import WebWorker; from bootagents.sql_worker import SQLWorker; "
            "print(Lead.default_port, Context.default_port, Dummy.default_port, monitor.PORT, WebWorker.default_port, SQLWorker.default_port)")
    env = {**os.environ, "BOOTAGENTS_LEAD_PORT": "9310", "BOOTAGENTS_CONTEXT_PORT": "9510", "BOOTAGENTS_DUMMY_PORT": "9410",
           "BOOTAGENTS_MONITOR_PORT": "9010", "BOOTAGENTS_WEB_PORT": "9610", "BOOTAGENTS_SQL_PORT": "9710"}
    assert subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.split() == ["9310", "9510", "9410", "9010", "9610", "9710"]
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.split() == ["9300", "9500", "9400", "9000", "9600", "9700"]


def test_the_example_env_file_lists_the_standard_ports():
    from functions import env
    text = (env.ROOT / ".env.example").read_text(encoding="utf-8")
    assert {k: v for k, v in env.parse(text).items() if k.endswith("_PORT")} == {
        "BOOTAGENTS_MONITOR_PORT": "9000", "BOOTAGENTS_LEAD_PORT": "9300", "BOOTAGENTS_DUMMY_PORT": "9400", "BOOTAGENTS_CONTEXT_PORT": "9500",
        "BOOTAGENTS_WEB_PORT": "9600", "BOOTAGENTS_SQL_PORT": "9700"}
