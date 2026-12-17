"""Tests for the three agent types and the standard lifecycle (functions.core.agent): in-process tests of each type's
work loop, and real multi-process runs through the offline stand-in."""
import asyncio, json, subprocess, sys, time
import pytest
from a2a.helpers import new_text_message
from a2a.types import SendMessageRequest, TaskState
from bootagents.dummy import Dummy
from bootagents.lead import Lead
from bootagents.monitor import tree_order
from bootagents.worker import Worker
from functions import llm
from functions.core.agent import Agent, Done, Job, Pause, wait_for_card
from functions.core.llm_agent import LLMAgent
from functions.core.loop_agent import LoopAgent
from functions.core.plain_agent import PlainAgent
from functions.core.runnable import Runnable
from functions.core.runnable import free_port
from functions.serve import connect, consume
from functions.task import MAX_DEPTH, Task
from handlers import notes


# ---------------------------------------------------------------- the base classes

def test_agent_types_are_base_classes_in_one_hierarchy():
    assert issubclass(Agent, Runnable)
    assert issubclass(PlainAgent, Agent) and issubclass(LLMAgent, Agent)
    assert issubclass(LoopAgent, LLMAgent) and not issubclass(LoopAgent, PlainAgent)
    with pytest.raises(TypeError):                                  # Agent leaves work() to the types
        Agent("critic", 9400)


def test_each_type_lives_in_its_own_core_module():
    assert (Agent.__module__, PlainAgent.__module__, LLMAgent.__module__, LoopAgent.__module__) == (
        "functions.core.agent", "functions.core.plain_agent", "functions.core.llm_agent", "functions.core.loop_agent")


# ---------------------------------------------------------------- the worker factory

def test_worker_builds_the_agent_type_of_the_role():
    assert type(Worker.from_argv(["word_counter", "9400"])) is PlainAgent
    assert type(Worker.from_argv(["critic", "9400"])) is LLMAgent
    assert type(Worker.from_argv(["generalist", "9400"])) is LoopAgent
    assert type(Worker.from_argv(["lead", "9400"])) is LoopAgent


def test_unknown_roles_run_as_the_fallback_generalist():
    assert type(Worker.from_argv(["worker1", "9400"])) is LoopAgent


def test_worker_from_argv_reads_process_context():
    a = Worker.from_argv(["critic", "9400", "--depth", "1", "--budget", "5", "--parent-port", "9300"])
    assert (a.role, a.port, a.depth, a.budget, a.parent_port) == ("critic", 9400, 1, 5, 9300)


def test_worker_requires_role_and_port():
    with pytest.raises(SystemExit):
        Worker.from_argv([])


def test_lead_defaults_to_the_lead_role_on_9300():
    lead = Lead.from_argv([])
    assert (lead.role, lead.port, lead.depth) == ("lead", 9300, 0) and isinstance(lead, LoopAgent)


def test_a_loop_agent_starts_the_runnable_each_role_names():
    loop = Lead.from_argv([])
    assert loop.runnable_for("critic") is Worker and loop.runnable_for("word_counter") is Worker
    assert loop.runnable_for("dummy") is Dummy and loop.runnable_for("lead") is Lead
    assert loop.runnable_for("critic_2") is Worker and loop.runnable_for("worker1") is Worker     # via the fallback role


def test_agent_logs_under_its_role_and_depth():
    w = Worker.from_argv(["critic", "9400", "--depth", "2"])
    assert w.label == "critic"
    assert w.log("hi") == "    [critic] hi" and list(w.logs) == ["    [critic] hi"]


def test_monitor_orders_the_tree_depth_first():
    items = [dict(port=3, parent_port=2), dict(port=1, parent_port=None), dict(port=2, parent_port=1),
             dict(port=4, parent_port=1), dict(port=9, parent_port=99)]       # 9's parent is gone, so it is a root
    assert [i["port"] for i in tree_order(items)] == [1, 2, 3, 4, 9]


# ---------------------------------------------------------------- in-process: the work loops

class FakeUp:
    """Stands in for the A2A TaskUpdater: records the log lines sent upward."""
    def __init__(self): self.sent = []
    async def update_status(self, state, message=None): self.sent.append(message)


class FakeLoop(LoopAgent):
    """A loop agent whose sub-agents are simulated: each finishes at once with 'result of <task>'."""
    async def start_round(self, job, up, call_id, subtasks):
        job.spawn_id, job.subtasks, job.results = call_id, subtasks, {}
        for s in subtasks: job.events.put_nowait(("done", s["role"], f"result of {s['task']}"))


def script(monkeypatch, *turns):
    """Make llm.chat return the given turns in order; returns the list of (messages, tools) it was called with
    (the briefs it was given are in script.briefs)."""
    queue, seen = list(turns), []
    script.briefs = []
    async def chat(role, messages, tools, brief=""):
        seen.append(([dict(m) for m in messages], tools)); script.briefs.append(brief)
        return queue.pop(0)
    monkeypatch.setattr(llm, "chat", chat)
    return seen

def job_for(role, text="do it", budget=12, depth=0): return Job(Task("tid-1", text, role, depth, budget=budget))
def call(name, **args): return llm._call_turn(name, args)
def text(t): return llm._text_turn(t)
def work(agent, job): return asyncio.run(agent.work(job, FakeUp()))
def tool_results(job): return [b for m in job.messages if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_DB", str(tmp_path / "notes.db"))


def test_plain_agent_runs_its_handler_on_the_task_text(db):
    out = work(PlainAgent("note_keeper", 9400), job_for("note_keeper", "buy milk"))
    assert isinstance(out, Done) and json.loads(out.text)["text"] == "buy milk"
    assert [n["text"] for n in notes.note_list()] == ["buy milk"]


def test_plain_agent_takes_json_when_the_handler_has_several_fields(db):
    notes.note_add("old")
    out = work(PlainAgent("note_editor", 9400), job_for("note_editor", '{"id": 1, "text": "new"}'))
    assert json.loads(out.text)["text"] == "new"


def test_plain_agent_fails_loudly_on_input_it_cannot_use(db):
    with pytest.raises(ValueError, match="JSON object with the fields: id, text"):
        work(PlainAgent("note_editor", 9400), job_for("note_editor", "just words"))


def test_plain_agent_never_calls_the_llm(db, monkeypatch):
    seen = script(monkeypatch)
    work(PlainAgent("note_finder", 9400), job_for("note_finder", "anything"))
    assert seen == []


def test_llm_agent_runs_a_tool_then_answers(db, monkeypatch):
    seen = script(monkeypatch, call("note_add", text="buy milk"), text("stored it"))
    job = job_for("archivist", "remember: buy milk")
    out = work(LLMAgent("archivist", 9400), job)
    assert out == Done("stored it")
    assert [n["text"] for n in notes.note_list()] == ["buy milk"]
    assert {t["name"] for t in seen[0][1]} == {"ask_user", "note_add", "note_update", "note_search", "note_list", "attach_file"}
    assert json.loads(tool_results(job)[0]["content"])["text"] == "buy milk"       # the model saw the tool's result
    assert seen[1][0][-1]["role"] == "user" and seen[1][0][-1]["content"][0]["type"] == "tool_result"


def test_llm_agent_hands_the_brief_of_its_task_to_every_model_turn(db, monkeypatch):
    script(monkeypatch, call("note_add", text="x"), text("done"))
    job = Job(Task("tid-1", "make it CSV", "archivist", brief="Summary so far: cities"))
    assert work(LLMAgent("archivist", 9400), job) == Done("done")
    assert script.briefs == ["Summary so far: cities"] * 2
    assert job.messages[0] == {"role": "user", "content": "make it CSV"}             # the task itself stays as it was written


def test_a_brief_travels_in_the_message_metadata_and_a_message_without_one_has_none():
    from functions.task import brief_of, with_brief
    msg = with_brief(new_text_message("hi", role=1), "Human: a\nResult: b")
    assert brief_of(msg) == "Human: a\nResult: b"
    assert brief_of(with_brief(new_text_message("hi", role=1), "")) == "" and brief_of(new_text_message("hi", role=1)) == ""


def test_llm_agent_does_not_offer_tools_it_was_not_given(monkeypatch):
    seen = script(monkeypatch, text("hi"))
    work(LLMAgent("critic", 9400), job_for("critic"))
    assert [t["name"] for t in seen[0][1]] == ["ask_user", "attach_file"]


def test_tool_failure_goes_back_to_the_model_instead_of_failing_the_agent(db, monkeypatch):
    script(monkeypatch, call("note_update", id=99, text="x"), text("could not update"))
    job = job_for("archivist")
    assert work(LLMAgent("archivist", 9400), job) == Done("could not update")
    result = tool_results(job)[0]
    assert result["is_error"] is True and "no note with id 99" in result["content"]


def test_a_tool_the_agent_does_not_have_is_an_error_result(monkeypatch):
    script(monkeypatch, call("note_list"), text("ok"))
    job = job_for("critic")                                    # critic has no tools
    work(LLMAgent("critic", 9400), job)
    assert tool_results(job)[0]["is_error"] is True and "unknown tool" in tool_results(job)[0]["content"]


def test_tool_input_is_checked_against_the_schema(db, monkeypatch):
    script(monkeypatch, call("note_add", wrong="field"), text("ok"))
    job = job_for("archivist")
    work(LLMAgent("archivist", 9400), job)
    assert "missing field 'text'" in tool_results(job)[0]["content"]


def test_asking_the_human_pauses_then_resumes_with_the_answer(monkeypatch):
    script(monkeypatch, call("ask_user", question="what budget?"), text("then use SQLite"))
    agent, job = LLMAgent("analyst", 9400), job_for("analyst")
    paused = work(agent, job)
    assert paused == Pause("what budget?", ("self", None))
    job.asking = paused.who
    agent.deliver_answer(job, "1000")
    assert work(agent, job) == Done("then use SQLite")
    assert tool_results(job)[0]["content"] == "1000" and job.asks == 1


def test_an_agent_that_never_finishes_hits_the_step_cap(db, monkeypatch):
    script(monkeypatch, *[call("note_list") for _ in range(20)])
    with pytest.raises(RuntimeError, match="used all 6 steps"):
        work(LLMAgent("archivist", 9400), job_for("archivist"))


def test_only_loop_agents_are_offered_the_spawn_tool():
    job = job_for("generalist")
    assert "spawn_subagents" not in [t["name"] for t in LLMAgent("critic", 9400).tool_specs(job)]
    assert "spawn_subagents" in [t["name"] for t in FakeLoop("generalist", 9400).tool_specs(job)]


def test_the_spawn_tool_disappears_at_max_depth_or_without_budget():
    job = job_for("generalist")
    assert FakeLoop("g", 9400).extra_tools(job_for("generalist", depth=MAX_DEPTH)) == []
    job.left = 0
    assert FakeLoop("g", 9400).extra_tools(job) == []


def test_loop_agent_can_delegate_more_than_once_before_answering(monkeypatch):
    seen = script(monkeypatch,
                  call("spawn_subagents", subagents=[{"role": "researcher", "task": "a"}, {"role": "critic", "task": "b"}]),
                  call("spawn_subagents", subagents=[{"role": "writer", "task": "c"}]),
                  text("final answer"))
    agent, job = FakeLoop("lead", 9300), job_for("lead")
    assert work(agent, job) == Done("final answer")
    first, second = tool_results(job)
    assert "## researcher\nresult of a" in first["content"] and "## critic\nresult of b" in first["content"]
    assert second["content"] == "## writer\nresult of c"
    assert job.spawn_id is None and job.subtasks == [] and job.results == {}          # rounds are cleaned up
    assert len(seen) == 3


def test_start_round_starts_the_runnable_of_each_role(monkeypatch):
    from functions.core import loop_agent
    async def no_wait(*a, **k): pass
    async def any_port(proc, timeout=30): return 9401
    monkeypatch.setattr(loop_agent, "wait_for_card", no_wait)
    monkeypatch.setattr(loop_agent, "child_port", any_port)
    started = []

    class Real(FakeLoop):
        start_round = LoopAgent.start_round
        def spawn_child(self, cls, *args, port=None, budget, credentials=()):
            started.append((cls, args))
            return type("P", (), {"terminate": lambda s: None, "wait": lambda s, timeout=None: None})()
        async def run_child(self, job, s, port): pass

    async def go():
        agent, job = Real("lead", 9300), job_for("lead")
        await agent.start_round(job, FakeUp(), "c1", [{"role": "critic", "task": "a"}, {"role": "dummy", "task": "b"},
                                                      {"role": "worker1", "task": "c"}])
        agent.end_round(job)
    asyncio.run(go())
    assert started == [(Worker, ("critic",)), (Dummy, ("dummy",)), (Worker, ("worker1",))]


def test_an_unimportable_runnable_in_a_skill_is_reported_clearly():
    from functions.core.runnable import resolve_runnable
    with pytest.raises(ValueError, match="cannot import 'no.such.module'"):
        resolve_runnable("no.such.module:Thing")
    with pytest.raises(ValueError, match="not a Runnable subclass"):
        resolve_runnable("bootagents.worker:skills")
    with pytest.raises(ValueError, match="not a Runnable subclass"):
        resolve_runnable("json:JSONDecoder")


def test_each_round_is_charged_to_the_budget_so_the_request_stays_bounded(monkeypatch):
    from functions.core import loop_agent
    async def no_wait(*a, **k): pass
    async def any_port(proc, timeout=30): return 9401
    monkeypatch.setattr(loop_agent, "wait_for_card", no_wait)
    monkeypatch.setattr(loop_agent, "child_port", any_port)

    class Proc:
        def terminate(self): pass
        def wait(self, timeout): pass

    class Real(FakeLoop):                                        # the real start_round, with no processes behind it
        start_round = LoopAgent.start_round
        def __init__(self, *a, **k): super().__init__(*a, **k); self.budgets = []
        def spawn_child(self, cls, *args, port=None, budget, credentials=()): self.budgets.append(budget); return Proc()
        async def run_child(self, job, s, port): pass

    async def go():
        agent, job, up = Real("lead", 9300), job_for("lead", budget=12), FakeUp()
        two = [{"role": "a", "task": "x"}, {"role": "b", "task": "y"}]
        await agent.start_round(job, up, "c1", two)
        shares = lambda: [s["budget"] for s in job.subtasks]                # what goes to each child with its task
        assert (job.left, shares()) == (12 - 2 * (1 + 4), [5, 5])         # each child may start up to 4 of its own
        agent.end_round(job)
        await agent.start_round(job, up, "c2", two + [{"role": "c", "task": "z"}])
        assert len(job.subtasks) == 2 and job.left == 0                    # only 2 agents were left in the budget
        assert shares() == [0, 0]                                          # and those children cannot start any
        agent.end_round(job)
        assert agent.extra_tools(job) == []                                # nothing left, so no spawn tool is offered
    asyncio.run(go())


def test_leaf_sub_agents_take_one_agent_each_so_the_lead_can_start_more_rounds(monkeypatch):
    """The lead used to hand its whole budget to the first two children (a web researcher and a reader start nobody), so a second
    round, for example to store the result in the sql role, was refused as 'budget exhausted'."""
    from functions.core import loop_agent
    async def no_wait(*a, **k): pass
    async def any_port(proc, timeout=30): return 9401
    monkeypatch.setattr(loop_agent, "wait_for_card", no_wait)
    monkeypatch.setattr(loop_agent, "child_port", any_port)

    class Proc:
        def terminate(self): pass
        def wait(self, timeout): pass

    class Real(FakeLoop):
        start_round = LoopAgent.start_round
        def __init__(self, *a, **k): super().__init__(*a, **k); self.budgets = []
        def spawn_child(self, cls, *args, port=None, budget, credentials=()): self.budgets.append(budget); return Proc()
        async def run_child(self, job, s, port): pass

    async def go():
        agent, job, up = Real("lead", 9300), job_for("lead", budget=6), FakeUp()
        await agent.start_round(job, up, "c1", [{"role": "web_researcher", "task": "x"}, {"role": "web_reader", "task": "y"}])
        assert (job.left, [s["budget"] for s in job.subtasks]) == (4, [0, 0])     # two agents spent, four left
        agent.end_round(job)
        await agent.start_round(job, up, "c2", [{"role": "fact_checker", "task": "z"}, {"role": "sql", "task": "w"}])
        assert job.left == 2 and len(job.subtasks) == 2
        assert agent.extra_tools(job) != []                                # and the spawn tool is still offered
        assert loop_agent.LoopAgent.wants_budget("generalist") is None and loop_agent.LoopAgent.wants_budget("sql") == 0
    asyncio.run(go())


def test_a_sub_agent_question_is_relayed_up_and_the_answer_goes_back_down(monkeypatch):
    script(monkeypatch, call("spawn_subagents", subagents=[{"role": "critic", "task": "a"}]), text("ok"))

    class Asking(FakeLoop):
        async def start_round(self, job, up, call_id, subtasks):
            job.spawn_id, job.subtasks, job.results = call_id, subtasks, {}
            job.answers["critic"] = asyncio.get_running_loop().create_future()
            job.events.put_nowait(("ask", "critic", "which one?"))

    async def go():
        agent, job, up = Asking("lead", 9300), job_for("lead"), FakeUp()
        paused = await agent.work(job, up)
        assert paused == Pause("[critic] asks: which one?", ("child", "critic"))
        job.asking = paused.who
        agent.deliver_answer(job, "the first")
        assert job.answers["critic"].result() == "the first"
        job.events.put_nowait(("done", "critic", "chose the first"))
        return await agent.work(job, up)
    assert asyncio.run(go()) == Done("ok")


def test_a_failing_sub_agent_fails_the_parent(monkeypatch):
    script(monkeypatch, call("spawn_subagents", subagents=[{"role": "critic", "task": "a"}]))

    class Failing(FakeLoop):
        async def start_round(self, job, up, call_id, subtasks):
            job.spawn_id, job.subtasks, job.results = call_id, subtasks, {}
            job.events.put_nowait(("fail", "critic", "boom"))
    with pytest.raises(RuntimeError, match="critic failed: boom"):
        work(Failing("lead", 9300), job_for("lead"))


def test_a_spawn_call_at_max_depth_is_refused_not_obeyed(monkeypatch):
    script(monkeypatch, call("spawn_subagents", subagents=[{"role": "critic", "task": "a"}]), text("gave up"))
    job = job_for("lead", depth=MAX_DEPTH)
    assert work(FakeLoop("lead", 9300), job) == Done("gave up")
    assert tool_results(job)[0]["is_error"] is True


# ---------------------------------------------------------------- real processes, offline stand-in

def run_agent(role, task, tmp_path, monkeypatch, timeout=120, runnable=Worker):
    """Start a real agent process (offline: children inherit this environment), send it a task, return (result, log)."""
    monkeypatch.delenv("LLM_CORE_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.setenv("BOOTAGENTS_DB", str(tmp_path / "notes.db"))
    port, lines = free_port(), []
    proc = runnable.popen(role, port)

    async def go():
        await wait_for_card(port)
        client = await connect(f"http://127.0.0.1:{port}")
        r = await consume(client.send_message(SendMessageRequest(message=new_text_message(task, role=1))),
                          on_status=lambda st, t: lines.append(t))
        await client.close()
        return r

    try:
        return asyncio.run(asyncio.wait_for(go(), timeout)), lines
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_plain_agent_process_runs_its_function_with_no_llm(tmp_path, monkeypatch):
    r, lines = run_agent("word_counter", "One two three. Four five!", tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert json.loads("\n".join(r["artifacts"])) == {"words": 5, "sentences": 2, "longest_word": "three"}
    assert any("[word_counter] running handlers.text:word_stats" in l for l in lines)


def test_dummy_is_a_top_level_plain_agent():
    d = Dummy.from_argv([])
    assert isinstance(d, PlainAgent) and (d.role, d.port, d.depth) == ("dummy", 9400, 0)
    assert Dummy.from_argv(["dummy", "9500"]).port == 9500


def test_dummy_process_echoes_its_task_with_no_llm(tmp_path, monkeypatch):
    r, lines = run_agent("dummy", "hello there", tmp_path, monkeypatch, runnable=Dummy)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert json.loads("\n".join(r["artifacts"])) == {"echo": "hello there", "length": 11}
    assert any("[dummy] running handlers.dummy:dummy_echo" in l for l in lines)


def test_plain_agent_process_updates_the_database_and_returns_the_row(tmp_path, monkeypatch):
    r, _ = run_agent("note_keeper", "call the dentist", tmp_path, monkeypatch)
    assert json.loads("\n".join(r["artifacts"]))["text"] == "call the dentist"
    assert [n["text"] for n in notes.note_list()] == ["call the dentist"]          # BOOTAGENTS_DB is shared with the child


def test_llm_agent_process_calls_a_tool_and_reports_the_result(tmp_path, monkeypatch):
    r, lines = run_agent("archivist", 'Remember this [use: note_add {"text": "buy milk"}]', tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert "tool note_add returned" in "\n".join(r["artifacts"])
    assert any("[archivist] tool note_add" in l for l in lines)
    assert [n["text"] for n in notes.note_list()] == ["buy milk"]


REQUEST = "Review the draft and then polish it [delegate: check facts | check tone]"


def test_nested_run_end_to_end(tmp_path, monkeypatch):
    """lead -> worker1, worker2 -> worker2 spawns two generalists: logs flow up, results flow back down the tree."""
    r, lines = run_agent("lead", REQUEST, tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    result = "\n".join(r["artifacts"])
    assert "check facts" in result and "check tone" in result
    assert any("[lead] spawning 2 sub-agent(s): worker1, worker2" in l for l in lines)
    assert any("[worker2] spawning 2 sub-agent(s): generalist, generalist_2" in l for l in lines)
    assert any(l.startswith("    [generalist] finished") for l in lines)       # grandchild logs reach the root, indented
    assert any(l.startswith("[lead] finished") for l in lines)


def test_a_loop_agent_can_start_a_plain_agent_as_a_sub_agent(tmp_path, monkeypatch):
    request = "Review the draft and then count it [delegate: word_counter -> One two three. Four five! | check tone]"
    r, lines = run_agent("lead", request, tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    result = "\n".join(r["artifacts"])
    assert '"words": 5' in result and "check tone" in result
    assert any(l.startswith("    [word_counter] running handlers.text:word_stats") for l in lines)


def test_a_loop_agent_starts_a_sub_agent_from_a_different_runnable(tmp_path, monkeypatch):
    """The 'dummy' role names bootagents.dummy:Dummy, so the lead starts that code (not a Worker) for it."""
    request = "Review the draft and then check both [delegate: dummy -> hello there | word_counter -> One two three.]"
    r, lines = run_agent("lead", request, tmp_path, monkeypatch)       # lead -> worker2 -> dummy and word_counter
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    result = "\n".join(r["artifacts"])
    assert '"echo": "hello there"' in result and '"words": 3' in result
    assert any(l.startswith("    [dummy] running handlers.dummy:dummy_echo") for l in lines)


# A lead whose sub-agent processes die on startup (run with `python -c`).
BAD_LEAD = """
import subprocess, sys
from bootagents.worker import Worker
from functions.core.loop_agent import LoopAgent
from functions.core.runnable import Runnable
class Broken(Runnable):
    def run(self): pass
    @classmethod
    def popen(cls, *a, credentials=None, announce=None): return subprocess.Popen([sys.executable, '-c', 'raise SystemExit(1)'])
class BadLoop(LoopAgent):
    def runnable_for(self, role): return Broken
class Bad(Worker):
    @classmethod
    def agent_class(cls, kind): return BadLoop if kind == 'loop' else super().agent_class(kind)
Bad.main(sys.argv[1:])
"""


def test_failed_sub_agents_fail_the_task_quickly_instead_of_hanging(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_CORE_API_KEY", raising=False)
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
