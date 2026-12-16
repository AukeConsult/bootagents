"""Settings from a `.env` file, so the API key and other basics do not have to be set in every terminal.

`functions/__init__.py` calls `load()` first of all, so every runnable and every module that reads the environment at
import time (`llm`, `registry`, `handlers.notes`) sees the values. Rules:
- the file is looked for in the current directory, then in the project root; `BOOTAGENTS_ENV` names a file to use instead;
- a variable that is already set in the environment wins over the file, and a blank value in the file is skipped;
- `BOOTAGENTS_NO_ENV_FILE=1` turns the loading off (the tests set it, so a real key never makes them go live);
- values are never printed or logged.
Lines are `NAME=value`, optionally with `export ` in front, quotes around the value and a `# comment` after it."""
import os
import re
import sys
from pathlib import Path

DISABLE = "BOOTAGENTS_NO_ENV_FILE"
HOME_VAR = "BOOTAGENTS_HOME"        # set by an exe that starts another exe (Runnable.popen): the folder with .env, secrets.env, works/
PATH_VAR = "BOOTAGENTS_ENV"
# The project root: src/functions/env.py -> two levels up. In the PyInstaller exe the code is unpacked somewhere else, so
# the root is the folder holding the exe: that is where .env, secrets.env and the works/ folder are looked for. An exe
# that the main exe started (the web and sql builds) takes the main exe's folder from BOOTAGENTS_HOME instead of its own.
def _root() -> Path:
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[2]
    home = os.environ.get(HOME_VAR, "").strip()
    return Path(home) if home else Path(sys.executable).resolve().parent


ROOT = _root()
WORKS_VAR = "BOOTAGENTS_WORKS"


def works_dir() -> Path:
    """The work area: BOOTAGENTS_WORKS (a relative path is from the project root), else `works`. It holds the sessions
    (`sessions/`), the skillsets (`skillsets/`), the skills added by the user (`skills/`) and the databases of the sql roles."""
    return ROOT / (os.environ.get(WORKS_VAR, "").strip() or "works")


NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse(text: str) -> dict[str, str]:
    """The NAME=value pairs in the text of a .env file. Lines that are not of that form are ignored."""
    found = {}
    for line in text.lstrip("﻿").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not NAME.match(name):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"\s#", value, maxsplit=1)[0].rstrip()
        found[name] = value
    return found


def find() -> Path | None:
    """The .env file to use, or None."""
    named = os.environ.get(PATH_VAR)
    candidates = [Path(named)] if named else [Path.cwd() / ".env", ROOT / ".env"]
    return next((p for p in candidates if p.is_file()), None)


def load() -> Path | None:
    """Put the file's values into os.environ (without replacing any already set) and return the file used."""
    if os.environ.get(DISABLE):
        return None
    path = find()
    if path is None:
        return None
    try:
        values = parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    for name, value in values.items():
        if value:
            os.environ.setdefault(name, value)
    return path
