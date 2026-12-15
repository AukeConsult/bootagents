"""Tests for the standard agent lifecycle (functions.agent), including one real multi-process nested run."""
import asyncio, threading
import pytest
from a2a.helpers import new_text_message
from a2a.types import SendMessageRequest, TaskState
from bootagents.lead import Lead
from bootagents.monitor import tree_order
from bootagents.worker import Worker
from functions import agent
from functions.agent import free_port, wait_for_card
from functions.serve import connect, consume


def test_worker_from_argv_reads_process_context():
    w = Worker.from_argv(["critic", "9400", "--depth", "1", "--budget", "5", "--parent-port", "9300"])
    assert (w.role, w.port, w.depth, w.budget, w.parent_port) == ("critic", 9400, 1, 5, 9300)


def test_worker_requires_role_and_port():
    with pytest.raises(SystemExit):
        Worker.from_argv([])


def test_lead_defaults_to_the_lead_role_on_9300():
    lead = Lead.from_argv([])
    assert (lead.role, lead.port, lead.depth) == ("lead", 9300, 0)


def test_sub_agents_are_started_as_workers():
    assert Lead("lead", 9300).child_runnable() is Worker
    assert Worker("critic", 9400).child_runnable() is Worker


def test_watch_parent_exits_after_repeated_misses():
    dead = threading.Event()
    agent.watch_parent(1, interval=0.01, misses=3, check=lambda: False, on_dead=dead.set)
    assert dead.wait(2)


def test_watch_parent_stays_alive_while_the_parent_answers():
    dead = threading.Event()
    agent.watch_parent(1, interval=0.01, misses=3, check=lambda: True, on_dead=dead.set)
    assert not dead.wait(0.2)


def test_monitor_orders_the_tree_depth_first():
    items = [dict(port=3, parent_port=2), dict(port=1, parent_port=None), dict(port=2, parent_port=1),
             dict(port=4, parent_port=1), dict(port=9, parent_port=99)]       # 9's parent is gone, so it is a root
    assert [i["port"] for i in tree_order(items)] == [1, 2, 3, 4, 9]


REQUEST = "Review the draft and then polish it [delegate: check facts | check tone]"

# A lead whose sub-agent processes die on startup (run with `python -c`).
BAD_LEAD = """
import subprocess, sys
from bootagents.worker import Worker
from functions.runnable import Runnable
class Broken(Runnable):
    def run(self): pass
    @classmethod
    def popen(cls, *a): return subprocess.Popen([sys.executable, '-c', 'raise SystemExit(1)'])
class Bad(Worker):
    def child_runnable(self): return Broken
Bad.main(sys.argv[1:])
"""


def test_failed_sub_agents_fail_the_task_quickly_instead_of_hanging(tmp_path, monkeypatch):
    import subprocess, sys, time
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path))
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-c", BAD_LEAD, "lead", str(port)], stderr=subprocess.DEVNULL)

    async def go():
        await wait_for_card(port)
        client = await connect(f"http://127.0.0.1:{port}")
        r = await consume(client.send_message(SendMessageRequest(message=new_text_message("do A and B", role=1))))
        await client.close()
        return r

    t0 = time.time()
    try:
        r = asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert r["state"] == TaskState.TASK_STATE_FAILED
    assert "exited with code" in r["text"]
    assert time.time() - t0 < 30


def test_nested_run_end_to_end(tmp_path, monkeypatch):
    """lead -> worker1, worker2 -> worker2 spawns two generalists: logs flow up, results flow back down the tree."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)             # children inherit this: stay offline
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path))
    port, lines = free_port(), []
    proc = Worker.popen("lead", port)

    async def go():
        await wait_for_card(port)
        client = await connect(f"http://127.0.0.1:{port}")
        r = await consume(client.send_message(SendMessageRequest(message=new_text_message(REQUEST, role=1))),
                          on_status=lambda st, t: lines.append(t))
        await client.close()
        return r

    try:
        r = asyncio.run(asyncio.wait_for(go(), 120))
    finally:
        proc.terminate(); proc.wait(timeout=10)

    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    result = "\n".join(r["artifacts"])
    assert "check facts" in result and "check tone" in result
    assert any("[lead] spawning 2 sub-agent(s): worker1, worker2" in l for l in lines)
    assert any("[worker2] spawning 2 sub-agent(s): generalist, generalist_2" in l for l in lines)
    assert any(l.startswith("    [generalist] finished") for l in lines)       # grandchild logs reach the root, indented
    assert any(l.startswith("[lead] finished") for l in lines)
