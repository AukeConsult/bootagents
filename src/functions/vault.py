"""Credentials for the agents that need them, kept out of every model query.

A credential has a name (`github_token`) and a value. Only code ever sees the value; an LLM, a task, a log line, the
session and the registry only ever carry the name. How a value travels:

  secrets.env            the human's git-ignored file, one NAME=value per line (BOOTAGENTS_SECRETS names another file)
      |  a top-level agent reads it at startup, and only the names its skill declares (load_file); it is never put into
      |  os.environ, because child processes inherit that
      v
  this process's vault   the dict held here
      |  a loop agent starting a sub-agent hands it only what the sub-agent's skill declares, and only what the parent
      |  itself holds (grant): a child can never get more than its parent. The values go through the child's stdin, once
      |  (hand_over / read_handoff): not the command line, not the environment, not an A2A message
      v
  a tool's code          `get(name)`, allowed only inside a call to a tool that declared the name (scope)

Besides secrets.env a top-level agent also takes, for one task, the secrets stored in the skillset that task runs under
(`skillset.secrets_of`; the skillset file is the only place such a value is kept, and it never travels: the message carries the
skillset's name and its credential names only). They are held in a per-task view (use_task_secrets), not in the process-wide
dict, so two tasks never see each other's values and a value is gone when its task ends; get/grant/scrub/held read the view
first. A value can also come from the environment (.env) as the last fallback: from_environment. Every value that is held, from
whichever source, is scrubbed and is handed to sub-agents only through grant and their stdin.

Defence in depth: scrub() replaces any held value in text with `[secret:name]`, and runs on tool results, errors, log
lines, answers and failure messages, so a value a tool returned by mistake still never reaches the model, the caller or the
session. It catches the value as is (and JSON-escaped), not a transformed copy, so a tool must not return a secret at all.
A missing credential is an error that names it (never asked of the human through the model: an answer goes into the
conversation). Values shorter than MIN_SCRUB characters are not scrubbed, as they would mangle ordinary text."""
import contextlib
import contextvars
import json
import os
import re
import threading
from pathlib import Path

from functions import env

PATH_VAR = "BOOTAGENTS_SECRETS"
FILE = "secrets.env"
FLAG = "--secrets-stdin"                       # on the command line of a child that is handed credentials on its stdin
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")   # credential names; in secrets.env they are written in any case: GITHUB_TOKEN
MIN_SCRUB = 4
MAX_HANDOFF = 1 << 20                          # bytes of credentials handed to one child

_held: dict[str, str] = {}
_task: contextvars.ContextVar[dict] = contextvars.ContextVar("vault_task", default={})   # the values of the task this context runs (never mutated)
_allowed: contextvars.ContextVar[frozenset] = contextvars.ContextVar("vault_allowed", default=frozenset())


class VaultError(Exception):
    """A credential is not available. The message names it and never contains a value."""


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(NAME.match(name))


def check_names(names) -> tuple[str, ...]:
    bad = [n for n in names if not valid_name(n)]
    if bad:
        raise ValueError(f"credential names are lowercase letters, digits and _, starting with a letter: {', '.join(map(repr, bad))}")
    return tuple(names)


# ---- where values come from
def find() -> Path | None:
    """The secrets file to use: BOOTAGENTS_SECRETS, else secrets.env in the project root; None when there is none."""
    path = Path(os.environ.get(PATH_VAR) or env.ROOT / FILE)
    return path if path.is_file() else None


def load_file(names) -> dict[str, str]:
    """The values of the wanted credentials found in the secrets file (blank values skipped). Nothing is put into the
    environment. Keys match the names in any case."""
    wanted, path = set(names), find()
    if not wanted or path is None:
        return {}
    try:
        pairs = env.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}
    return {k.lower(): v for k, v in pairs.items() if k.lower() in wanted and v}


def from_environment(names) -> dict[str, str]:
    """The wanted credentials that the environment has under the name in capitals (BRAVE_API_KEY): where .env puts them. The lowest
    priority of the sources, and the weakest: every child process inherits the environment, so secrets.env is better."""
    return {n: os.environ[n.upper()] for n in names if valid_name(n) and os.environ.get(n.upper(), "").strip()}


def sources(names) -> dict[str, dict[str, bool]]:
    """Where each credential could come from, as yes/no only (never a value): the secrets file, the environment."""
    in_file = load_file(names)
    return {n: {"file": n in in_file, "environment": bool(from_environment([n]))} for n in names}


def use_task_secrets(values: dict) -> contextvars.Token:
    """From here on, in this context, `values` are held for the task (valid names, non-empty strings only). They shadow the
    process-wide ones of the same name. Undo with reset_task_secrets(token), in the same context."""
    return _task.set({n: v for n, v in values.items() if valid_name(n) and isinstance(v, str) and v})


def reset_task_secrets(token: contextvars.Token) -> None:
    _task.reset(token)


def _view() -> dict[str, str]:
    """What this context holds: the process-wide credentials, with the task's own on top."""
    return {**_held, **_task.get()} if _task.get() else _held


# ---- what this process holds
def hold(values: dict, only=None) -> None:
    """Keep the credentials (only the names in `only`, when given) in this process."""
    for name, value in values.items():
        if valid_name(name) and isinstance(value, str) and value and (only is None or name in only):
            _held[name] = value


def clear() -> None:
    _held.clear()


def held() -> list[str]:
    """The names (never the values) of the credentials this process holds."""
    return sorted(_view())


def available(name: str) -> bool:
    return name in _view()


def grant(names) -> dict[str, str]:
    """The part of what this process holds that a child declared it needs: never more than the parent has."""
    view = _view()
    return {n: view[n] for n in names if n in view}


# ---- use
@contextlib.contextmanager
def scope(names):
    """Inside the block, `get` may read these names (set around a call to a tool that declared them)."""
    token = _allowed.set(frozenset(names))
    try:
        yield
    finally:
        _allowed.reset(token)


def get(name: str) -> str:
    """The value of a credential. Only a tool that declared the name (`@tool(..., credentials=[...])`) may call this, and
    only while it runs."""
    if name not in _allowed.get():
        raise VaultError(f"credential {name!r} may not be read here: declare it with @tool(..., credentials=[{name!r}])")
    view = _view()
    if name not in view:
        raise VaultError(f"credential {name!r} is not available to this agent: put it in secrets.env or in the skillset, or the "
                         "agent that starts this one must hold it and this role must declare it")
    return view[name]


def scrub(text: str) -> str:
    """The text with every held value replaced by [secret:name]."""
    view = _view()
    if not view or not text:
        return text
    for name, value in sorted(view.items(), key=lambda item: -len(item[1])):
        if len(value) >= MIN_SCRUB:
            for form in {value, json.dumps(value)[1:-1]}:
                text = text.replace(form, f"[secret:{name}]")
    return text


# ---- from a parent to a child: one JSON line on the child's stdin, then it is closed
def hand_over(proc, values: dict[str, str], extra: str | None = None) -> None:
    """Write the credentials to the child's stdin pipe, then (if given) one more line of text for it, and close the pipe. Done in a
    thread, so a child that is slow to start (and so slow to read) cannot hold the parent's event loop up."""
    data = (json.dumps(values) + "\n").encode("utf-8")
    if len(data) > MAX_HANDOFF:
        raise ValueError("too many credentials to hand to a child process")
    if extra is not None:
        data += extra.replace("\n", " ").encode("utf-8") + b"\n"

    def write():
        try:
            proc.stdin.write(data)
            proc.stdin.flush()
        except OSError:                                   # the child is already gone
            pass
        finally:
            with contextlib.suppress(OSError):
                proc.stdin.close()
    threading.Thread(target=write, daemon=True).start()


def read_handoff(stream) -> dict[str, str]:
    """The credentials a parent handed over (stream is a binary stdin). Anything malformed is ignored."""
    try:
        data = json.loads(stream.readline(MAX_HANDOFF + 1).decode("utf-8"))
    except (ValueError, OSError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}
