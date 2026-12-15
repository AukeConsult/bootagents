"""Tests for functions.runs: tasks sent from a web page, with the agent's questions held for the human."""
import asyncio, json
import pytest
from a2a.types import TaskState
from functions import runs as runs_module
from functions.runs import MAX_LOG_LINES, MAX_RUNS, Runs

WORKING, DONE, FAILED = TaskState.TASK_STATE_WORKING, TaskState.TASK_STATE_COMPLETED, TaskState.TASK_STATE_FAILED


def outcome(state, text="", artifacts=()):
    return dict(state=state, text=text, artifacts=list(artifacts), task_id="t", context_id="c")


def fake_send(monkeypatch, fn):
    monkeypatch.setattr(runs_module, "send_task", fn)


async def finish(runs, role="dummy", text="hi"):
    run = runs.start("http://127.0.0.1:1", role, text)
    await run.task
    return run


def test_a_completed_run_keeps_the_logs_and_the_result(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        assert (url, text) == ("http://127.0.0.1:1", "hi")
        on_status(WORKING, "[dummy] started"); on_status(WORKING, ""); on_status(WORKING, "[dummy] finished")
        return outcome(DONE, artifacts=["the", "result"])
    fake_send(monkeypatch, send)
    run = asyncio.run(finish(Runs()))
    assert (run.state, run.result) == ("completed", "the\nresult")
    assert run.logs == ["[dummy] started", "[dummy] finished"] and run.ended is not None


def test_the_task_goes_into_the_document_when_sent_and_the_result_when_it_finishes(monkeypatch):
    seen = {}
    async def send(url, text, on_status=None, ask=None):
        seen["during"] = [(e.kind, e.text) for e in runs.document.entries]      # the task is already in the document
        return outcome(DONE, artifacts=["the result"])
    fake_send(monkeypatch, send)
    runs = Runs()
    run = asyncio.run(finish(runs, role="dummy", text="the task"))
    assert seen["during"] == [("input", "the task")]
    assert [(e.n, e.kind, e.role, e.text) for e in runs.document.entries] == [
        (1, "input", "dummy", "the task"), (1, "result", "dummy", "the result")]
    assert run.entry.n == 1 and runs.list()[0]["n"] == 1


def test_a_failed_run_adds_the_reason_to_the_document(monkeypatch):
    async def send(url, text, on_status=None, ask=None): raise ConnectionError("nobody home")
    fake_send(monkeypatch, send)
    runs = Runs()
    asyncio.run(finish(runs))
    assert [(e.kind, e.text) for e in runs.document.entries][-1] == ("failed", "ConnectionError: nobody home")


def test_clearing_while_a_run_is_going_keeps_its_result_out_of_the_new_document(monkeypatch):
    gate = {}
    async def send(url, text, on_status=None, ask=None):
        await gate["open"].wait()
        return outcome(DONE, artifacts=["late"])
    fake_send(monkeypatch, send)

    async def go():
        gate["open"] = asyncio.Event()
        runs = Runs()
        run = runs.start("http://x", "dummy", "slow")
        runs.document.clear()
        gate["open"].set(); await run.task
        return runs
    assert asyncio.run(go()).document.entries == []


def test_a_reply_without_artifacts_uses_its_text(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, text="plain reply")
    fake_send(monkeypatch, send)
    assert asyncio.run(finish(Runs())).result == "plain reply"


def test_a_task_that_ends_badly_is_a_failed_run_with_the_reason(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(FAILED, text="dummy failed: boom")
    fake_send(monkeypatch, send)
    run = asyncio.run(finish(Runs()))
    assert (run.state, run.result) == ("failed", "dummy failed: boom")


def test_an_unreachable_agent_is_a_failed_run_not_a_crash(monkeypatch):
    async def send(url, text, on_status=None, ask=None): raise ConnectionError("nobody home")
    fake_send(monkeypatch, send)
    run = asyncio.run(finish(Runs()))
    assert run.state == "failed" and run.result == "ConnectionError: nobody home"


def test_a_question_holds_the_run_until_the_human_answers(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        answer = await ask("which one?")
        return outcome(DONE, artifacts=[f"you chose {answer}"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        snap = runs.list()[0]
        assert (snap["state"], snap["question"]) == ("asking", "which one?")
        runs.answer(run.id, "the first")
        await run.task
        return run
    run = asyncio.run(go())
    assert (run.state, run.result, run.question) == ("completed", "you chose the first", None)


def test_an_empty_answer_means_no_preference(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=[await ask("q?")])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        runs.answer(run.id, ""); await run.task
        return run
    assert asyncio.run(go()).result == "no preference"


def test_answering_is_refused_unless_the_run_is_asking(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(); run = await finish(runs)
        with pytest.raises(ValueError, match="not waiting"): runs.answer(run.id, "late")
        with pytest.raises(LookupError): runs.answer("nope", "x")
    asyncio.run(go())


def test_the_log_is_capped(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        for i in range(MAX_LOG_LINES + 50): on_status(WORKING, f"line {i}")
        return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)
    run = asyncio.run(finish(Runs()))
    assert len(run.logs) == MAX_LOG_LINES and run.logs[-1] == f"line {MAX_LOG_LINES + 49}"


def test_runs_are_listed_newest_first_as_plain_data(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=[text.upper()])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        for t in ("a", "b", "c"): await finish(runs, text=t)
        return runs.list()
    listed = asyncio.run(go())
    assert [r["text"] for r in listed] == ["c", "b", "a"] and [r["result"] for r in listed] == ["C", "B", "A"]
    assert json.loads(json.dumps(listed)) == listed                      # no futures or tasks inside, so the page can have it


def test_only_the_newest_finished_runs_are_kept(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        for i in range(MAX_RUNS + 5): await finish(runs, text=str(i))
        return runs
    runs = asyncio.run(go())
    assert len(runs.runs) == MAX_RUNS
    assert [r["text"] for r in runs.list()][:2] == [str(MAX_RUNS + 4), str(MAX_RUNS + 3)]


def test_a_run_that_is_still_going_is_never_dropped(monkeypatch):
    gate = {}
    async def send(url, text, on_status=None, ask=None):
        if text == "slow":
            gate["open"] = asyncio.Event(); await gate["open"].wait()
        return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        slow = runs.start("http://x", "dummy", "slow")
        while "open" not in gate: await asyncio.sleep(0)
        for i in range(MAX_RUNS + 5): await finish(runs, text=str(i))
        assert slow.id in runs.runs and slow.state == "running"
        gate["open"].set(); await slow.task
    asyncio.run(go())
