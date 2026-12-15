"""The suite is offline and leaves the project alone. Set before any test module imports `functions`:
- stop `functions.env` from reading a developer's .env (and its real API key) into this process or into the agent processes
  the tests start, which inherit this environment;
- point the work area at a temporary folder, so nothing a test does is saved into the project's real `works` folder."""
import os
import tempfile

os.environ["BOOTAGENTS_NO_ENV_FILE"] = "1"
os.environ["BOOTAGENTS_WORKS"] = tempfile.mkdtemp(prefix="bootagents-test-works-")
