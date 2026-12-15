"""The service id: set in the environment (BOOTAGENTS_SERVICE_ID), it follows a task through every message between the
agents (the task, its answers, log lines, questions, result, failure) and is stored under `settings` in the session."""
import asyncio, json, subprocess, sys
from types import SimpleNamespace
import pytest
from a2a.helpers import new_text_message
from a2a.types import SendMessageRequest, TaskState
from google.protobuf.json_format import MessageToDict
from bootagents.worker import Worker
from functions.core import loop_agent
from functions.core.agent import Job, wait_for_card
from functions.core.llm_agent import LLMAgent
from functions.core.runnable import free_port
from functions.session import Session
from functions.serve import connect, send_task
from functions.task import SERVICE_KEY, Task, service_id, service_of, with_service
from test_agent import BAD_LEAD, FakeUp


# ---------------------------------------------------------------- the setting

def test_the_service_id_comes_from_the_environment(monkeypatch):
    assert service_id() == ""
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "  shop-7  ")
    assert service_id() == "shop-7"
    for ok in ("a", "svc.eu-1:prod", "team/app@2", "9lives", "x" * 64):
        monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", ok); assert service_id() == ok


@pytest.mark.parametrize("bad", ["", "   ", "-lead", "has space", "two\nlines", "semi;colon", "x" * 65, "ünï", '{"a": 1}'])
def test_a_service_id_that_is_not_plain_is_ignored(monkeypatch, bad):
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", bad)
    assert service_id() == ""


def test_a_message_carries_the_service_id_and_only_a_plain_one():
    msg = with_service(new_text_message("hi", role=1), "shop-7")
    assert MessageToDict(msg.metadata) == {SERVICE_KEY: "shop-7"} and service_of(msg) == "shop-7"
    plain = with_service(new_text_message("hi", role=1), "")
    assert MessageToDict(plain.metadata) == {} and service_of(plain) == ""            # nothing to stamp: no key
    junk = new_text_message("hi", role=1); junk.metadata.update({SERVICE_KEY: "not plain!"})
    assert service_of(junk) == ""
    keep = new_text_message("hi", role=1); keep.metadata.update({"parent_task": "p1"})
    assert MessageToDict(with_service(keep, "s").metadata) == {"parent_task": "p1", SERVICE_KEY: "s"}   # beside the other keys


# ---------------------------------------------------------------- an agent's own messages

def agent_with(job_service):
    agent = LLMAgent("critic", 9400)
    agent.jobs["t1"] = Job(Task("t1", "x", "critic", service_id=job_service))
    return agent, SimpleNamespace(task_id="t1")


def test_an_agents_messages_carry_the_service_id_of_the_task_they_belong_to(monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "from-env")
    agent, up = agent_with("from-caller")
    assert service_of(agent.message(up, "a log line")) == "from-caller"                    # the task's, not the process's
    assert service_of(agent.message(SimpleNamespace(task_id="other"), "no such task")) == "from-env"


def test_a_log_line_a_question_and_a_result_all_carry_it():
    class Up(FakeUp):
        async def add_artifact(self, parts, name=None, metadata=None): self.sent.append(("artifact", metadata))
        async def complete(self): pass
        async def requires_input(self, message): self.sent.append(("question", message))
    agent, _ = agent_with("svc-1")
    up = Up(); up.task_id = "t1"
    asyncio.run(agent.say(up, "working"))
    asyncio.run(up.requires_input(agent.message(up, "which one?")))
    asyncio.run(agent.finish(agent.jobs["t1"], up, "the answer"))
    log, (_, question), (_, meta) = up.sent[0], up.sent[1], up.sent[-1]
    assert service_of(log) == "svc-1" and service_of(question) == "svc-1" and meta[SERVICE_KEY] == "svc-1"


def test_a_task_without_a_service_id_adds_no_key_to_its_result():
    agent, up = agent_with("")
    class Up(FakeUp):
        async def add_artifact(self, parts, name=None, metadata=None): self.sent.append(metadata)
        async def complete(self): pass
    fake = Up(); fake.task_id = "t1"
    asyncio.run(agent.finish(agent.jobs["t1"], fake, "x"))
    assert SERVICE_KEY not in fake.sent[-1]


def test_a_sub_agent_is_given_the_service_id_of_its_parents_task_and_the_answers_too(monkeypatch):
    sent = []
    class Client:
        def send_message(self, request):
            sent.append(request.message)
            async def stream():
                if False: yield
            return stream()
        async def close(self): pass
    async def fake_connect(url): return Client()
    monkeypatch.setattr(loop_agent, "connect", fake_connect)
    agent = loop_agent.LoopAgent("generalist", 9300)
    job = Job(Task("parent-1", "x", "generalist", service_id="svc-9"))
    asyncio.run(agent.run_child(job, {"role": "critic", "task": "check it"}, 1234))
    assert len(sent) == 1 and service_of(sent[0]) == "svc-9" and MessageToDict(sent[0].metadata)["parent_task"] == "parent-1"


# ---------------------------------------------------------------- real processes

async def stamps(port, text, service):
    """Send a task by hand and return the service id on each message the agent sent back, by kind."""
    client = await connect(f"http://127.0.0.1:{port}")
    got = []
    msg = with_service(new_text_message(text, role=1), service)
    stream = client.send_message(SendMessageRequest(message=msg))
    async for r in stream:
        k = r.WhichOneof("payload")
        if k == "status_update" and r.status_update.status.message.parts:
            got.append(("status", MessageToDict(r.status_update.status.message.metadata).get(SERVICE_KEY)))
        elif k == "artifact_update":
            got.append(("artifact", MessageToDict(r.artifact_update.artifact.metadata).get(SERVICE_KEY)))
    await client.close()
    return got


def start(role, tmp_path, monkeypatch, env_id):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    if env_id: monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", env_id)
    port = free_port()
    return port, Worker.popen(role, port)


def test_a_task_keeps_its_service_id_through_the_logs_the_sub_agents_and_the_result(tmp_path, monkeypatch):
    port, proc = start("generalist", tmp_path, monkeypatch, "stack-env")
    task = "Go [delegate: critic -> check the tone | word_counter -> One two three.]"
    try:
        async def go():
            await wait_for_card(port, proc)
            return await stamps(port, task, "caller-svc")
        got = asyncio.run(asyncio.wait_for(go(), 120))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    kinds = {k for k, _ in got}
    assert kinds == {"status", "artifact"} and len(got) >= 6
    assert {s for _, s in got} == {"caller-svc"}                  # every log line and the result: the caller's id, not the stack's


def test_without_a_service_id_from_the_caller_the_agent_uses_the_stacks(tmp_path, monkeypatch):
    port, proc = start("word_counter", tmp_path, monkeypatch, "stack-env")
    try:
        async def go():
            await wait_for_card(port, proc)
            return await stamps(port, "One two three.", ""), await send_task(f"http://127.0.0.1:{port}", "One two", service="")
        got, plain = asyncio.run(asyncio.wait_for(go(), 120))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert got and {s for _, s in got} == {"stack-env"} and plain["service_id"] == "stack-env"


def test_send_task_uses_the_environment_unless_told_otherwise_and_returns_the_answers_id(tmp_path, monkeypatch):
    port, proc = start("word_counter", tmp_path, monkeypatch, None)
    try:
        async def go():
            await wait_for_card(port, proc)
            url = f"http://127.0.0.1:{port}"
            monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "client-env")
            return await send_task(url, "One two"), await send_task(url, "One two", service="explicit")
        a, b = asyncio.run(asyncio.wait_for(go(), 120))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert (a["service_id"], b["service_id"]) == ("client-env", "explicit")


def test_a_failed_task_carries_the_service_id_too(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False); monkeypatch.setenv("A2A_REGISTRY", str(tmp_path))
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-c", BAD_LEAD, "lead", str(port)], stderr=subprocess.DEVNULL)
    try:
        async def go():
            await wait_for_card(port)
            return await send_task(f"http://127.0.0.1:{port}", "do A and B", service="svc-fail")
        r = asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert r["state"] == TaskState.TASK_STATE_FAILED and r["service_id"] == "svc-fail"


# ---------------------------------------------------------------- the session

def test_the_session_has_a_settings_tag_with_the_service_id(monkeypatch):
    assert Session().to_json()["settings"] == {"service_id": None}                      # not set: null, the tag is still there
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "shop-7")
    doc = Session(name="d")
    assert list(doc.to_json()) == ["name", "settings", "steps"] and doc.to_json()["settings"] == {"service_id": "shop-7"}
    assert doc.snapshot()["settings"] == {"service_id": "shop-7"}
    assert "Service id: shop-7" in doc.markdown()


def test_the_settings_are_saved_in_the_file_and_follow_a_new_session(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "shop-7")
    doc = Session(tmp_path, "first")
    doc.start("t1", "lead", "x"); doc.finish("t1", "y")
    saved = json.loads((tmp_path / "first.json").read_text(encoding="utf-8"))
    assert saved["settings"] == {"service_id": "shop-7"} and list(saved) == ["name", "settings", "steps"]
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "shop-8")
    doc.new("second")
    assert doc.settings == {"service_id": "shop-8"} and doc.steps == []
    doc.rename("renamed")
    assert doc.settings == {"service_id": "shop-8"}


def test_the_markdown_names_the_service_only_when_there_is_one(monkeypatch):
    assert Session(name="d").markdown() == "# d\n"
    monkeypatch.setenv("BOOTAGENTS_SERVICE_ID", "shop-7")
    assert Session(name="d").markdown().splitlines()[:3] == ["# d", "", "Service id: shop-7"]
