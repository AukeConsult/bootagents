"""The suite is offline: stop `functions.env` from reading a developer's .env (and its real API key) into this process or
into the agent processes the tests start, which inherit this environment. Set before any test module imports `functions`."""
import os

os.environ["BOOTAGENTS_NO_ENV_FILE"] = "1"
