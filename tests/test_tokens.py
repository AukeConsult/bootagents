"""Token counting: every model call is counted, every answer says what the task cost, sub-agents' tokens come back up,
and the result step of the page's session keeps them."""
import asyncio, json
from types import SimpleNamespace
import pytest
from a2a.types import TaskState
from functions import llm, tokens
from functions.core.llm_agent import LLMAgent
from functions.session import Session
from functions.tokens import Ledger, Tokens
from test_agent import job_for, run_agent, script, text, work, call


# ---------------------------------------------------------------- the numbers

def test_tokens_add_and_report_a_total():
    t = Tokens(100, 20, 1) + Tokens(30, 5, 2, estimated=True)
    assert (t.input, t.output, t.total, t.calls, t.estimated) == (130, 25, 155, 3, True)
    assert t.to_dict() == {"input": 130, "output": 25, "total": 155, "calls": 3, "estimated": True}
    assert "estimated" not in Tokens(1, 1, 1).to_dict()


def test_a_ledger_keeps_tokens_by_role_and_merges_what_sub_agents_report():
    mine = Ledger()
    mine.add("lead", Tokens(100, 10, 1)); mine.add("lead", Tokens(200, 30, 1))
    sub = Ledger(); sub.add("researcher", Tokens(50, 5, 1)); sub.add("lead", Tokens(1, 1, 1))     # a sub-agent may share a role name
    mine.merge(sub.to_dict())
    assert mine.by_role["lead"] == Tokens(301, 41, 3) and mine.by_role["researcher"] == Tokens(50, 5, 1)
    d = mine.to_dict()
    assert (d["input"], d["output"], d["total"], d["calls"]) == (351, 46, 397, 4) and list(d["by_role"]) == ["lead", "researcher"]


def test_a_role_that_called_no_model_is_not_listed():
    ledger = Ledger()
    ledger.add("word_counter", Tokens())
    assert ledger.to_dict() == {"input": 0, "output": 0, "total": 0, "calls": 0, "by_role": {}}


def test_numbers_from_another_process_are_only_trusted_as_numbers():
    """A sub-agent's report comes over the wire (protobuf numbers are floats), and is never trusted beyond being a number."""
    assert Tokens.from_dict({"input": 10.0, "output": 4.0, "calls": 1.0, "estimated": True}) == Tokens(10, 4, 1, True)
    for junk in (None, "x", [], {"input": -5, "output": "9", "calls": True, "estimated": "yes"}, {"input": 1.5}):
        assert Tokens.from_dict(junk) == Tokens()
    ledger = Ledger()
    ledger.merge("not a dict"); ledger.merge({"by_role": {"x": {"input": "NaN"}}}); ledger.merge(None)
    assert ledger.to_dict()["calls"] == 0
    ledger.merge({"input": 7, "output": 3, "calls": 1})                       # totals without roles are kept, under one name
    assert ledger.by_role == {"sub-agents": Tokens(7, 3, 1)}


def test_a_line_for_a_person_and_nothing_when_no_model_ran():
    d = Ledger(); d.add("lead", Tokens(1200, 34, 2, estimated=True))
    assert tokens.describe(d.to_dict()) == "1,234 tokens (in 1,200, out 34) in 2 model calls, estimated"
    assert tokens.describe(Tokens(5, 5, 1).to_dict()) == "10 tokens (in 5, out 5) in 1 model call"
    assert tokens.describe(None) == tokens.describe({}) == "" and tokens.lines(None) == []
    assert tokens.lines(d.to_dict())[1] == "- lead: 1,234 (in 1,200, out 34, 2 calls)"


# ---------------------------------------------------------------- counting the calls

def test_the_offline_stand_in_estimates_and_says_so(monkeypatch):
    monkeypatch.setattr(llm, "LIVE", False); monkeypatch.setattr(llm.random, "uniform", lambda a, b: 0)
    turn = asyncio.run(llm.chat("critic", [{"role": "user", "content": "check the tone of this long enough sentence"}], []))
    assert turn.usage.calls == 1 and turn.usage.estimated and turn.usage.input > 5 and turn.usage.output > 5
    longer = asyncio.run(llm.chat("critic", [{"role": "user", "content": "x" * 4000}], []))
    assert longer.usage.input > turn.usage.input + 900                       # about four characters a token


def test_a_live_call_is_counted_from_the_apis_own_numbers(monkeypatch):
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=None, cache_read_input_tokens=7)
    async def create(**kw): return SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")], usage=usage)
    async def client(key=""): return SimpleNamespace(messages=SimpleNamespace(create=create))
    monkeypatch.setattr(llm, "LIVE", True); monkeypatch.setattr(llm, "_client", client)
    turn = asyncio.run(llm.chat("critic", [{"role": "user", "content": "hello"}], []))
    assert turn.text == "hi" and turn.usage == Tokens(17, 5, 1, cache_read=7) and not turn.usage.estimated   # cache reads are billed input too


def test_an_llm_agent_counts_every_model_call_of_the_task(monkeypatch):
    first, second = call("word_counter", text="a b"), text("done")
    first.usage, second.usage = Tokens(100, 20, 1), Tokens(150, 30, 1)
    script(monkeypatch, first, second)
    job = job_for("note_keeper")
    work(LLMAgent("note_keeper", 9400), job)
    assert job.ledger.to_dict() == {"input": 250, "output": 50, "total": 300, "calls": 2,
                                    "by_role": {"note_keeper": {"input": 250, "output": 50, "total": 300, "calls": 2}}}


# ---------------------------------------------------------------- the answer carries them

def tokens_of(role, task, tmp_path, monkeypatch, runnable=None):
    kw = {"runnable": runnable} if runnable else {}
    r, lines = run_agent(role, task, tmp_path, monkeypatch, **kw)
    return r, r["tokens"]


def test_a_plain_agent_answers_with_zero_tokens(tmp_path, monkeypatch):
    r, t = tokens_of("word_counter", "One two three.", tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert t == {"input": 0, "output": 0, "total": 0, "calls": 0, "by_role": {}}


def test_an_llm_agent_answers_with_what_it_spent(tmp_path, monkeypatch):
    r, t = tokens_of("critic", "Check the tone of: thanks a lot", tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert t["calls"] == 1 and t["estimated"] is True and t["input"] > 0 and t["output"] > 0 and t["total"] == t["input"] + t["output"]
    assert list(t["by_role"]) == ["critic"]


def test_a_loop_agents_answer_includes_its_sub_agents(tmp_path, monkeypatch):
    r, t = tokens_of("generalist", "Go [delegate: critic -> check the tone | word_counter -> One two three.]", tmp_path, monkeypatch)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert set(t["by_role"]) == {"generalist", "critic"}                       # the plain word_counter spent nothing
    assert t["by_role"]["generalist"]["calls"] == 2 and t["by_role"]["critic"]["calls"] == 1 and t["calls"] == 3
    assert t["total"] == sum(v["total"] for v in t["by_role"].values()) and t["input"] == sum(v["input"] for v in t["by_role"].values())


def test_a_failed_task_still_says_what_it_cost(tmp_path, monkeypatch):
    """The lead makes its model call, then its sub-agents cannot start: the failure carries the call that was already spent."""
    import test_agent
    proc_code = test_agent.BAD_LEAD
    import subprocess, sys
    from functions.core.runnable import free_port
    from functions.serve import send_task
    from test_agent import wait_for_card
    monkeypatch.delenv("LLM_CORE_API_KEY", raising=False); monkeypatch.setenv("A2A_REGISTRY", str(tmp_path))
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-c", proc_code, "lead", str(port)], stderr=subprocess.DEVNULL)
    try:
        async def go():
            await wait_for_card(port)
            return await send_task(f"http://127.0.0.1:{port}", "do A and B")
        r = asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert r["state"] == TaskState.TASK_STATE_FAILED
    assert r["tokens"]["calls"] == 1 and r["tokens"]["by_role"]["lead"]["calls"] == 1


# ---------------------------------------------------------------- the session keeps them

TOKENS = {"input": 900, "output": 100, "total": 1000, "calls": 3, "estimated": True,
          "by_role": {"lead": {"input": 700, "output": 60, "total": 760, "calls": 2}, "critic": {"input": 200, "output": 40, "total": 240, "calls": 1}}}


def test_the_result_step_keeps_the_tokens_and_the_markdown_shows_them():
    doc = Session()
    doc.start("t1", "lead", "Compare A and B")
    doc.finish("t1", "A wins", tokens=TOKENS)
    result = doc.steps[-1]
    assert result["type"] == "result" and result["tokens"] == TOKENS
    md = doc.markdown()
    assert "### Tokens" in md and "- **Total:** 1,000 tokens (in 900, out 100) in 3 model calls, estimated" in md
    assert "- lead: 760 (in 700, out 60, 2 calls)" in md and "- critic: 240 (in 200, out 40, 1 call)" in md
    assert json.loads(json.dumps(doc.to_json()))["steps"][-1]["tokens"] == TOKENS


def test_a_result_without_tokens_has_no_tokens_field_and_no_section():
    doc = Session()
    doc.start("t1", "dummy", "hello")
    doc.finish("t1", "hi")
    assert "tokens" not in doc.steps[-1] and "### Tokens" not in doc.markdown()
    doc.start("t2", "word_counter", "x")
    doc.finish("t2", "{}", tokens={"input": 0, "output": 0, "total": 0, "calls": 0, "by_role": {}})
    assert "### Tokens" not in doc.markdown()                                  # no model was called: nothing to show


def test_a_failed_results_tokens_are_kept_too():
    doc = Session()
    doc.start("t1", "lead", "x")
    doc.finish("t1", "boom", ok=False, tokens=TOKENS)
    assert doc.steps[-1]["ok"] is False and doc.steps[-1]["tokens"] == TOKENS and "### Failed" in doc.markdown()
