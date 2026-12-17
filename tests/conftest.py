"""The suite is offline and leaves the project alone. Set before any test module imports `functions`:
- stop `functions.env` from reading a developer's .env (and its real API key) into this process or into the agent processes
  the tests start, which inherit this environment;
- point the work area at a temporary folder, so nothing a test does is saved into the project's real `works` folder;
- name a .env that does not exist, so a developer's values (their keys) are never read by the tests or the agent processes
  they start (a test that needs values writes its own with the `dotenv` fixture)."""
import os
import tempfile

import pytest

os.environ["BOOTAGENTS_NO_ENV_FILE"] = "1"
for _name in ("MONITOR", "LEAD", "DUMMY", "CONTEXT", "WEB", "SQL"):
    os.environ.pop(f"BOOTAGENTS_{_name}_PORT", None)        # the standard ports are what the tests expect
os.environ.pop("BOOTAGENTS_SERVICE_ID", None)          # a developer's service id must not leak into what the tests compare
os.environ.pop("BOOTAGENTS_SKILLSET", None)            # the stack-wide skillset (the floor) must not leak in either
os.environ.pop("BOOTAGENTS_TRACE", None)               # nor a developer's trace folder
os.environ["BOOTAGENTS_WORKS"] = tempfile.mkdtemp(prefix="bootagents-test-works-")
os.environ["BOOTAGENTS_ENV"] = os.path.join(tempfile.gettempdir(), "bootagents-test-no-such-values.env")
os.environ.pop("BOOTAGENTS_MODEL_ENV", None)
os.environ["BOOTAGENTS_IDLE_SECONDS"] = "0"            # sub-agents are not kept between tests (test_agent_pool sets its own)
os.environ.pop("BOOTAGENTS_QUEUE_SECONDS", None)


@pytest.fixture
def dotenv(monkeypatch, tmp_path):
    """A .env of the test's own: `dotenv(crm_key="...")` writes (replaces) it and returns its path. Processes the test starts
    read the same file."""
    path = tmp_path / "test.env"
    monkeypatch.setenv("BOOTAGENTS_ENV", str(path))

    def write(**values):
        path.write_text("".join(f"{name.upper()}={value}\n" for name, value in values.items()), encoding="utf-8")
        return path
    write()
    return write


@pytest.fixture
def brave_role():
    """A role that searches the web with Brave (`search: brave`, the credential brave_api_key), as a user skill of the test's work area.
    No built-in role does since web_researcher stopped searching, but the code for it is still there and still tested."""
    import skills
    skills.save_user(dict(name="brave_searcher", runnable="bootagents.web_worker:WebWorker", kind="web", sites="*", search="brave",
                          max_requests=12, description="Searches the web with Brave and reads the best pages.", use_when="the answer is on the internet.",
                          avoid_when="the address is known.", asks_user="only if essential information is missing",
                          input="the question", output="the answer with sources"),
                     "Search with web_search, read the best pages with web_fetch and answer with the sources.")
    yield "brave_searcher"
    try: skills.delete_user("brave_searcher")                  # (the work area of a test may outlive it: load() must be the built-in dict again)
    except LookupError: pass
    skills.refresh()
