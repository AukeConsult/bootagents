"""The suite is offline and leaves the project alone. Set before any test module imports `functions`:
- stop `functions.env` from reading a developer's .env (and its real API key) into this process or into the agent processes
  the tests start, which inherit this environment;
- point the work area at a temporary folder, so nothing a test does is saved into the project's real `works` folder;
- point the credentials file at one that does not exist, so a developer's real secrets.env is never read by the tests or
  the agent processes they start (a test that needs credentials sets BOOTAGENTS_SECRETS itself)."""
import os
import tempfile

os.environ["BOOTAGENTS_NO_ENV_FILE"] = "1"
for _name in ("MONITOR", "LEAD", "DUMMY", "CONTEXT", "WEB", "SQL"):
    os.environ.pop(f"BOOTAGENTS_{_name}_PORT", None)        # the standard ports are what the tests expect
os.environ.pop("BOOTAGENTS_SERVICE_ID", None)          # a developer's service id must not leak into what the tests compare
os.environ.pop("BOOTAGENTS_SKILLSET", None)            # the stack-wide skillset (the floor) must not leak in either
os.environ["BOOTAGENTS_WORKS"] = tempfile.mkdtemp(prefix="bootagents-test-works-")
os.environ["BOOTAGENTS_SECRETS"] = os.path.join(tempfile.gettempdir(), "bootagents-test-no-such-secrets.env")
