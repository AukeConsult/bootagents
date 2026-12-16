"""`.env`: the one file of values, level 0 of every property (functions.properties).

`functions/__init__.py` calls `load()` first of all. Rules:
- the file is looked for in the current directory, then in the project root; `BOOTAGENTS_ENV` names a file to use instead;
- only the program's own settings (`RESERVED`: `BOOTAGENTS_*`, `A2A_*`) go into the process environment, where a variable that
  is already set wins over the file. They can never be referenced by a property;
- every other name is a **value** a property may refer to as `@name` (functions.refs). It is read from the file when it is needed
  (`value`, `values`), never put into the environment, so child processes do not inherit it. A blank value counts as not set;
- `BOOTAGENTS_NO_ENV_FILE=1` turns the search off (the tests set it); a file named by `BOOTAGENTS_ENV` is still used;
- `BOOTAGENTS_MODEL_ENV` names a second file from which only the model settings (`llm_key*`, `llm_model*`) are taken, for a run
  that has its own `.env` (the eval rig);
- values are never printed or logged.
Lines are `NAME=value`, optionally with `export ` in front, quotes around the value and a `# comment` after it."""
import os
import re
import sys
from pathlib import Path

DISABLE = "BOOTAGENTS_NO_ENV_FILE"
HOME_VAR = "BOOTAGENTS_HOME"        # set by an exe that starts another exe (Runnable.popen): the folder with .env and works/
PATH_VAR = "BOOTAGENTS_ENV"
# The project root: src/functions/env.py -> two levels up. In the PyInstaller exe the code is unpacked somewhere else, so
# the root is the folder holding the exe: that is where .env and the works/ folder are looked for. An exe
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


RESERVED = ("BOOTAGENTS_", "A2A_", "LLM_CORE_")     # the program's own settings (LLM_CORE_*: the old names of the model ones)
MODEL_VAR = "BOOTAGENTS_MODEL_ENV"
MAX_VALUE = 4_096                                      # characters of one value written by set_values


def reserved(name: str) -> bool:
    """Whether a name is a setting of the program itself: no property may refer to it."""
    return str(name).upper().startswith(RESERVED)


def find() -> Path | None:
    """The .env file to use, or None."""
    named = os.environ.get(PATH_VAR)
    if not named and os.environ.get(DISABLE):
        return None
    candidates = [Path(named)] if named else [Path.cwd() / ".env", ROOT / ".env"]
    return next((p for p in candidates if p.is_file()), None)


def _read(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    try:
        return parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return {}


def load() -> Path | None:
    """Put the program's own settings from the file into os.environ (without replacing any already set); returns the file."""
    path = find()
    if path is None:
        return None
    try:
        found = parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return None
    for name, value in found.items():
        if value and reserved(name):
            os.environ.setdefault(name, value)
    return path


def values() -> dict[str, str]:
    """Every value a property may refer to, by name in lowercase, read from the file now."""
    out = {}
    model = os.environ.get(MODEL_VAR, "").strip()
    if model:
        out = {k.lower(): v for k, v in _read(Path(model)).items() if v and k.lower().startswith(("llm_key", "llm_model"))}
    out.update({k.lower(): v for k, v in _read(find()).items() if v and not reserved(k)})
    return out


def value(name: str) -> str:
    """The value called `name` ("" when it is not set)."""
    return values().get(name.lower(), "")


def writable() -> Path:
    """The file `set_values` writes: the one in use, the one named, else .env in the project root."""
    path = find()
    if path is not None:
        return path
    named = os.environ.get(PATH_VAR)
    if named:
        return Path(named)
    if os.environ.get(DISABLE):
        raise ValueError("no .env file is in use (BOOTAGENTS_NO_ENV_FILE is set)")
    return ROOT / ".env"


def _line(name: str, value: str) -> str:
    """NAME=value as `parse` reads it back."""
    if value != value.strip() or value[:1] in "\"'" or re.search(r"\s#", value):
        quote = '"' if '"' not in value else "'"
        value = f"{quote}{value}{quote}"
    return f"{name}={value}"


def set_values(changes: dict) -> None:
    """Set (a text) or remove (None) values in .env, keeping every other line. All are checked before anything is written; an
    error never quotes a value."""
    wanted = {}
    for name, value in changes.items():
        if not (isinstance(name, str) and NAME.match(name)) or reserved(name):
            raise ValueError(f"{str(name)[:40]!r} is not a name a value can be given (letters, digits and _; the program's own "
                             "BOOTAGENTS_ and A2A_ settings are set by hand)")
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > MAX_VALUE
                                  or any(ord(c) < 32 for c in value)):
            raise ValueError(f"the value of {name} must be one line of text, at most {MAX_VALUE} characters")
        wanted[name.upper()] = value
    if not wanted:
        return
    path = writable()
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    except (OSError, UnicodeDecodeError):
        raise ValueError(".env cannot be read") from None
    out, done = [], set()
    for line in lines:
        text = line.strip()
        if text.startswith("export "):
            text = text[len("export "):].lstrip()
        name, sep, _ = text.partition("=")
        key = name.strip().upper()
        if sep and not text.startswith("#") and key in wanted:
            if wanted[key] is not None and key not in done:
                out.append(_line(name.strip(), wanted[key]))
                done.add(key)
            continue                                             # removed, or a second line of the same name
        out.append(line)
    out += [_line(k, v) for k, v in wanted.items() if v is not None and k not in done]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")                     # write, then replace: never a half-written file
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    if os.name != "nt":
        tmp.chmod(0o600)                                         # for its owner only (Windows has no such bit)
    os.replace(tmp, path)
