"""Secrets stored in a skillset: the value lives in the skillset's file and nowhere else. It is stripped from everything that
travels (the message, the session, the registry, logs, API answers) and reaches the agents through the vault, the way the values
of secrets.env do. CANARY stands for a real secret."""
import asyncio, json, os
from types import SimpleNamespace
import pytest
from a2a.types import TaskState
from starlette.testclient import TestClient
import skills
from bootagents import monitor
from bootagents.worker import Worker
from functions import skillset as ss, vault
from functions.core.agent import Agent, wait_for_card
from functions.core.runnable import free_port
from functions.runs import Runs
from functions.serve import send_task
from functions.session import Session
from functions.task import SKILLSET_KEY, skillset_of, with_skillset
from a2a.helpers import new_text_message

CANARY = "CANARY-5b2e90d1c7"
LOCAL = "http://127.0.0.1:9000"
FILE = f"---\nname: vaulted\ncredentials: demo_token, brave_api_key\nsecret.demo_token: {CANARY}\n---\nUse the demo token.\n"


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.setenv(vault.PATH_VAR, str(tmp_path / "no-secrets.env"))          # no secrets.env: the skillset is the only source
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    skills.refresh()
    vault.clear()
    yield
    vault.clear()


def write(tmp_path, text=FILE, name="vaulted"):
    d = tmp_path / "works" / "skillsets"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- the file and the data form

def test_a_secret_line_is_read_written_and_kept_out_of_every_data_form():
    sk = ss.parse(FILE)
    assert sk.secrets == {"demo_token": CANARY} and sk.secret_names == frozenset({"demo_token"})
    assert ss.parse(ss.dump(sk)).secrets == sk.secrets                              # the file round-trips with the value
    for form in (repr(sk), str(sk.to_dict()), sk.to_wire(), sk.summary(), json.dumps(ss.snapshot(sk)), ss.dump(sk, mask=True)):
        assert CANARY not in form
    assert sk.to_dict()["secret_names"] == ["demo_token"] and "secret.demo_token: (hidden)" in ss.dump(sk, mask=True)
    assert not sk.is_open                                                           # it must travel, so the agent knows to read it
    assert ss.from_dict(sk.to_dict()).secrets == {} and ss.from_dict(sk.to_dict()).secret_names == sk.secret_names
    assert "secret_names" not in ss.Skillset(name="plain").to_dict()               # nothing is added for a skillset without secrets


def test_a_message_cannot_bring_secret_values_and_a_bad_secret_line_never_quotes_the_value():
    with pytest.raises(ValueError, match="unknown skillset field 'secrets'"):
        ss.from_dict({"name": "x", "secrets": {"demo_token": CANARY}})
    for text, message in [(f"---\nname: x\nsecret.demo_token {CANARY}\n---\n", "a secret line is"),
                          (f"---\nname: x\nsecret.Bad-Name: {CANARY}\n---\n", "credential names are lowercase"),
                          (f"---\nname: x\nsecret.demo_token: {CANARY}\nsecret.demo_token: {CANARY}2\n---\n", "given twice"),
                          ("---\nname: x\nsecret.demo_token:   \n---\n", "is empty")]:
        with pytest.raises(ValueError, match=message) as e:
            ss.parse(text)
        assert CANARY not in str(e.value)


def test_a_secret_must_be_for_a_credential_of_the_catalog_and_one_line(tmp_path):
    with pytest.raises(ValueError, match="no role of the catalog uses a credential called nope"):
        ss.save(ss.Skillset(name="s", secrets={"nope": "x" * 8}, secret_names=frozenset({"nope"})))
    with pytest.raises(ValueError, match="one line"):
        ss.save(ss.Skillset(name="s", secrets={"demo_token": "a\nb"}, secret_names=frozenset({"demo_token"})))
    ss.save(ss.Skillset(name="s", secrets={"demo_token": CANARY}, secret_names=frozenset({"demo_token"})))
    assert ss.secrets_of("s") == {"demo_token": CANARY}
    assert (tmp_path / "works" / "skillsets" / "s.json").read_text(encoding="utf-8").count(CANARY) == 1
    if os.name != "nt":
        assert (tmp_path / "works" / "skillsets" / "s.json").stat().st_mode & 0o077 == 0     # owner only


def test_secrets_of_never_raises_and_never_reads_outside_the_skillsets_folder(tmp_path):
    write(tmp_path)
    assert ss.secrets_of("vaulted") == {"demo_token": CANARY}
    for name in ("default", "", None, 5, "../../secrets", "..\\x", "missing", "a/b"):
        assert ss.secrets_of(name) == {}, name
    write(tmp_path, "not a skillset file", name="broken")
    assert ss.secrets_of("broken") == {}


# ---------------------------------------------------------------- the vault: a per-task view

def test_task_secrets_shadow_the_process_ones_are_scrubbed_and_are_gone_after_the_task():
    vault.hold({"demo_token": "from-the-file-1111"})
    token = vault.use_task_secrets({"demo_token": CANARY, "brave_api_key": "task-key-22222222", "Bad Name": "x"})
    assert vault.held() == ["brave_api_key", "demo_token"] and vault.available("brave_api_key")
    assert vault.grant(["demo_token", "absent"]) == {"demo_token": CANARY}
    assert vault.scrub(f"a {CANARY} b task-key-22222222") == "a [secret:demo_token] b [secret:brave_api_key]"
    with vault.scope(["demo_token"]):
        assert vault.get("demo_token") == CANARY
    vault.reset_task_secrets(token)
    assert vault.held() == ["demo_token"] and vault.grant(["demo_token"]) == {"demo_token": "from-the-file-1111"}
    assert vault.scrub(f"a {CANARY}") == f"a {CANARY}"                              # no longer held, so no longer known


def test_two_tasks_in_one_process_never_see_each_others_values():
    async def task(value, seen):
        token = vault.use_task_secrets({"demo_token": value})
        try:
            await asyncio.sleep(0.05)                                                  # the other task runs meanwhile
            with vault.scope(["demo_token"]):
                seen.append(await asyncio.to_thread(vault.get, "demo_token"))          # (a tool runs in a thread that inherits the context)
        finally:
            vault.reset_task_secrets(token)

    async def both():
        seen = []
        await asyncio.gather(task("first-value-1111", seen), task("second-value-2222", seen))
        return sorted(seen)
    assert asyncio.run(both()) == ["first-value-1111", "second-value-2222"] and vault.held() == []


def test_the_environment_is_the_last_source_and_secrets_env_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "from-the-environment-1")
    monkeypatch.setenv("BRAVE_API_KEY", "  ")
    assert vault.from_environment(["demo_token", "brave_api_key", "absent"]) == {"demo_token": "from-the-environment-1"}
    assert vault.sources(["demo_token", "brave_api_key"]) == {"demo_token": {"file": False, "environment": True},
                                                              "brave_api_key": {"file": False, "environment": False}}
    path = tmp_path / "secrets.env"
    path.write_text("DEMO_TOKEN=from-the-file-22222\n", encoding="utf-8")
    monkeypatch.setenv(vault.PATH_VAR, str(path))
    assert {**vault.from_environment(["demo_token"]), **vault.load_file(["demo_token"])} == {"demo_token": "from-the-file-22222"}
    assert vault.sources(["demo_token"])["demo_token"] == {"file": True, "environment": True}


# ---------------------------------------------------------------- the agent takes them at intake

def agent(role="generalist", parent_port=None):
    a = Worker.from_argv([role, "0"])
    a.parent_port = parent_port
    return a


def test_only_a_top_level_agent_takes_them_and_only_what_its_role_declares_and_the_rules_allow(tmp_path, brave_role):
    write(tmp_path, f"---\nname: vaulted\nsecret.demo_token: {CANARY}\nsecret.brave_api_key: brave-value-333333\n---\n")
    named = ss.get("vaulted")
    on_the_wire = skillset_of(with_skillset(new_text_message("x"), named))                  # what the agent actually receives
    assert on_the_wire.secret_names == named.secret_names and on_the_wire.secrets == {} and CANARY not in on_the_wire.to_wire()
    root = agent("generalist")                                                              # the root loop agent holds every role's credentials
    assert root.task_secrets(on_the_wire, on_the_wire) == {"demo_token": CANARY, "brave_api_key": "brave-value-333333"}
    only = ss.Skillset(name="vaulted", credentials=frozenset({"demo_token"}), secret_names=on_the_wire.secret_names)
    assert root.task_secrets(on_the_wire, only) == {"demo_token": CANARY}                     # the rules' credential list narrows it
    assert agent("credential_check").task_secrets(on_the_wire, on_the_wire) == {"demo_token": CANARY}   # a role takes only its own
    assert agent("critic").task_secrets(on_the_wire, on_the_wire) == {}
    assert agent("generalist", parent_port=1234).task_secrets(on_the_wire, on_the_wire) == {}          # a sub-agent is handed its own
    assert root.task_secrets(None, None) == {} and root.task_secrets(ss.Skillset(name="vaulted"), None) == {}   # no names, no read


# ---------------------------------------------------------------- end to end: real agent processes

def one_task(port, text, skillset=None):
    lines = []
    r = asyncio.run(send_task(f"http://127.0.0.1:{port}", text, on_status=lambda s, t: t and lines.append(t), skillset=skillset))
    return r, lines


def start_root(role, monkeypatch, tmp_path):
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    port = free_port()
    proc = Worker.popen(role, port)
    asyncio.run(wait_for_card(port, proc))
    return port, proc


def fingerprint(text, role="credential_check"):
    return json.loads(text.split(f"## {role}\n", 1)[1])


def test_a_secret_of_the_skillset_reaches_the_sub_agent_that_needs_it_and_leaks_nowhere(tmp_path, monkeypatch):
    write(tmp_path)
    port, proc = start_root("generalist", monkeypatch, tmp_path)
    try:
        r, lines = one_task(port, "[delegate: credential_check -> check]", skillset=ss.get("vaulted"))
        registry = (tmp_path / "registry" / f"{port}.json").read_text(encoding="utf-8")
        r2, _ = one_task(port, "[delegate: credential_check -> check]")                       # the next task has no skillset: no value
    finally:
        proc.terminate(); proc.wait(timeout=10)
    text = "\n".join(r["artifacts"])
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    assert fingerprint(text)["available"] is True and fingerprint(text)["fingerprint"] is not None      # the value arrived
    assert "[generalist] passing credentials to credential_check: demo_token" in lines
    assert CANARY not in text and not any(CANARY in line for line in lines) and CANARY not in registry   # and went nowhere else
    assert fingerprint("\n".join(r2["artifacts"]))["available"] is False                                  # per task: gone after it


def test_the_skillset_that_does_not_hand_the_credential_down_gives_the_agent_tree_nothing(tmp_path, monkeypatch):
    write(tmp_path, f"---\nname: vaulted\ncredentials: none\nsecret.demo_token: {CANARY}\n---\n")
    port, proc = start_root("generalist", monkeypatch, tmp_path)
    try:
        r, lines = one_task(port, "[delegate: credential_check -> check]", skillset=ss.get("vaulted"))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    assert fingerprint("\n".join(r["artifacts"]))["available"] is False and CANARY not in "\n".join(lines)


def test_a_standalone_plain_agent_reads_its_credential_from_the_skillset_of_its_task(tmp_path, monkeypatch):
    write(tmp_path)
    port, proc = start_root("credential_check", monkeypatch, tmp_path)
    try:
        r, lines = one_task(port, "anything", skillset=ss.get("vaulted"))
    finally:
        proc.terminate(); proc.wait(timeout=10)
    out = json.loads("\n".join(r["artifacts"]))
    assert out["available"] is True and CANARY not in json.dumps(r) and not any(CANARY in line for line in lines)


# ---------------------------------------------------------------- the session and the monitor never have the value

def test_the_session_keeps_the_names_and_never_the_value(tmp_path):
    write(tmp_path)
    doc = Session(store=tmp_path / "sessions", name="s1")
    doc.set_skillset("vaulted")
    assert doc.settings["skillset"]["policy"]["secret_names"] == ["demo_token"]
    doc.start("t1", "lead", "do it"); doc.finish("t1", "done", ok=True)
    assert CANARY not in doc.markdown() and CANARY not in json.dumps(doc.to_json())
    assert CANARY not in "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "sessions").glob("*.json"))
    assert doc.rules().secret_names == frozenset({"demo_token"}) and doc.rules().secrets == {}      # it can be sent: names only


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(monitor, "RUNS", Runs())
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def test_the_page_saves_secrets_and_never_gets_a_value_back(client, tmp_path):
    body = {"name": "vaulted", "credentials": ["demo_token"], "secrets": {"demo_token": f"  {CANARY}  "}}
    r = client.post("/api/skillsets", json=body)
    answers = [r.text]
    assert r.status_code == 200 and r.json()["secrets"] == {"added": ["demo_token"], "changed": [], "removed": [], "unused": []}
    assert ss.secrets_of("vaulted") == {"demo_token": CANARY}                                  # stored, trimmed
    g = client.get("/api/skillsets/vaulted")
    answers += [g.text, client.get("/api/skillsets").text, client.get("/api/skillset-options").text]
    assert g.json()["secret_names"] == ["demo_token"] and "secret.demo_token: (hidden)" in g.json()["file"]
    row = next(c for c in g.json()["status"] if c["name"] == "demo_token")
    assert (row["source"], row["skillset"], row["roles"]) == ("skillset", True, ["credential_check"])
    assert all(CANARY not in a for a in answers)

    # a save without the field, or with a blank one, keeps the stored value; a new value changes it; null removes it
    assert client.post("/api/skillsets", json={"name": "vaulted", "credentials": ["demo_token"]}).json()["secrets"]["removed"] == []
    assert ss.secrets_of("vaulted") == {"demo_token": CANARY}
    assert client.post("/api/skillsets", json={**body, "secrets": {"demo_token": "   "}}).status_code == 200 and ss.secrets_of("vaulted") == {"demo_token": CANARY}
    r = client.post("/api/skillsets", json={**body, "secrets": {"demo_token": "another-value-444"}})
    assert r.json()["secrets"]["changed"] == ["demo_token"] and "another-value-444" not in r.text and ss.secrets_of("vaulted") == {"demo_token": "another-value-444"}
    r = client.post("/api/skillsets", json={**body, "secrets": {"demo_token": None}})
    assert r.json()["secrets"]["removed"] == ["demo_token"] and ss.secrets_of("vaulted") == {}
    assert client.get("/api/skillsets/vaulted").json()["status"][0]["source"] == "missing"


def test_a_save_says_what_is_stored_unused_and_still_missing(client, brave_role):
    body = {"name": "narrow", "roles": ["critic"], "credentials": None, "secrets": {"demo_token": CANARY}}
    r = client.post("/api/skillsets", json=body)
    assert r.status_code == 200 and r.json()["secrets"]["unused"] == ["demo_token"]            # stored, but credential_check may not run
    assert not any(c["name"] == "demo_token" for c in r.json()["status"])
    r = client.post("/api/skillsets", json={"name": "wide", "credentials": ["demo_token"], "secrets": {"demo_token": CANARY}})
    demo = next(c for c in r.json()["status"] if c["name"] == "demo_token")
    assert (demo["source"], demo["allowed"], demo["effect"]) == ("skillset", True, "")
    brave = next(c for c in r.json()["status"] if c["name"] == "brave_api_key")
    assert brave["source"] == "missing" and brave["allowed"] is False and "does not hand it down" in brave["effect"]
    assert CANARY not in r.text


@pytest.mark.parametrize("secrets, message", [
    ({"nope": "value-1234"}, "no role of the catalog uses a credential called nope"),
    ({"Bad Name": "value-1234"}, "secrets is"),
    ({"demo_token": 5}, "secrets is"),
    ({"demo_token": "a\nb"}, "one line"),
    ("demo_token=x", "secrets is"),
])
def test_a_bad_secret_is_refused_without_echoing_it(client, secrets, message):
    r = client.post("/api/skillsets", json={"name": "bad", "secrets": secrets})
    assert r.status_code == 400 and message in r.json()["error"] and "value-1234" not in r.text
    assert not client.get("/api/skillsets/bad").status_code == 200


def test_a_foreign_page_cannot_save_secrets(client):
    r = client.post("/api/skillsets", json={"name": "x", "secrets": {"demo_token": CANARY}}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and ss.secrets_of("x") == {}


def test_the_skillsets_page_has_the_secret_inputs_and_they_are_masked():
    page = TestClient(monitor.app, base_url=LOCAL)
    js = page.get("/static/skillsets.js").text
    assert "type: 'password'" in js and "autocomplete: 'new-password'" in js and "readSecrets" in js
    assert "<b>secrets</b>" in page.get("/skillsets").text
