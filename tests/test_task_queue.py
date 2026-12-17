"""The line of requests of a running task (functions.core.task_queue): one request at a time, answers told from requests, and
nothing that waits for ever. A real server and the real Agent base class; only work() is replaced, so that each test decides
when a request ends. Every call has a time limit: a hang is a failure."""
import asyncio
import threading
import uuid

import pytest
from a2a.types import CancelTaskRequest, TaskState

from functions import ports
from functions.core import task_queue
from functions.core.agent import Agent, Done, Pause
from functions.core.task_queue import Refused, TaskQueue
from functions.serve import connect, send_task, serve

DONE = TaskState.TASK_STATE_COMPLETED
LIMIT = 60


class Probe(Agent):
    """What it does is in the task text: `hold:KEY` waits until release(KEY), `ask` puts a question first, `fail` raises."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.gates, self.ran = {}, []

    def gate(self, key) -> threading.Event:
        return self.gates.setdefault(key, threading.Event())

    async def work(self, job, up):
        words = job.task.text.split()
        answer = job.__dict__.pop("got", None) or job.pending_answer
        job.pending_answer = None
        if answer is None:
            self.ran.append(job.task.text)
        for word in words:
            if word.startswith("hold:") and answer is None:
                assert await asyncio.to_thread(self.gate(word[5:]).wait, LIMIT)
        if "ask" in words and answer is None:
            return Pause("which?", ("self", None))
        if "fail" in words:
            raise RuntimeError("told to fail")
        return Done(f"result of [{job.task.text}]" + (f" answered [{answer}]" if answer else ""))


@pytest.fixture(scope="module")
def probe():
    agent = Probe("generalist", 0)
    sock = ports.bind(0)
    agent.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    threading.Thread(target=serve, args=("probe", "probe", 0, agent, "work", "work"), kwargs={"sock": sock}, daemon=True).start()
    return agent


def key() -> str:
    return uuid.uuid4().hex[:8]


class Call:
    """A send_task that is running: its task id once known, its question, and its result."""
    def __init__(self, url, text, task=None, answer="yes"):
        self.task_id, self.asked, self.answer_now, self.lines = None, asyncio.Event(), asyncio.Event(), []
        async def ask(question):
            self.asked.set()
            await self.answer_now.wait()
            return answer
        def on_task(found): self.task_id = found
        self.job = asyncio.ensure_future(send_task(url, text, ask=ask, task=task, on_task=on_task,
                                                   on_status=lambda s, line: self.lines.append(line)))

    async def known(self):
        for _ in range(LIMIT * 20):
            if self.task_id: return self.task_id
            assert not self.job.done(), self.job
            await asyncio.sleep(0.05)
        raise AssertionError("no task id")

    async def result(self):
        r = await asyncio.wait_for(self.job, LIMIT)
        assert r["state"] == DONE, r["text"]
        return "\n".join(r["artifacts"])

    async def error(self) -> str:
        with pytest.raises(Exception) as e:
            await asyncio.wait_for(self.job, LIMIT)
        assert not isinstance(e.value, TimeoutError), "it hung"
        return str(e.value)


def run(coroutine):
    asyncio.run(asyncio.wait_for(coroutine, LIMIT * 2))


def test_requests_for_one_task_run_one_at_a_time_and_each_caller_gets_its_own_result(probe):
    async def go():
        a, k = key(), key()
        first = Call(probe.url, f"one-{a} hold:{k}")
        task = await first.known()
        second = Call(probe.url, f"two-{a}", task=task)
        await asyncio.sleep(0.5)
        third = Call(probe.url, f"three-{a}", task=task)
        await asyncio.sleep(1)
        assert not second.job.done() and not third.job.done()
        assert [t for t in probe.ran if a in t] == [f"one-{a} hold:{k}"]
        probe.gate(k).set()
        assert await first.result() == f"result of [one-{a} hold:{k}]"
        assert await second.result() == f"result of [two-{a}]"
        assert await third.result() == f"result of [three-{a}]"
        assert [t.split()[0] for t in probe.ran if a in t] == [f"one-{a}", f"two-{a}", f"three-{a}"]
        assert task not in probe.jobs and task not in probe.queues                     # nothing is left behind
        assert "terminal state" in await Call(probe.url, "late", task=task).error()
    run(go())


def test_a_request_sent_before_a_question_is_not_taken_as_its_answer(probe):
    async def go():
        a, k = key(), key()
        first = Call(probe.url, f"one-{a} hold:{k} ask", answer="turquoise")
        second = Call(probe.url, f"two-{a}", task=await first.known())
        await asyncio.sleep(0.5)
        probe.gate(k).set()
        await asyncio.wait_for(first.asked.wait(), LIMIT)
        await asyncio.sleep(1)
        assert not second.job.done()                                                  # it waits behind the question
        first.answer_now.set()
        assert await first.result() == f"result of [one-{a} hold:{k} ask] answered [turquoise]"
        assert await second.result() == f"result of [two-{a}]"
    run(go())


def test_a_message_that_answers_no_open_question_is_refused(probe):
    from a2a.helpers import new_text_message
    from a2a.types import SendMessageRequest
    from functions.serve import consume
    from functions.task import with_answer

    async def go():
        k = key()
        first = Call(probe.url, f"x hold:{k}")
        task = await first.known()
        client = await connect(probe.url)
        try:
            with pytest.raises(Exception, match="not open any more"):
                msg = with_answer(new_text_message("yes", role=1, task_id=task), "no-such-question")
                await asyncio.wait_for(consume(client.send_message(SendMessageRequest(message=msg))), LIMIT)
        finally:
            await client.close()
        probe.gate(k).set()
        await first.result()
    run(go())


@pytest.mark.parametrize("how", ["fail", "cancel"])
def test_when_the_preceding_request_fails_or_is_cancelled_the_waiting_ones_are_refused(probe, how):
    async def go():
        a, k = key(), key()
        first = Call(probe.url, f"one-{a} hold:{k}" + (" fail" if how == "fail" else ""))
        task = await first.known()
        waiting = [Call(probe.url, f"two-{a}", task=task), Call(probe.url, f"three-{a}", task=task)]
        await asyncio.sleep(1)
        if how == "cancel":
            client = await connect(probe.url)
            try: await asyncio.wait_for(client.cancel_task(CancelTaskRequest(id=task)), LIMIT)
            finally: await client.close()
        probe.gate(k).set()
        for call in waiting:
            assert "not run" in await call.error()
        assert not [t for t in probe.ran if t in (f"two-{a}", f"three-{a}")]
        assert task not in probe.jobs and task not in probe.queues
    run(go())


def test_no_more_than_the_limit_wait_for_one_task(probe, monkeypatch):
    monkeypatch.setattr(task_queue, "MAX_WAITING", 2)

    async def go():
        a, k = key(), key()
        first = Call(probe.url, f"one-{a} hold:{k}")
        task = await first.known()
        waiting = [Call(probe.url, f"w{i}-{a}", task=task) for i in range(2)]
        await asyncio.sleep(1)
        assert "already wait" in await Call(probe.url, f"full-{a}", task=task).error()
        probe.gate(k).set()
        for call in [first, *waiting]:
            await call.result()
    run(go())


def test_a_request_does_not_wait_for_ever(probe, monkeypatch):
    monkeypatch.setenv(task_queue.WAIT_VAR, "1.5")

    async def go():
        first = Call(probe.url, "one ask")
        task = await first.known()
        await asyncio.wait_for(first.asked.wait(), LIMIT)
        error = await Call(probe.url, "two", task=task).error()
        assert "still busy" in error and "question" in error                          # it says what the task waits for
        first.answer_now.set()
        await first.result()
    run(go())


def test_a_caller_that_gives_up_does_not_block_the_requests_behind_it(probe):
    async def go():
        a, k = key(), key()
        first = Call(probe.url, f"one-{a} hold:{k}")
        task = await first.known()
        gone = Call(probe.url, f"gone-{a}", task=task)
        await asyncio.sleep(0.5)
        third = Call(probe.url, f"three-{a}", task=task)
        await asyncio.sleep(0.5)
        gone.job.cancel()
        await asyncio.sleep(0.5)
        probe.gate(k).set()
        await first.result()
        assert await third.result() == f"result of [three-{a}]"
    run(go())


def test_two_tasks_do_not_wait_for_each_other(probe):
    async def go():
        k1, k2 = key(), key()
        one, two = Call(probe.url, f"a hold:{k1}"), Call(probe.url, f"b hold:{k2}")
        await one.known(); await two.known()
        probe.gate(k2).set()
        await two.result()
        assert not one.job.done()
        probe.gate(k1).set()
        await one.result()
    run(go())


def test_the_line_itself_is_first_in_first_out_and_closing_it_wakes_everyone():
    async def go():
        line, order = TaskQueue(), []
        await line.turn()

        async def wait(name):
            try:
                await line.turn()
                order.append(name)
                line.release()
            except Refused:
                order.append("refused " + name)

        jobs = [asyncio.ensure_future(wait(n)) for n in "abc"]
        await asyncio.sleep(0.05)
        jobs[1].cancel()
        line.release()
        await asyncio.gather(*jobs, return_exceptions=True)
        assert order == ["a", "c"] and line.waiting == 0

        await line.turn()
        jobs = [asyncio.ensure_future(wait(n)) for n in "de"]
        await asyncio.sleep(0.05)
        line.close("over")
        await asyncio.wait_for(asyncio.gather(*jobs), 5)
        assert order[2:] == ["refused d", "refused e"]
        with pytest.raises(Refused, match="over"):
            await line.turn()
    run(go())
