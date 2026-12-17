"""Tests for the offline stand-in paths of functions.llm (no API key, no network), and for how the live path gets its client
and reads a reply (against a fake `anthropic` module: nothing here calls the real API)."""
import asyncio
import sys
import threading
import time
from types import SimpleNamespace
import pytest
import json
from functions import llm

SPAWN_AND_ASK = [llm.spawn_tool(), llm.ASK_TOOL]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "LIVE", False)
    monkeypatch.setattr(llm.random, "uniform", lambda a, b: 0)


def chat(role, messages, tools):
    return asyncio.run(llm.chat(role, messages, tools))


def first(task):
    return [{"role": "user", "content": task}]


def after_call(task, name, args, result):
    """The history after the model called one tool and got its result."""
    return first(task) + [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": name, "input": args}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": result}]}]


@pytest.fixture
def fake_anthropic(monkeypatch):
    """A stand-in `anthropic` module whose client takes 0.4s to build (the real import takes seconds); records what it was asked."""
    seen = SimpleNamespace(built_on=[], requests=[], reply=[SimpleNamespace(type="text", text="hello from claude")])

    class Messages:
        async def create(self, **kw):
            seen.requests.append(kw)
            return SimpleNamespace(content=seen.reply)

    class Client:
        def __init__(self, api_key=None):
            seen.built_on.append(threading.get_ident())
            time.sleep(0.4)
            self.messages = Messages()

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(AsyncAnthropic=Client))
    monkeypatch.setattr(llm, "LIVE", True)
    monkeypatch.setattr(llm, "CACHE", False)                      # (the shape with cache marks is tested in test_token_use)
    monkeypatch.setattr(llm, "_client_cache", None)
    return seen


def test_the_live_client_is_built_once_and_off_the_event_loop(fake_anthropic):
    """Building it on the event loop froze the agent for seconds: it could not answer /status, and the monitor hid it."""
    async def go():
        gaps = []
        async def ticker():                                    # stands in for /status and the streaming of updates
            last = time.perf_counter()
            for _ in range(10):
                await asyncio.sleep(0.05); now = time.perf_counter(); gaps.append(now - last - 0.05); last = now
        watch = asyncio.create_task(ticker())
        first_turn = await llm.chat("critic", first("one"), [])
        second_turn = await llm.chat("critic", first("two"), [])
        await watch
        return first_turn, second_turn, max(gaps)
    first_turn, second_turn, longest_stall = asyncio.run(go())
    assert first_turn.text == second_turn.text == "hello from claude"
    assert len(fake_anthropic.built_on) == 1 and fake_anthropic.built_on[0] != threading.get_ident()   # once, in a worker thread
    assert longest_stall < 0.25                                                                          # the loop kept running
    assert [r["messages"][0]["content"] for r in fake_anthropic.requests] == ["one", "two"]


def test_a_live_reply_with_text_and_a_tool_call_becomes_a_turn(fake_anthropic):
    fake_anthropic.reply = [SimpleNamespace(type="text", text="Let me check. "),
                            SimpleNamespace(type="tool_use", id="toolu_1", name="note_find", input={"query": "x"}),
                            SimpleNamespace(type="thinking", text="ignored")]
    tool = {"name": "note_find", "description": "d", "input_schema": {"type": "object"}}
    turn = asyncio.run(llm.chat("critic", first("find x"), [tool]))
    assert turn.text == "Let me check. " and [(c.id, c.name, c.input) for c in turn.calls] == [("toolu_1", "note_find", {"query": "x"})]
    assert turn.blocks == [{"type": "text", "text": "Let me check. "},
                           {"type": "tool_use", "id": "toolu_1", "name": "note_find", "input": {"query": "x"}}]
    assert fake_anthropic.requests[0]["tools"] == [tool] and fake_anthropic.requests[0]["model"] == llm.MODEL


def test_live_the_brief_goes_into_the_system_prompt_and_the_task_stays_the_first_message(fake_anthropic):
    brief = "Recent exchanges, oldest first:\n\nHuman: list cities\nResult: Oslo, Bergen"
    asyncio.run(llm.chat("critic", first("make it CSV"), [], brief))
    asyncio.run(llm.chat("critic", first("no brief"), []))
    with_brief, without = fake_anthropic.requests
    assert "Human: list cities\nResult: Oslo, Bergen" in with_brief["system"] and "NEW request" in with_brief["system"]
    assert with_brief["messages"][0]["content"] == "make it CSV"
    assert "Oslo" not in without["system"] and "NEW request" not in without["system"]
    assert "NEW request" not in llm.system_prompt("critic", False)


def test_offline_the_brief_is_ignored_so_the_stand_in_still_works_from_the_task_alone():
    with_brief = asyncio.run(llm.chat("critic", first("compare a and b"), [], "Human: x\nResult: y"))
    assert with_brief.text == asyncio.run(llm.chat("critic", first("compare a and b"), [])).text != ""


def test_the_context_role_answers_with_the_goal_and_the_latest_event_and_never_asks():
    from functions import context
    text = context.payload("suggest which database to pick", "critic", None, [], "the human answered: free")
    for tools in ([], [llm.ASK_TOOL]):                                  # the words suggest/pick would make any other agent ask
        turn = chat("context", first(text), tools)
        assert turn.calls == [] and turn.text == "Goal: suggest which database to pick. Latest: the human answered: free"


def test_lead_first_turn_spawns_a_plan():
    turn = chat("lead", first("Compare SQLite and Postgres, and suggest which to pick"), SPAWN_AND_ASK)
    assert [c.name for c in turn.calls] == ["spawn_subagents"]
    assert [s["role"] for s in turn.calls[0].input["subagents"]] == ["worker1", "worker2", "worker3"]


def test_lead_falls_back_to_default_roles():
    turn = chat("lead", first("hello"), SPAWN_AND_ASK)
    assert [s["role"] for s in turn.calls[0].input["subagents"]] == ["researcher", "analyst", "critic"]


def test_lead_caps_subagents():
    turn = chat("lead", first("one thing; two thing; three thing; four thing; five thing; six thing"), SPAWN_AND_ASK)
    assert len(turn.calls[0].input["subagents"]) == llm.MAX_SUBAGENTS


def test_agent_asks_when_task_needs_a_choice():
    turn = chat("analyst", first("suggest which database to pick"), [llm.ASK_TOOL])
    assert [c.name for c in turn.calls] == ["ask_user"] and "constraints" in turn.calls[0].input["question"]


def test_agent_answers_after_user_reply():
    turn = chat("analyst", after_call("suggest which database to pick", "ask_user", {"question": "?"}, "must be free"), [llm.ASK_TOOL])
    assert not turn.calls and "must be free" in turn.text


def test_agent_delegates_on_marker_when_it_can_spawn():
    turn = chat("analyst", first("Review it [delegate: check facts | check tone]"), SPAWN_AND_ASK)
    subagents = turn.calls[0].input["subagents"]
    assert [(s["role"], s["task"]) for s in subagents] == [("generalist", "check facts"), ("generalist_2", "check tone")]


def test_delegate_marker_can_name_a_catalog_role():
    turn = chat("analyst", first("Go [delegate: word_counter -> One two. | nonsense -> x | check tone]"), SPAWN_AND_ASK)
    assert [(s["role"], s["task"]) for s in turn.calls[0].input["subagents"]] == [
        ("word_counter", "One two."), ("generalist", "nonsense -> x"), ("generalist_2", "check tone")]


def test_agent_without_the_spawn_tool_ignores_the_marker():
    turn = chat("analyst", first("Review it [delegate: a | b]"), [llm.ASK_TOOL])
    assert not turn.calls and "finished" in turn.text


def test_use_marker_calls_the_named_tool():
    tool = {"name": "note_add", "description": "", "input_schema": {}}
    turn = chat("archivist", first('Remember [use: note_add {"text": "buy milk"}]'), [tool])
    assert [(c.name, c.input) for c in turn.calls] == [("note_add", {"text": "buy milk"})]


def test_use_marker_is_ignored_for_a_tool_the_agent_does_not_have():
    turn = chat("analyst", first('Remember [use: note_add {"text": "x"}]'), [llm.ASK_TOOL])
    assert not turn.calls


def test_agent_reports_what_a_tool_returned():
    turn = chat("archivist", after_call("Remember it", "note_add", {"text": "x"}, '{"id": 1}'), [])
    assert not turn.calls and "tool note_add returned" in turn.text and '{"id": 1}' in turn.text


def test_lead_merges_the_sub_agent_reports_after_the_spawn_call():
    history = after_call("req", "spawn_subagents", {"subagents": [{"role": "a", "task": "x"}, {"role": "b", "task": "y"}]},
                         "## a\nfirst\n\n## b\nsecond")
    turn = chat("lead", history, SPAWN_AND_ASK)
    assert not turn.calls
    assert turn.text.startswith("Combined 2 sub-agent reports for: req") and "## a\nfirst" in turn.text


def test_chat_turn_blocks_are_ready_to_append_to_the_history():
    turn = chat("lead", first("hello"), SPAWN_AND_ASK)
    assert [b["type"] for b in turn.blocks] == ["tool_use"] and turn.blocks[0]["id"] == turn.calls[0].id


def test_system_prompt_offers_the_catalog_only_when_spawning_is_allowed():
    assert "spawn_subagents" in llm.system_prompt("analyst", True)
    assert "spawn_subagents" not in llm.system_prompt("analyst", False)


def test_a_planner_is_told_the_current_roles_decide_what_can_be_done_not_earlier_answers():
    """An earlier answer 'my tools only cover contacts and notes' went forward in the brief and made the lead refuse a table it could store."""
    s = llm.system_prompt("lead", True, brief="Human: store it\nResult: I can't create a table.")
    assert "never tell the human that something cannot be done" in s and "- sql [" in s
    assert "do not take that as true now" in s
    assert "do not take that as true now" not in llm.system_prompt("lead", True)


def test_a_spawn_call_with_the_array_as_text_or_a_bad_item_is_an_error_the_model_can_fix_not_a_crash():
    good = [{"role": "critic", "task": "x"}]
    assert llm.subagent_list(good) == good and llm.subagent_list(json.dumps(good)) == good          # JSON text is accepted
    for bad in ("not json", "[]", None, [], ["critic"], [{"role": "critic"}], [{"role": 1, "task": "x"}], {"role": "critic", "task": "x"},
                [{"role": "critic", "task": ""}], [{"role": "critic", "task": "  "}]):
        with pytest.raises(ValueError, match="subagents"):
            llm.subagent_list(bad)
