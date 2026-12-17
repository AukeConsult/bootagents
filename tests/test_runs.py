"""Tests for functions.runs: tasks sent from a web page, with the agent's questions held for the human."""
import asyncio, json
import pytest
from a2a.types import TaskState
from functions import context
from functions import runs as runs_module
from functions.runs import MAX_LOG_LINES, MAX_RUNS, Runs

WORKING, DONE, FAILED = TaskState.TASK_STATE_WORKING, TaskState.TASK_STATE_COMPLETED, TaskState.TASK_STATE_FAILED


def outcome(state, text="", artifacts=()):
    return dict(state=state, text=text, artifacts=list(artifacts), task_id="t", context_id="c")


def fake_send(monkeypatch, fn):
    """Replace send_task with fn(url, text, on_status, ask); the brief of each task sent is collected in the returned list."""
    briefs = []
    async def send(url, text, on_status=None, ask=None, brief="", service=None, skillset=None):
        briefs.append(brief); fake_send.services.append(service); fake_send.skillsets.append(skillset)
        return await fn(url, text, on_status=on_status, ask=ask)
    fake_send.services = []                                  # the service id each task was sent under
    fake_send.skillsets = []                                 # the skillset each task was sent under
    monkeypatch.setattr(runs_module, "send_task", send)
    return briefs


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


def test_a_task_is_a_group_of_steps_in_the_session_with_the_run_id_as_task_id(monkeypatch):
    seen = {}
    async def send(url, text, on_status=None, ask=None):
        seen["during"] = [s["type"] for s in runs.session.steps]                # the input and the log exist before the run
        on_status(WORKING, "[dummy] started"); on_status(WORKING, ""); on_status(WORKING, "[dummy] finished")
        seen["lines"] = [l["text"] for l in runs.session.find(run_id["id"], "log")["lines"]]   # logged as they arrive
        return dict(outcome(DONE, artifacts=["the result"]), task_id="agent-task-9")
    fake_send(monkeypatch, send)
    runs, run_id = Runs(), {}

    async def go():
        run = runs.start("http://x", "dummy", "the task"); run_id["id"] = run.id
        await run.task
        return run
    run = asyncio.run(go())
    assert seen["during"] == ["input", "log"] and seen["lines"] == ["[dummy] started", "[dummy] finished"]
    assert [(s["type"], s["task_id"]) for s in runs.session.steps] == [("input", run.id), ("log", run.id), ("result", run.id)]
    input_, log, result = runs.session.steps
    assert (input_["role"], input_["text"]) == ("dummy", "the task")
    assert [l["text"] for l in log["lines"]] == ["[dummy] started", "[dummy] finished"]
    assert (result["ok"], result["text"], result["role"], result["agent_task_id"]) == (True, "the result", "dummy", "agent-task-9")
    assert isinstance(result["secs"], float) and runs.list()[0]["id"] == run.id


def test_a_context_summary_is_written_after_each_step_with_the_new_log_lines_and_the_one_before(monkeypatch):
    payloads = []
    async def summarizer(text):
        n = len(payloads) + 1; payloads.append(text)
        await asyncio.sleep(0.02 if n == 1 else 0)            # the first is the slowest: they must still land in order
        return f"summary {n}"
    async def send(url, text, on_status=None, ask=None):
        on_status(WORKING, "[critic] started"); on_status(WORKING, "[critic] thinking")
        answer = await ask("which one?")
        on_status(WORKING, "[critic] finishing")
        return outcome(DONE, artifacts=[f"chose {answer}"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(summarizer=summarizer); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        runs.answer(run.id, "free"); await run.task; await run.summary_task
        return runs, run
    runs, run = asyncio.run(go())
    assert payloads == [
        context.payload("pick", "critic", None, [], "the task was sent to the critic agent"),
        context.payload("pick", "critic", "summary 1", ["[critic] started", "[critic] thinking"], "the agent asked the human: which one?"),
        context.payload("pick", "critic", "summary 2", [], "the human answered: free"),
        context.payload("pick", "critic", "summary 3", ["[critic] finishing"], "the run completed with this result: chose free")]
    ctx = [s for s in runs.session.steps if s["type"] == "context"]
    assert [(c["after"], c["text"], c["task_id"]) for c in ctx] == [
        ("input", "summary 1", run.id), ("question", "summary 2", run.id), ("answer", "summary 3", run.id), ("result", "summary 4", run.id)]


def test_a_task_is_sent_with_the_earlier_tasks_and_results_but_the_session_shows_only_what_was_typed(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        return outcome(DONE, artifacts=["Oslo\nBergen\nTromso" if "list" in text else "city\nOslo\nBergen\nTromso"])
    briefs = fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        await finish(runs, "lead", "list three cities")
        await finish(runs, "lead", "give it as CSV")
        return runs
    runs = asyncio.run(go())
    assert briefs[0] == ""                                                    # the first task has nothing before it
    assert briefs[1] == context.brief([("list three cities", "Oslo\nBergen\nTromso")], None)
    assert "Oslo\nBergen\nTromso" in briefs[1] and "give it as CSV" not in briefs[1]
    assert [s["text"] for s in runs.session.steps if s["type"] == "input"] == ["list three cities", "give it as CSV"]


def test_the_brief_has_the_summary_of_the_task_before_and_leaves_out_failures(monkeypatch):
    async def summarizer(text): return "summary: cities were listed"
    results = iter([outcome(FAILED, text="boom"), outcome(DONE, artifacts=["Oslo"]), outcome(DONE, artifacts=["x"])])
    async def send(url, text, on_status=None, ask=None): return next(results)
    briefs = fake_send(monkeypatch, send)

    async def go():
        runs = Runs(summarizer=summarizer)
        for text in ("fails", "list a city", "csv please"):
            run = await finish(runs, "lead", text); await run.summary_task
    asyncio.run(go())
    assert briefs[1] == "" or "boom" not in briefs[1]
    assert "Human: fails" not in briefs[2] and "Human: list a city\nResult: Oslo" in briefs[2]
    assert briefs[2].startswith("Summary so far: summary: cities were listed")


def test_a_new_session_starts_a_new_conversation_with_no_brief(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["Oslo"])
    briefs = fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        await finish(runs, "lead", "list a city")
        runs.session.new("fresh")
        await finish(runs, "lead", "csv please")
    asyncio.run(go())
    assert briefs == ["", ""]


def test_the_first_summary_of_a_task_continues_from_the_session_before(monkeypatch):
    payloads = []
    async def summarizer(text): payloads.append(text); return f"summary {len(payloads)}"
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["ok"])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(summarizer=summarizer)
        run = await finish(runs, "lead", "first"); await run.summary_task
        n = len(payloads)
        run = await finish(runs, "lead", "second"); await run.summary_task
        return n
    n = asyncio.run(go())
    assert payloads[n].splitlines()[:3] == ["Goal: second", "Agent: lead", f"Context so far: summary {n}"]       # the new task's first summary


def test_a_failed_run_is_summarized_too(monkeypatch):
    payloads = []
    async def summarizer(text): payloads.append(text); return "it failed"
    async def send(url, text, on_status=None, ask=None): raise ConnectionError("nobody home")
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(summarizer=summarizer); run = await finish(runs); await run.summary_task
        return runs
    runs = asyncio.run(go())
    assert payloads[-1].splitlines()[-1] == "Now: the run failed: ConnectionError: nobody home"
    assert [s["after"] for s in runs.session.steps if s["type"] == "context"] == ["input", "result"]


def test_a_summary_that_fails_or_is_empty_adds_nothing_and_never_stops_the_run(monkeypatch):
    results = iter([RuntimeError("no context agent"), None, "third", ""])
    async def summarizer(text):
        r = next(results)
        if isinstance(r, Exception): raise r
        return r
    async def send(url, text, on_status=None, ask=None):
        answer = await ask("q?")
        return outcome(DONE, artifacts=[answer])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(summarizer=summarizer); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        runs.answer(run.id, "yes"); await run.task; await run.summary_task
        return runs, run
    runs, run = asyncio.run(go())
    assert run.state == "completed" and run.result == "yes"
    assert [(s["after"], s["text"]) for s in runs.session.steps if s["type"] == "context"] == [("answer", "third")]


def test_a_long_summary_is_cut_and_no_summarizer_means_no_context_steps(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)
    async def long_summary(text): return "w" * 5000
    runs = Runs(summarizer=long_summary)
    run = asyncio.run(_finish_and_wait(runs))
    assert [len(s["text"]) for s in runs.session.steps if s["type"] == "context"] == [runs_module.MAX_CONTEXT_CHARS] * 2
    plain = Runs()
    asyncio.run(finish(plain))
    assert [s["type"] for s in plain.session.steps] == ["input", "log", "result"]


async def _finish_and_wait(runs):
    run = await finish(runs)
    await run.summary_task
    return run


def test_a_summary_that_arrives_after_a_new_session_was_started_is_not_added_to_it(monkeypatch):
    gate = {}
    async def summarizer(text):
        await gate["open"].wait()
        return "late summary"
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)

    async def go():
        gate["open"] = asyncio.Event()
        runs = Runs(summarizer=summarizer); run = runs.start("http://x", "dummy", "slow"); await run.task
        runs.session.new("next")
        gate["open"].set(); await run.summary_task
        return runs
    assert asyncio.run(go()).session.steps == []


def test_a_question_and_the_answer_are_logged_in_the_session(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        on_status(WORKING, "[critic] needs input")
        return outcome(DONE, artifacts=[await ask("which one?")])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        assert [(l["kind"], l["text"]) for l in runs.session.find(run.id, "log")["lines"]] == [
            ("log", "[critic] needs input"), ("question", "which one?")]
        runs.answer(run.id, "the first"); await run.task
        return runs, run
    runs, run = asyncio.run(go())
    assert [(l["kind"], l["text"]) for l in runs.session.find(run.id, "log")["lines"]] == [
        ("log", "[critic] needs input"), ("question", "which one?"), ("answer", "the first")]
    assert runs.session.find(run.id, "result")["text"] == "the first"


def test_an_empty_answer_is_logged_as_no_preference(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=[await ask("q?")])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        runs.answer(run.id, ""); await run.task
        return runs.session.find(run.id, "log")["lines"][-1]
    last = asyncio.run(go())
    assert (last["kind"], last["text"]) == ("answer", "no preference")


def test_a_failed_run_adds_a_result_step_that_is_not_ok(monkeypatch):
    async def send(url, text, on_status=None, ask=None): raise ConnectionError("nobody home")
    fake_send(monkeypatch, send)
    runs = Runs()
    asyncio.run(finish(runs))
    result = runs.session.steps[-1]
    assert (result["type"], result["ok"], result["text"], result["agent_task_id"]) == ("result", False, "ConnectionError: nobody home", None)


def test_a_new_session_while_a_run_is_going_keeps_its_events_out_of_the_new_session(monkeypatch):
    gate = {}
    async def send(url, text, on_status=None, ask=None):
        await gate["open"].wait()
        on_status(WORKING, "late line")
        return outcome(DONE, artifacts=["late"])
    fake_send(monkeypatch, send)

    async def go():
        gate["open"] = asyncio.Event()
        runs = Runs()
        run = runs.start("http://x", "dummy", "slow")
        runs.session.new("next")
        gate["open"].set(); await run.task
        return runs, run
    runs, run = asyncio.run(go())
    assert runs.session.steps == [] and run.state == "completed" and run.logs == ["late line"]      # the run itself is unaffected


def test_the_sessions_log_is_the_same_as_the_runs_up_to_its_own_cap(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        for i in range(MAX_LOG_LINES + 50): on_status(WORKING, f"line {i}")
        return outcome(DONE, artifacts=["x"])
    fake_send(monkeypatch, send)
    runs = Runs()
    run = asyncio.run(finish(runs))
    lines = runs.session.find(run.id, "log")["lines"]
    assert [l["text"] for l in lines] == run.logs and len(lines) == MAX_LOG_LINES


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


def test_a_task_is_sent_under_the_sessions_service_id(monkeypatch):
    async def send(url, text, on_status=None, ask=None): return outcome(DONE, artifacts=["ok"])
    fake_send(monkeypatch, send)
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "shop-7")
    runs = Runs()                                           # its session was made under shop-7
    asyncio.run(finish(runs))
    assert runs.session.settings["service_id"] == "shop-7" and fake_send.services == ["shop-7"]
    monkeypatch.delenv("BOOTAGENTS_SERVICE_ID")
    asyncio.run(finish(Runs()))
    assert fake_send.services[-1] is None                   # no service id: nothing to stamp (send_task then looks at the environment)


def test_a_task_can_be_sent_without_context_or_with_a_chosen_number_of_earlier_tasks(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        return outcome(DONE, artifacts=[f"answer to {text}"])
    briefs = fake_send(monkeypatch, send)

    async def go():
        runs = Runs()
        for i in range(4): await finish(runs, "lead", f"task {i}")
        for kw in ({}, {"with_context": False}, {"history": 2}, {"history": 0}):          # each of these is sent with 4 finished tasks before it
            run = runs.start("http://127.0.0.1:1", "lead", "next", **kw)
            await run.task
            runs.session.steps[:] = [st for st in runs.session.steps if st["task_id"] != run.id]    # leave it out of what follows
    asyncio.run(go())
    default, without, two, none = briefs[4:]
    assert default.count("Human:") == 4 and without == ""                                 # no context: nothing is sent at all
    assert two.count("Human:") == 2 and "Human: task 3" in two and "Human: task 1" not in two     # the newest two
    assert none.count("Human:") == 0                                                       # 0 earlier tasks: only the summary, if there is one


def test_an_answer_for_an_earlier_question_is_refused(monkeypatch):
    async def send(url, text, on_status=None, ask=None):
        return outcome(DONE, artifacts=[await ask("first?") + " " + await ask("second?")])
    fake_send(monkeypatch, send)

    async def go():
        runs = Runs(); run = runs.start("http://x", "critic", "pick")
        while run.state != "asking": await asyncio.sleep(0)
        first = runs.list()[0]["asked"]
        runs.answer(run.id, "yes", first)
        while run.question != "second?": await asyncio.sleep(0)
        with pytest.raises(ValueError, match="earlier question"): runs.answer(run.id, "yes", first)   # a second click
        runs.answer(run.id, "no", runs.list()[0]["asked"])
        await run.task
        return run
    assert asyncio.run(go()).result == "yes no"
