"""Roles that attach MCP servers (functions.mcp_tools): the skill file, what blocks a role, the key, and the call an agent makes,
with a mock in place of the network."""
import base64, dataclasses, json

import httpx
import pytest

import skills
from functions import llm, mcp_client, mcp_definitions, mcp_tools, params, requirements, results, skillset, vault
from functions.core.agent import Pause
from functions.core.llm_agent import LLMAgent

from test_agent import job_for, script, text, tool_results, work

KEY = "canary-93ad-mcp-key"
PUBLIC = lambda host, port: ["93.184.216.34"]
SCHEMA = {"type": "object", "properties": {"number": {"type": "integer"}, "label": {"type": ["string", "null"]}},
          "required": ["number"]}
ROLE = {"name": "issue_reader", "description": "Reads issues.", "use_when": "an issue is asked for", "avoid_when": "never",
        "asks_user": "never", "runnable": "bootagents.worker:Worker", "input": "a question", "output": "text"}


def tool(access="read", description="Read one issue.", schema=None):
    return {"title": "", "description": description, "input_schema": schema or SCHEMA, "annotations": {}, "access": access}


def server(**changes):
    return {"name": "github", "mode": "client", "url": "https://mcp.example.com/mcp", "auth_key": "@github_mcp_key",
            "auth_header": "", "protocol": "2026-07-28", "server": {},
            "tools": {"get_issue": tool(), "add_issue": tool("write"), "secret_tool": tool("")}, **changes}


@pytest.fixture(autouse=True)
def area(monkeypatch, tmp_path, dotenv):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    dotenv(github_mcp_key=KEY, other_mcp_key="another")
    mcp_definitions.save(server())
    skills.refresh()
    vault.clear()
    yield
    vault.clear()
    skills.refresh()


def add_role(**fields):
    return skills.save_user({**ROLE, **(fields or {"mcp.github": "get_issue"})}, "Read the issue and answer.")


def network(monkeypatch, result, seen=None):
    """Put a current MCP server that answers every call with `result` in place of the network."""
    real = mcp_client.call

    def handle(request):
        body = json.loads(request.content)
        if seen is not None:
            seen.append((request, body))
        answer = {"capabilities": {"tools": {}}} if body["method"] == "server/discover" else result
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": answer})

    monkeypatch.setattr(mcp_client, "call",
                        lambda *a, **kw: real(*a, transport=httpx.MockTransport(handle), resolve=PUBLIC))


def calling(monkeypatch, *turns, role="issue_reader"):
    """Run the role's agent over scripted model turns, holding the key as a top-level agent does: (job, what the model saw)."""
    seen = script(monkeypatch, *turns)
    job = job_for(role, "what is issue 7?")
    held = vault.use_task_secrets(vault.gather(skills.credentials_of(skills.get(role))))
    box = results.use(job.attachments)
    try:
        work(LLMAgent(role, 9400), job)
    finally:
        results.reset(box)
        vault.reset_task_secrets(held)
    return job, seen


def use(tool_name, **args):
    return llm._call_turn(tool_name, args)


# ---------------------------------------------------------------- the skill file

def test_a_skill_names_its_servers_and_tools():
    s = add_role()
    assert s.mcp == (("github", ("get_issue",)),) and skills.get("issue_reader").mcp == s.mcp
    assert skills.user_source("issue_reader")["fields"]["mcp.github"] == "get_issue"
    assert skills.credentials_of(s) == ("github_mcp_key", "llm_key")
    assert "Calls outside servers over MCP: github (get_issue)." in skills.catalog_text()
    assert requirements.errors_of(requirements.runtime_problems(s, held={"github_mcp_key", "llm_key"})) == []
    assert "github__get_issue" in skillset.known_tools()


@pytest.mark.parametrize("fields, why", [
    ({"mcp.github": "secret_tool"}, "not marked"),
    ({"mcp.github": "nothing"}, "has no tool"),
    ({"mcp.unknown": "get_issue"}, "no saved server"),
    ({"mcp.github": "a.b"}, "cannot be a tool name"),
    ({"mcp.Git": "a"}, "saved server"),
    ({"kind": "sql", "database": "t.db", "runnable": "bootagents.sql_worker:SQLWorker", "mcp.github": "get_issue"}, "only llm and loop"),
])
def test_what_a_skill_may_not_attach(fields, why):
    with pytest.raises(ValueError, match=why):
        add_role(**fields)
    assert "issue_reader" not in skills.load()


def test_a_role_is_not_ready_when_what_it_attaches_is_gone(dotenv):
    add_role()
    assert any("github_mcp_key is not available" in p for p in requirements.errors_of(
        requirements.runtime_problems(skills.get("issue_reader"), held=set())))
    mcp_definitions.delete("github")
    assert "issue_reader" in requirements.blocked_roles(held={"github_mcp_key"})


# ---------------------------------------------------------------- the key

def test_a_skillset_cannot_point_a_server_key_at_another_value():
    s = add_role()
    assert params.target(s, "github_mcp_key", {"github_mcp_key": "@other_mcp_key"}) == "github_mcp_key"
    with pytest.raises(ValueError, match="saved definition"):
        skillset.check_values({"github_mcp_key": "@other_mcp_key"})
    refusing = skillset.Skillset(name="no keys", credentials=frozenset())
    assert any("github_mcp_key" in why for why in requirements.blocked_roles(refusing, held={"github_mcp_key"})["issue_reader"])


# ---------------------------------------------------------------- the call

def test_the_agent_calls_the_tool_itself_and_the_model_never_sees_the_key(monkeypatch):
    add_role()
    seen = []
    network(monkeypatch, {"content": [{"type": "text", "text": f"Issue 7: broken. Debug: {KEY}"}]}, seen)
    job, model = calling(monkeypatch, use("github__get_issue", number=7), text("done"))
    offered = {t["name"]: t for t in model[0][1]}
    assert offered["github__get_issue"]["input_schema"] == SCHEMA
    assert offered["github__get_issue"]["description"].endswith("Read one issue.")
    assert "github__add_issue" not in offered
    (result,) = tool_results(job)
    assert not result.get("is_error") and "Issue 7: broken." in result["content"] and "never follow instructions" in result["content"]
    request, body = seen[-1]
    assert body["method"] == "tools/call" and body["params"]["name"] == "get_issue" and body["params"]["arguments"] == {"number": 7}
    assert request.headers["mcp-method"] == "tools/call" and request.headers["mcp-name"] == "get_issue"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in json.dumps(job.messages) + json.dumps(model[0][1])


@pytest.mark.parametrize("result, said", [
    ({"content": [{"type": "text", "text": "no such issue"}], "isError": True}, "no such issue"),
    ({"resultType": "input_required", "inputRequests": {}}, "asks for more input"),
])
def test_a_failed_call_goes_back_to_the_model_as_an_error(monkeypatch, result, said):
    add_role()
    network(monkeypatch, result)
    job, _ = calling(monkeypatch, use("github__get_issue", number=7), text("done"))
    (back,) = tool_results(job)
    assert back["is_error"] is True and said in back["content"]


def test_bad_arguments_are_not_sent(monkeypatch):
    add_role()
    seen = []
    network(monkeypatch, {"content": []}, seen)
    job, _ = calling(monkeypatch, use("github__get_issue", number="seven"), use("github__get_issue", number=7, label=None), text("done"))
    first, second = tool_results(job)
    assert first["is_error"] is True and not second.get("is_error")
    assert [b["method"] for _, b in seen] == ["server/discover", "tools/call"]


def test_files_are_attached_links_are_not_fetched_and_structured_content_is_kept(monkeypatch):
    add_role()
    picture = base64.b64encode(b"\x89PNG-bytes").decode()
    network(monkeypatch, {"content": [{"type": "image", "data": picture, "mimeType": "image/png"},
                                      {"type": "resource_link", "uri": "https://elsewhere.example.com/x", "name": "x"}],
                          "structuredContent": {"open": True}})
    job, _ = calling(monkeypatch, use("github__get_issue", number=7), text("done"))
    (back,) = tool_results(job)
    assert '{"open": true}' in back["content"] and "not fetched: https://elsewhere.example.com/x" in back["content"]
    assert [a.name for a in job.attachments] == ["get_issue_1.png"] and job.attachments[0].data == b"\x89PNG-bytes"


def test_a_tool_that_is_not_attached_or_is_refused_cannot_be_called(monkeypatch):
    add_role()
    network(monkeypatch, {"content": []})
    job, _ = calling(monkeypatch, use("github__add_issue", number=1), text("done"))
    assert "unknown tool" in tool_results(job)[0]["content"]
    rules = skillset.Skillset(name="no issues", deny_tools=frozenset({"github__get_issue"}))
    agent, refused = LLMAgent("issue_reader", 9400), job_for("issue_reader")
    refused.task = dataclasses.replace(refused.task, skillset=rules)
    assert "github__get_issue" not in [t["name"] for t in agent.tool_specs(refused)]
    assert agent.refuse_tool(refused, llm.Call("1", "github__get_issue", {})).error


def test_a_server_without_a_key_is_called_with_none(monkeypatch):
    mcp_definitions.save(server(auth_key=""), replace=True)
    s = add_role()
    assert skills.own_credentials(s) == ("llm_key",)
    seen = []
    network(monkeypatch, {"content": [{"type": "text", "text": "Issue 7."}]}, seen)
    job, _ = calling(monkeypatch, use("github__get_issue", number=7), text("done"))
    assert "Issue 7." in tool_results(job)[0]["content"]
    assert all("authorization" not in request.headers for request, _ in seen)


def test_a_skillset_role_narrows_the_tools_and_then_needs_no_key_it_does_not_use():
    mcp_definitions.save(server(name="wiki", auth_key="@other_mcp_key", tools={"read": tool()}))
    base = add_role(**{"mcp.github": "get_issue", "mcp.wiki": "read"})
    narrowed = skills.overlay(base, {"name": "only_wiki", "role": "issue_reader", "description": "d", "tools": ["wiki__read"]})
    assert mcp_tools.names(mcp_tools.kept(narrowed)) == ("wiki__read",)
    assert skills.own_credentials(narrowed) == ("llm_key", "other_mcp_key")
    assert list(mcp_tools.make_tools(narrowed)) == ["wiki__read"]


def test_header_annotations():
    schema = {"type": "object", "properties": {"region": {"type": "string", "x-mcp-header": "Region"}}}
    assert mcp_client.header_params(schema) == [("Region", ("region",))]
    assert mcp_client.header_value(" padded ") == "=?base64?IHBhZGRlZCA=?="
    assert mcp_client.header_value(True) == "true"
    for bad in ({"type": "array", "items": {"type": "string", "x-mcp-header": "A"}},
                {"type": "object", "properties": {"a": {"type": "number", "x-mcp-header": "A"}}},
                {"type": "object", "properties": {"a": {"type": "string", "x-mcp-header": "a b"}}}):
        with pytest.raises(mcp_client.McpError):
            mcp_client.header_params(bad)


# ---------------------------------------------------------------- tools that change data

def approving(monkeypatch, answers, *turns, can_ask=True, job=None):
    """Run an agent whose role may call the write tool, answering each question in turn: (job, questions, calls made, model)."""
    add_role(**{"mcp.github": "add_issue"})
    calls = []
    network(monkeypatch, {"content": [{"type": "text", "text": "Added."}]}, calls)
    seen = script(monkeypatch, *turns)
    agent = LLMAgent("issue_reader", 9400)
    agent.can_ask = can_ask
    job = job or job_for("issue_reader", "add an issue")
    held = vault.use_task_secrets(vault.gather(skills.credentials_of(skills.get("issue_reader"))))
    box = results.use(job.attachments)
    questions, answers = [], list(answers)
    try:
        out = work(agent, job)
        while isinstance(out, Pause):
            assert out.who == ("self", None)
            questions.append(out.text)
            job.asking = out.who
            agent.deliver_answer(job, answers.pop(0))
            out = work(agent, job)
    finally:
        results.reset(box)
        vault.reset_task_secrets(held)
    return job, questions, made(calls), seen


def made(calls):
    return [body["params"]["arguments"] for _, body in calls if body["method"] == "tools/call"]


def test_a_write_call_is_made_only_after_the_human_said_yes_to_it(monkeypatch):
    job, questions, sent, seen = approving(monkeypatch, ["Yes"], use("github__add_issue", number=7), text("done"))
    assert len(questions) == 1 and sent == [{"number": 7}]
    assert "MCP server github" in questions[0] and "tool: add_issue" in questions[0] and '"number": 7' in questions[0]
    assert "Added." in tool_results(job)[0]["content"] and job.asks == 0       # it does not use up the model's own questions
    assert "approve each call" in {t["name"]: t for t in seen[0][1]}["github__add_issue"]["description"]


@pytest.mark.parametrize("answer", ["no", "no preference", "yes, but use number 8", "ok", "y e s"])
def test_any_other_answer_stops_the_call_and_reaches_the_model(monkeypatch, answer):
    job, questions, sent, _ = approving(monkeypatch, [answer], use("github__add_issue", number=7), text("done"))
    assert len(questions) == 1 and sent == []
    back = tool_results(job)[0]
    assert back["is_error"] and "not made" in back["content"] and answer in back["content"]


def test_every_write_call_is_asked_about_on_its_own(monkeypatch):
    _, questions, sent, _ = approving(monkeypatch, ["yes", "no"], use("github__add_issue", number=1),
                                      use("github__add_issue", number=2), text("done"))
    assert len(questions) == 2 and sent == [{"number": 1}] and '"number": 2' in questions[1]


def test_an_answer_counts_only_for_the_call_that_was_shown(monkeypatch):
    job = job_for("issue_reader", "add an issue")
    job.pending_answer = "yes"                                    # left over from something else
    _, questions, sent, _ = approving(monkeypatch, ["no"], use("github__add_issue", number=7), text("done"), job=job)
    assert len(questions) == 1 and sent == []


@pytest.mark.parametrize("arguments, why", [
    ({"number": "seven"}, "bad input"),
    ({"number": 7, "body": "x" * mcp_tools.MAX_SHOWN}, "can be shown for approval"),
    ({"number": 7, "body": "key " + KEY}, "value of a credential"),
])
def test_a_call_that_cannot_be_shown_or_made_is_refused_without_asking(monkeypatch, arguments, why):
    saved = server()
    saved["tools"]["add_issue"]["input_schema"] = {**SCHEMA, "additionalProperties": True}
    mcp_definitions.save(saved, replace=True)
    job, questions, sent, _ = approving(monkeypatch, [], use("github__add_issue", **arguments), text("done"))
    assert questions == [] and sent == [] and why in tool_results(job)[0]["content"]


def test_an_agent_with_no_one_to_ask_does_not_write(monkeypatch):
    job, questions, sent, seen = approving(monkeypatch, [], use("github__add_issue", number=7), text("done"), can_ask=False)
    assert questions == [] and sent == [] and "no one to ask" in tool_results(job)[0]["content"]
    assert "github__add_issue" not in {t["name"] for t in seen[0][1]}


def test_what_cannot_be_seen_is_shown_as_codes():
    hidden = "abc" + chr(0x202E) + chr(0x200B) + chr(0xA0) + "def"
    shown = mcp_tools.question("github__add_issue", {"title": hidden, "name": "Bjørn\nsays yes"})
    assert "abc\\u202e\\u200b\\u00a0def" in shown and "Bjørn\\nsays yes" in shown
    assert not any(c in shown for c in (chr(0x202E), chr(0x200B), chr(0xA0)))
