"""Skillsets as JSON files with a Markdown and a JSON view, downloads, an export, a preview and an import (nothing in any of them has a
secret value), and the drafting of a skillset from a description (functions.skillset_draft)."""
import asyncio, json
import pytest
from starlette.testclient import TestClient
import skills
from bootagents import monitor
from functions import llm, skillset as ss, skillset_draft as draft, vault
from functions.runs import Runs

CANARY = "CANARY-77d0c2e1a9"
LOCAL = "http://127.0.0.1:9000"


@pytest.fixture(autouse=True)
def work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    monkeypatch.setenv(vault.PATH_VAR, str(tmp_path / "no-secrets.env"))
    monkeypatch.delenv("BOOTAGENTS_SKILLSET", raising=False)
    skills.refresh()
    vault.clear()
    yield
    vault.clear()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(monitor, "RUNS", Runs())
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def folder(tmp_path):
    d = tmp_path / "works" / "skillsets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def vaulted(**kw):
    return ss.Skillset(name="vaulted", description="d", text="Be careful.", roles=frozenset({"critic", "credential_check"}),
                       secrets={"demo_token": CANARY}, secret_names=frozenset({"demo_token"}), **kw)


# ---------------------------------------------------------------- the JSON document

def test_the_json_document_round_trips_and_a_shown_copy_has_no_value():
    sk = vaulted(max_tokens=5000)
    text = ss.dump_json(sk)
    doc = json.loads(text)
    assert doc["format"] == 1 and doc["secrets"] == {"demo_token": CANARY} and doc["roles"] == ["credential_check", "critic"] and doc["max_tokens"] == 5000
    back = ss.parse_json(text)
    assert back == sk and back.secrets == sk.secrets
    shown = ss.dump_json(sk, mask=True)
    assert CANARY not in shown and json.loads(shown)["secret_names"] == ["demo_token"] and "secrets" not in json.loads(shown)
    assert ss.parse_json(shown).secrets == {} and ss.parse_any(ss.dump(sk, mask=True)).secrets == {}           # a shown copy brings back no value
    assert ss.parse_any(text) == back and ss.parse_any(ss.dump(sk)).secrets == sk.secrets                     # either form, by what it starts with


@pytest.mark.parametrize("text, message", [
    ("{not json", "not valid JSON"),
    ("[1]", "a skillset is a JSON object"),
    ('{"format": 9, "name": "x"}', "unknown skillset format"),
    ('{"name": "x", "colour": 1}', "unknown skillset field 'colour'"),
    ('{"name": "x", "secrets": ["a"]}', "secrets must be"),
    ('{"name": "x", "secrets": {"Bad Name": "v"}}', "is not a credential name"),
    ('{"name": "x", "secrets": {"demo_token": 5}}', "non-empty text"),
    ('{"name": "x", "secrets": {"demo_token": "  "}}', "non-empty text"),
])
def test_a_bad_document_says_what_is_wrong_and_never_quotes_a_value(text, message):
    with pytest.raises(ValueError, match=message) as e:
        ss.parse_json(text.replace("demo_token", "demo_token"))
    assert CANARY not in str(e.value)
    with pytest.raises(ValueError, match="not valid JSON") as e:
        ss.parse_json('{"secrets": {"demo_token": "' + CANARY)
    assert CANARY not in str(e.value)


# ---------------------------------------------------------------- the files

def test_a_skillset_is_saved_as_json_with_its_secrets_in_that_file_only(tmp_path):
    ss.save(vaulted())
    d = tmp_path / "works" / "skillsets"
    assert [p.name for p in d.iterdir()] == ["vaulted.json"] and json.loads((d / "vaulted.json").read_text(encoding="utf-8"))["secrets"] == {"demo_token": CANARY}
    assert ss.get("vaulted") == vaulted() and ss.secrets_of("vaulted") == {"demo_token": CANARY}
    listed = next(s for s in ss.listing() if s["name"] == "vaulted")
    assert listed["stored_as"] == "json" and listed["secret_names"] == ["demo_token"] and CANARY not in json.dumps(ss.listing())


def test_an_older_markdown_file_is_still_read_and_becomes_json_when_saved(tmp_path):
    (folder(tmp_path) / "old.md").write_text(f"---\nname: old\nroles: critic\nsecret.demo_token: {CANARY}\n---\nOld rules.\n", encoding="utf-8")
    assert ss.get("old").text == "Old rules." and ss.secrets_of("old") == {"demo_token": CANARY}
    assert next(s for s in ss.listing() if s["name"] == "old")["stored_as"] == "md"
    ss.save(ss.get("old"))
    names = sorted(p.name for p in folder(tmp_path).iterdir())
    assert names == ["old.json"] and ss.secrets_of("old") == {"demo_token": CANARY}                         # the .md is replaced, the value kept
    assert next(s for s in ss.listing() if s["name"] == "old")["stored_as"] == "json"


def test_json_wins_when_both_files_exist_and_delete_removes_both(tmp_path):
    (folder(tmp_path) / "both.md").write_text("---\nname: both\ndescription: from md\n---\n", encoding="utf-8")
    (folder(tmp_path) / "both.json").write_text(ss.dump_json(ss.Skillset(name="both", description="from json")), encoding="utf-8")
    assert ss.get("both").description == "from json" and [s["name"] for s in ss.listing()].count("both") == 1
    ss.delete("both")
    assert list(folder(tmp_path).iterdir()) == []
    with pytest.raises(LookupError):
        ss.delete("both")


def test_the_name_inside_a_json_file_must_match_its_file_name(tmp_path):
    (folder(tmp_path) / "moved.json").write_text(ss.dump_json(ss.Skillset(name="other")), encoding="utf-8")
    with pytest.raises(ValueError, match="must match the file name"):
        ss.get("moved")
    assert next(s for s in ss.listing() if s["name"] == "moved")["error"]


# ---------------------------------------------------------------- the routes

def test_the_views_and_downloads_have_the_document_and_never_a_value(client):
    assert client.post("/api/skillsets", json={"name": "vaulted", "description": "Möte", "credentials": ["demo_token"], "text": "Rules.",
                                               "secrets": {"demo_token": CANARY}}).status_code == 200
    j, m = client.get("/api/skillsets/vaulted/json"), client.get("/api/skillsets/vaulted/md")
    assert json.loads(j.text)["secret_names"] == ["demo_token"] and "secret.demo_token: (hidden)" in m.text and j.headers["content-type"].startswith("application/json")
    assert "content-disposition" not in j.headers and j.headers["cache-control"] == "no-store"
    dj, dm = client.get("/api/skillsets/vaulted/json?download=1"), client.get("/api/skillsets/vaulted/md?download=1")
    assert "attachment; filename*=UTF-8''vaulted.json" in dj.headers["content-disposition"] and "vaulted.md" in dm.headers["content-disposition"]
    one = client.get("/api/skillsets/vaulted").json()
    assert json.loads(one["json"]) == json.loads(j.text) and one["md"] == m.text and one["file"] == m.text
    everything = client.get("/api/skillset-export?download=1")
    assert "skillsets.json" in everything.headers["content-disposition"] and [d["name"] for d in everything.json()["skillsets"]] == ["vaulted"]
    assert all(CANARY not in r.text for r in (j, m, dj, dm, everything, client.get("/api/skillsets"), client.get("/api/skillsets/vaulted")))
    assert client.get("/api/skillsets/nothing/json").status_code == 404 and client.get("/api/skillsets/default/md").status_code == 200


def test_the_export_lists_a_file_that_cannot_be_read_instead_of_failing(client, tmp_path):
    ss.save(ss.Skillset(name="fine"))
    (folder(tmp_path) / "broken.json").write_text("{nope", encoding="utf-8")
    body = client.get("/api/skillset-export").json()
    assert [d["name"] for d in body["skillsets"]] == ["fine"] and "not valid JSON" in body["errors"]["broken"]


def test_a_preview_shows_what_a_save_would_write_without_writing_it(client, tmp_path):
    r = client.post("/api/skillset-preview", json={"name": "draft one", "roles": ["critic"], "secrets": {"demo_token": CANARY}})
    assert r.status_code == 200 and CANARY not in r.text
    assert json.loads(r.json()["json"])["roles"] == ["critic"] and json.loads(r.json()["json"])["secret_names"] == ["demo_token"] and r.json()["md"].startswith("---\nname: draft one")
    assert r.json()["problems"] == [] and not (tmp_path / "works" / "skillsets").exists()
    bad = client.post("/api/skillset-preview", json={"name": "x", "roles": ["no_such_role"]})
    assert bad.status_code == 200 and "no_such_role" in bad.json()["problems"][0]                          # shown, not an error: the person is still editing
    assert client.post("/api/skillset-preview", json={"name": "x", "colour": 1}).status_code == 400


def test_an_import_reads_either_form_into_the_data_form_and_keeps_no_value(client, tmp_path):
    sk = vaulted()
    for text, kind in ((ss.dump_json(sk), "json"), (ss.dump(sk), "md")):
        r = client.post("/api/skillset-import", json={"text": text})
        assert r.status_code == 200 and r.json()["format"] == kind and CANARY not in r.text
        assert r.json()["skillset"]["roles"] == ["credential_check", "critic"] and r.json()["secret_names_in_document"] == ["demo_token"]
        assert "secret_names" not in r.json()["skillset"] and r.json()["problems"] == []
    assert not (tmp_path / "works" / "skillsets").exists()                                                  # reading saves nothing
    shown = client.post("/api/skillset-import", json={"text": ss.dump_json(sk, mask=True)}).json()
    assert shown["secret_names_in_document"] == []
    assert client.post("/api/skillset-import", json={"text": '{"name": "x", "roles": ["nope"]}'}).json()["problems"]
    for body in ({"text": ""}, {"text": 5}, {}, {"text": "{oops"}, {"text": "x" * 200_001}):
        assert client.post("/api/skillset-import", json=body).status_code == 400


@pytest.mark.parametrize("method, path", [("get", "/api/skillsets/default/json"), ("get", "/api/skillsets/default/md"), ("get", "/api/skillset-export"),
                                          ("post", "/api/skillset-preview"), ("post", "/api/skillset-import"), ("post", "/api/skillset-draft")])
def test_the_new_routes_are_only_for_this_page(client, method, path):
    kw = {"json": {"name": "x", "text": "x", "description": "x"}} if method == "post" else {}
    assert getattr(client, method)(path, headers={"Origin": "http://evil.example"}, **kw).status_code == 403
    assert getattr(client, method)(path, headers={"Host": "evil.example"}, **kw).status_code == 403
    if method == "post":
        assert client.post(path, content="x", headers={"Content-Type": "text/plain"}).status_code == 415


def test_the_skillset_pages_are_split_into_editor_saved_list_and_run():
    page = TestClient(monitor.app, base_url=LOCAL)
    html, js = page.get("/skillsets").text, page.get("/static/skillsets.js").text
    assert 'id="skdraftbody"' in html and 'id="skform"' in html and 'id="skuse"' in html and 'id="sklist"' not in html      # a clean page: suggest, edit, use
    for needle in ("Apply to form", "Import a file", "Suggest a skillset", "'json'", "'md'", "?skillset="):
        assert needle in js
    saved = page.get("/saved-skillsets").text
    assert 'id="sklist"' in saved and 'id="savedskillsets"' in saved and "Download all" in page.get("/static/saved.js").text
    run = page.get("/run").text
    assert 'id="runview"' in run and "refreshRun" in page.get("/static/run.js").text
    menu = page.get("/static/menu.js").text
    assert "'saved-skillsets'" in menu and "'run'" in menu


# ---------------------------------------------------------------- the draft

def ask_model(monkeypatch, args=None, live=True):
    """Replace the model: it answers a draft request with a call of propose_skillset (or, with args None, with plain text)."""
    seen = []

    async def chat(role, messages, tools, brief="", skillset=None, max_tokens=1024):
        seen.append({"role": role, "prompt": messages[0]["content"], "tools": tools, "max_tokens": max_tokens})
        return llm._call_turn(draft.TOOL, args) if args is not None else llm._text_turn("no")
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(llm, "LIVE", live)
    return seen


def drafted(description="Look things up and report"):
    return asyncio.run(draft.draft(description))


def test_the_model_is_given_every_role_and_what_it_can_change_and_picks_from_names_that_exist(monkeypatch, brave_role):
    vault.hold({"demo_token": CANARY})
    seen = ask_model(monkeypatch, {"name": "n", "description": "d", "roles": ["critic"], "text": "t", "explanation": "e"})
    drafted("Keep a contact list")
    call = seen[0]
    assert call["role"] == "skillset_designer" and call["max_tokens"] >= 2000
    spawnable = [s.name for s in skills.load().values() if s.spawnable]
    assert all(f"- {n} (" in call["prompt"] for n in spawnable) and "- lead (" not in call["prompt"]            # the roles a sub-agent may be
    assert "- sql (" in call["prompt"] and "can change data: database (sql_ensure_table, sql_insert, sql_update)" in call["prompt"] and "read only" in call["prompt"]
    assert "reads the web" in call["prompt"] and "credentials: brave_api_key" in call["prompt"] and "Keep a contact list" in call["prompt"]
    props = call["tools"][0]["input_schema"]["properties"]
    assert call["tools"][0]["name"] == "propose_skillset" and sorted(props["roles"]["items"]["enum"]) == sorted(spawnable)
    assert set(props["tools"]["items"]["enum"]) == set(ss.known_tools()) and CANARY not in json.dumps(call, default=str)


def test_what_the_model_proposes_is_cleaned_before_the_person_sees_it(monkeypatch, brave_role):
    ss.save(ss.Skillset(name="research"))
    ask_model(monkeypatch, {"name": "research", "description": "Looks things up", "text": "Cite sources.", "explanation": "because",
                            "roles": ["web_reader", "web_researcher", "made_up_role", "critic"], "deny_roles": ["sql", "ghost"],
                            "tools": ["web_fetch", "invented_tool"], "credentials": ["brave_api_key", "root_password"],
                            "max_depth": 99, "max_agents": 0, "max_tokens": 5, "max_children": True})
    r = drafted()
    sk = r["skillset"]
    assert sk["name"] == "research-2"                                                                         # a name nobody has
    assert sk["roles"] == ["critic", "web_reader", "web_researcher"] and sk["deny_roles"] == ["sql"]
    assert sk["tools"] == ["web_fetch"] and sk["credentials"] == ["brave_api_key"]
    from functions import task as contract
    assert (sk["max_depth"], sk["max_agents"], sk["max_tokens"], sk["max_children"]) == (contract.MAX_DEPTH, 1, 1000, None)
    assert r["source"] == "model" and r["explanation"] == "because" and r["problems"] == []
    assert any("made_up_role" in n for n in r["notes"]) and any("invented_tool" in n for n in r["notes"]) and any("root_password" in n for n in r["notes"])
    assert any(n.startswith("max_agents: 0 is outside") for n in r["notes"])
    ss.save(ss.from_dict(sk))                                                                                 # the cleaned draft is saveable as it is
    assert "secret_names" not in sk and "secrets" not in sk


def test_the_draft_says_what_the_allowed_roles_can_change(monkeypatch):
    ask_model(monkeypatch, {"name": "n", "description": "d", "roles": ["sql", "critic"], "text": "t", "explanation": "e"})
    r = drafted()
    assert any(w.startswith("sql can change data: database (sql_ensure_table, sql_insert, sql_update)") for w in r["warnings"]) and not any(w.startswith("critic") for w in r["warnings"])


def test_without_a_model_a_stand_in_drafts_from_the_words_and_honours_read_only(monkeypatch):
    ask_model(monkeypatch, None, live=False)
    r = drafted("A read only assistant that looks up contacts and never changes anything")
    sk = r["skillset"]
    assert r["source"] == "offline" and "generalist" in sk["roles"] and "sql" not in sk["roles"]
    assert sk["deny_tools"] and all(draft.WRITES.search(t) for t in sk["deny_tools"]) and r["problems"] == []
    assert "read only" in sk["text"].lower() and "offline stand-in" in r["explanation"]
    editing = drafted("Insert and update rows in the database")["skillset"]
    assert "sql" in editing["roles"] and editing["deny_tools"] == []


def test_a_live_model_that_does_not_propose_anything_is_an_error_not_a_guess(monkeypatch):
    ask_model(monkeypatch, None, live=True)
    with pytest.raises(RuntimeError, match="did not propose a skillset"):
        drafted()


def test_a_description_that_is_empty_or_too_long_is_refused(monkeypatch):
    ask_model(monkeypatch, {"name": "n", "roles": ["critic"], "text": "t", "description": "d", "explanation": "e"})
    for bad in ("", "   ", None, 5, "x" * (draft.MAX_DESCRIPTION + 1)):
        with pytest.raises(ValueError):
            asyncio.run(draft.draft(bad))


def test_the_draft_route_gives_a_proposal_and_saves_nothing(client, monkeypatch, tmp_path):
    ask_model(monkeypatch, {"name": "lookup", "description": "d", "roles": ["critic"], "text": "Read only.", "explanation": "because"})
    r = client.post("/api/skillset-draft", json={"description": "look up contacts"})
    assert r.status_code == 200 and r.json()["skillset"]["roles"] == ["critic"] and r.json()["explanation"] == "because"
    assert not (tmp_path / "works" / "skillsets").exists() and r.headers["cache-control"] == "no-store"
    assert client.post("/api/skillset-draft", json={"description": ""}).status_code == 400
    assert client.post("/api/skillset-draft", json={}).status_code == 400
    ask_model(monkeypatch, None, live=True)
    assert client.post("/api/skillset-draft", json={"description": "x"}).status_code == 502

    async def failing(*a, **k):
        raise RuntimeError(f"upstream said {CANARY}")
    vault.hold({"demo_token": CANARY})
    monkeypatch.setattr(llm, "chat", failing)
    e = client.post("/api/skillset-draft", json={"description": "x"})
    assert e.status_code == 502 and CANARY not in e.text and "the draft failed" in e.json()["error"]


def test_the_designer_role_is_in_the_catalog_but_is_never_a_sub_agent():
    s = skills.get("skillset_designer")
    assert (s.kind, s.spawnable) == ("llm", False) and "skillset_designer" not in skills.spawnable_names()
    assert "least privilege" in s.instructions.lower()


def test_a_file_saved_with_a_byte_order_mark_is_read(tmp_path):
    """Windows PowerShell's Set-Content -Encoding utf8 and some editors start a file with a BOM."""
    (folder(tmp_path) / "bom.json").write_bytes(b"\xef\xbb\xbf" + ss.dump_json(ss.Skillset(name="bom", description="d")).encode("utf-8"))
    assert ss.get("bom").description == "d"
