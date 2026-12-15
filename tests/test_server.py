"""Test of bootagents-server: one command starts the page and the lead, and a task sent through the page's API runs."""
import os, socket, subprocess, sys, time
import httpx
import pytest

PAGE = "http://127.0.0.1:9000"


def port_in_use(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def kill_tree(proc):
    """The server starts the monitor, the lead and the context agent; terminate() would leave them running on Windows."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()
    proc.wait(timeout=10)


@pytest.mark.skipif(port_in_use(9000) or port_in_use(9300) or port_in_use(9500), reason="the server needs ports 9000, 9300 and 9500 free")
def test_the_server_starts_the_page_the_lead_and_the_context_agent_and_runs_a_task(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    proc = subprocess.Popen([sys.executable, "-m", "bootagents.server"], stdout=subprocess.PIPE, text=True)
    try:
        line = ""
        deadline = time.time() + 60
        while "page:" not in line and time.time() < deadline:      # the server prints this once both are up
            line = proc.stdout.readline()
            if not line and proc.poll() is not None: pytest.fail("the server exited before it was up")
        assert "page: http://127.0.0.1:9000" in line

        assert "Send a task" in httpx.get(PAGE).text
        agents = httpx.get(f"{PAGE}/api").json()
        assert sorted(a["name"] for a in agents if not a.get("parent_port")) == ["context", "lead"]

        r = httpx.post(f"{PAGE}/api/tasks", json={"port": 9300, "text": "Write a haiku and check its tone"})
        assert r.status_code == 201
        run_id = r.json()["id"]
        run = {}
        while run.get("state") != "completed" and time.time() < deadline + 60:
            run = next(x for x in httpx.get(f"{PAGE}/api/tasks").json() if x["id"] == run_id)
            assert run["state"] != "failed", run
            time.sleep(0.3)
        assert run["state"] == "completed" and "Combined" in run["result"]
        assert any("[lead] spawning" in l for l in run["logs"])
        contexts = []                                                 # the context agent summarizes after the task was sent
        while not contexts and time.time() < deadline + 120:
            contexts = [s for s in httpx.get(f"{PAGE}/api/document").json()["steps"] if s["type"] == "context"]
            time.sleep(0.3)
        assert contexts and contexts[0]["after"] == "input" and contexts[0]["text"].startswith("Goal: Write a haiku")
    finally:
        kill_tree(proc)
    assert not port_in_use(9000) and not port_in_use(9300) and not port_in_use(9500)


def test_the_server_refuses_to_start_when_a_port_is_taken(tmp_path, monkeypatch):
    """A second server (or any listener on 9000) must give a clear error instead of a half-working page."""
    if port_in_use(9000): pytest.skip("port 9000 is already in use")
    monkeypatch.setenv("A2A_REGISTRY", str(tmp_path / "registry"))
    squatter = socket.socket(); squatter.bind(("127.0.0.1", 9000)); squatter.listen()
    try:
        r = subprocess.run([sys.executable, "-m", "bootagents.server"], capture_output=True, text=True, timeout=90)
    finally:
        squatter.close()
    assert r.returncode != 0 or "stopped unexpectedly" in r.stderr
    assert not port_in_use(9300) and not port_in_use(9500)        # the lead and the context agent it started were stopped again
