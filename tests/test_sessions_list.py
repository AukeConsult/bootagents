"""The Sessions page: the saved sessions listed, and one opened to go on in it (functions.session.Session.listing/open, /api/sessions,
/api/session/open), and the menu that groups the pages."""
import json
import pytest
from starlette.testclient import TestClient
from bootagents import monitor
from functions.runs import Runs
from functions.session import Session

LOCAL = "http://127.0.0.1:9000"


def made(store, name, tasks=1, finished=True):
    s = Session(store, name)
    for i in range(tasks):
        tid = f"{name}-t{i}"
        s.start(tid, "lead", f"task {i} of {name}")
        if finished or i < tasks - 1:
            s.finish(tid, "done", ok=True, secs=1.0)
    return s


@pytest.fixture
def client(tmp_path, monkeypatch):
    runs = Runs()
    runs.session.store = tmp_path / "sessions"
    monkeypatch.setattr(monitor, "RUNS", runs)
    with TestClient(monitor.app, base_url=LOCAL) as c:
        yield c


def test_the_list_has_each_saved_session_the_current_one_first_and_a_broken_file_with_its_error(tmp_path):
    store = tmp_path / "sessions"
    made(store, "old", tasks=2)
    made(store, "unfinished", tasks=2, finished=False)
    (store / "broken.json").write_text("{nope", encoding="utf-8")
    (store / "other.json").write_text('{"steps": 5}', encoding="utf-8")
    current = Session(store, "now")
    rows = {r["name"]: r for r in current.listing()}
    assert current.listing()[0]["name"] == "now" and rows["now"]["current"] and rows["now"]["tasks"] == 0           # not saved yet, still listed
    assert rows["old"]["tasks"] == 2 and rows["old"]["unfinished"] == 0 and rows["old"]["first"] == "task 0 of old" and rows["old"]["last"] == "task 1 of old"
    assert rows["unfinished"]["unfinished"] == 1 and rows["old"]["skillset"] == "default"
    assert "cannot be read" in rows["broken"]["error"] and "not a session" in rows["other"]["error"]


def test_opening_a_session_makes_it_current_and_marks_runs_nobody_is_running_as_failed(tmp_path):
    store = tmp_path / "sessions"
    made(store, "left", tasks=2, finished=False)
    s = Session(store, "now")
    s.open("left")
    assert s.name == "left" and len(s.steps) > 0
    last = s.find("left-t1", "result")
    assert last["ok"] is False and "interrupted" in last["text"] and s.find("left-t0", "result")["ok"] is True
    s.start("left-t2", "lead", "one more")                                                                    # it goes on in the same file
    assert len(json.loads((store / "left.json").read_text(encoding="utf-8"))["steps"]) == len(s.steps)


def test_a_session_keeps_its_own_service_id_and_skillset_when_opened(tmp_path):
    store = tmp_path / "sessions"
    s = made(store, "ruled")
    s.settings["service_id"] = "svc-1"
    s.save()
    other = Session(store, "other")
    other.open("ruled")
    assert other.settings["service_id"] == "svc-1" and other.rules().name == "default"


def test_an_older_session_without_a_skillset_opens_under_the_default(tmp_path):
    store = tmp_path / "sessions"
    store.mkdir(parents=True)
    (store / "ancient.json").write_text(json.dumps({"name": "ancient", "steps": []}), encoding="utf-8")
    s = Session(store, "now")
    s.open("ancient")
    assert s.rules().name == "default" and s.name == "ancient"


@pytest.mark.parametrize("text, message", [("{nope", "cannot be read"), ('{"steps": [{"type": "x", "task_id": "a"}]}', "not a session"),
                                            ('{"steps": [], "settings": {"skillset": {"policy": {"colour": 1}}}}', "skillset is not usable")])
def test_a_file_that_is_not_a_usable_session_is_refused_and_the_current_session_stays(tmp_path, text, message):
    store = tmp_path / "sessions"
    store.mkdir(parents=True)
    (store / "bad.json").write_text(text, encoding="utf-8")
    s = made(store, "mine")
    with pytest.raises(ValueError, match=message):
        s.open("bad")
    assert s.name == "mine" and len(s.steps) == 3


def test_a_missing_session_and_a_name_that_reaches_outside_the_folder_are_refused(tmp_path):
    s = Session(tmp_path / "sessions", "now")
    with pytest.raises(LookupError):
        s.open("nothing")
    for bad in ("../x", "a/b", "..", ""):
        with pytest.raises(ValueError):
            s.open(bad)


def test_the_routes_list_and_open(client, tmp_path):
    made(tmp_path / "sessions", "saved", tasks=1)
    listed = client.get("/api/sessions")
    rows = listed.json()
    assert "saved" in {r["name"] for r in rows} and rows[0]["current"] and listed.headers["cache-control"] == "no-store"
    assert client.post("/api/session/open", json={"name": "saved"}).status_code == 200
    assert client.get("/api/session").json()["name"] == "saved"
    assert client.post("/api/session/open", json={"name": "nothing"}).status_code == 404
    assert client.post("/api/session/open", json={"name": "../x"}).status_code == 400
    assert client.post("/api/session/open", json={}).status_code == 400


def test_a_session_with_a_running_task_cannot_be_left(client, tmp_path, monkeypatch):
    made(tmp_path / "sessions", "saved")
    monitor.RUNS.session.start("live-1", "lead", "still going")
    monkeypatch.setattr(monitor.RUNS, "list", lambda: [{"id": "live-1", "state": "running"}])
    r = client.post("/api/session/open", json={"name": "saved"})
    assert r.status_code == 409 and "still running" in r.json()["error"]
    assert client.get("/api/session").json()["name"] != "saved"


@pytest.mark.parametrize("method, path", [("get", "/api/sessions"), ("post", "/api/session/open")])
def test_the_session_routes_are_only_for_this_page(client, method, path):
    kw = {"json": {"name": "x"}} if method == "post" else {}
    assert getattr(client, method)(path, headers={"Origin": "http://evil.example"}, **kw).status_code == 403
    assert getattr(client, method)(path, headers={"Host": "evil.example"}, **kw).status_code == 403


def test_the_menu_groups_the_pages_in_sections():
    page = TestClient(monitor.app, base_url=LOCAL)
    menu = page.get("/static/menu.js").text
    for needle in ("SECTIONS", "'Work'", "'Skillsets'", "'Roles'", "'System'", "'sessions'", "'saved-skillsets'", "submenu"):
        assert needle in menu
    html, js = page.get("/sessions").text, page.get("/static/sessions.js").text
    assert 'id="sessionlist"' in html and 'id="newsession"' in html and "openSession" in js and "skillset" in js
