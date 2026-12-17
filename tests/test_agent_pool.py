"""Kept sub-agent processes. First the bookkeeping of Runnable.lease_child with stand-ins for processes, then every scenario of
evals.pool_live with real processes and the offline model (the same scenarios run with the real model by
`python -m evals.pool_live`). Each scenario has a time limit, so a hang is a failure."""
import asyncio

import pytest

from evals import pool_live
from functions.core import runnable
from functions.core.runnable import Runnable


class Host(Runnable):
    def run(self): pass


class Proc:
    count = 0

    def __init__(self):
        Proc.count += 1
        self.pid, self.stopped = None, False
        self.number = Proc.count

    def poll(self): return 0 if self.stopped else None
    def terminate(self): self.stopped = True
    def wait(self, timeout=None): return 0
    def kill(self): self.stopped = True


def starter(made: list, delay: float = 0.0, fail: bool = False):
    async def start():
        await asyncio.sleep(delay)
        if fail: raise RuntimeError("did not start")
        made.append(Proc())
        return made[-1], 1000 + made[-1].number
    return start


def run(coroutine):
    asyncio.run(asyncio.wait_for(coroutine, 30))


async def stopped(proc, seconds=5.0):
    for _ in range(int(seconds / 0.05)):
        if proc.stopped: return True
        await asyncio.sleep(0.05)
    return False


def test_many_asking_at_once_start_one_process_and_it_is_reused(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "30")

    async def go():
        host, made = Host(), []
        got = await asyncio.gather(*[host.lease_child("k", "writer", starter(made, 0.2)) for _ in range(5)])
        assert len(made) == 1 and len({c for c, _ in got}) == 1 and [r for _, r in got].count(False) == 1
        child = got[0][0]
        assert child.users == 5
        for c, _ in got: host.release_child(c)
        assert child.users == 0 and not made[0].stopped
        again, reused = await host.lease_child("k", "writer", starter(made))
        assert reused and again is child and len(made) == 1
        other, reused = await host.lease_child("another", "writer", starter(made))
        assert not reused and len(made) == 2
    run(go())


def test_an_unused_process_is_stopped_after_the_idle_time_and_a_used_one_never(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "0.6")

    async def go():
        host, made = Host(), []
        busy, _ = await host.lease_child("busy", "a", starter(made))
        idle, _ = await host.lease_child("idle", "b", starter(made))
        host.release_child(idle)
        await asyncio.sleep(0.2)
        assert not idle.proc.stopped
        assert await stopped(idle.proc) and "idle" not in host.children
        await asyncio.sleep(1)
        assert not busy.proc.stopped and "busy" in host.children
        host.release_child(busy)
        assert await stopped(busy.proc) and host.children == {}
    run(go())


def test_using_it_again_restarts_the_clock(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "1")

    async def go():
        host, made = Host(), []
        for _ in range(5):
            child, _ = await host.lease_child("k", "a", starter(made))
            host.release_child(child)
            await asyncio.sleep(0.5)
        assert len(made) == 1 and not made[0].stopped
    run(go())


def test_no_idle_time_means_stopped_at_once(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "0")

    async def go():
        host, made = Host(), []
        child, _ = await host.lease_child("k", "a", starter(made))
        host.release_child(child)
        assert made[0].stopped and host.children == {}
    run(go())


def test_a_dead_process_is_replaced(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "30")

    async def go():
        host, made = Host(), []
        child, _ = await host.lease_child("k", "a", starter(made))
        host.release_child(child)
        made[0].stopped = True
        again, reused = await host.lease_child("k", "a", starter(made))
        assert not reused and again is not child and len(made) == 2
    run(go())


def test_a_failed_start_is_told_to_everyone_waiting_and_leaves_nothing(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "30")

    async def go():
        host = Host()
        got = await asyncio.gather(*[host.lease_child("k", "a", starter([], 0.1, fail=True)) for _ in range(3)],
                                   return_exceptions=True)
        assert [str(e) for e in got] == ["did not start"] * 3 and host.children == {}
        _, reused = await host.lease_child("k", "a", starter([]))
        assert not reused
    run(go())


def test_one_that_gives_up_while_it_starts_does_not_stop_it_for_the_others(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "30")

    async def go():
        host, made = Host(), []
        first = asyncio.ensure_future(host.lease_child("k", "a", starter(made, 0.4)))
        second = asyncio.ensure_future(host.lease_child("k", "a", starter(made, 0.4)))
        await asyncio.sleep(0.1)
        first.cancel()
        child, _ = await second
        assert len(made) == 1 and child.users == 1 and not made[0].stopped
    run(go())


def test_the_number_of_unused_processes_is_bounded(monkeypatch):
    monkeypatch.setenv(runnable.IDLE_VAR, "30")
    monkeypatch.setattr(runnable, "MAX_IDLE", 3)

    async def go():
        host, made = Host(), []
        for i in range(6):
            child, _ = await host.lease_child(f"k{i}", "a", starter(made))
            host.release_child(child)
            await asyncio.sleep(0.01)
        assert sorted(host.children) == ["k3", "k4", "k5"]
        assert all([await stopped(p) for p in made[:3]])
    run(go())


@pytest.mark.parametrize("scenario", pool_live.SCENARIOS, ids=lambda s: s.__name__)
def test_with_real_processes(scenario):
    out = asyncio.run(pool_live.run_one(scenario, offline=True, idle=8.0, limit=150.0))
    assert out["passed"], f"{out['why']}\n{out.get('log', '')}"
