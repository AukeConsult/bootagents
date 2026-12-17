"""Credentials for the agents that need them, kept out of every model query.

A credential has a name (`github_token`) and a value. Only code ever sees the value; an LLM, a task, a log line, the
session and the registry only ever carry the name. How a value travels:

  .env                   the human's git-ignored file, one NAME=value per line (functions.env); a property refers to it as @name
      |  a top-level agent reads the names its skill declares, for each task (gather); they are never put into os.environ,
      |  because child processes inherit that
      v
  this process's vault   the dict held here
      |  a loop agent starting a sub-agent hands it only what the sub-agent's skill declares, and only what the parent
      |  itself holds (grant): a child can never get more than its parent. The values go through the child's stdin, once
      |  (hand_over / read_handoff): not the command line, not the environment, not an A2A message
      v
  a tool's code          `get(name)`, allowed only inside a call to a tool that declared the name (scope); the model client
                         reads the model key with `model_key`

What a task reads is held in a per-task view (use_task_secrets), so two tasks never see each other's values and a value is
gone when its task ends; get/grant/scrub/held read the view first. Every value that is held is scrubbed and is handed to
sub-agents only through grant and their stdin.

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

from functions import env

FLAG = "--secrets-stdin"                       # on the command line of a child that is handed credentials on its stdin
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")   # credential names; in .env they are written in any case: GITHUB_TOKEN
MIN_SCRUB = 4
MAX_HANDOFF = 1 << 20                          # bytes of credentials handed to one child

_held: dict[str, str] = {}
_from_file: set[str] = set()                   # the held names this process read from .env itself (hold_from_file)
_task: contextvars.ContextVar[dict] = contextvars.ContextVar("vault_task", default={})   # the values of the task this context runs (never mutated)
_allowed: contextvars.ContextVar[frozenset] = contextvars.ContextVar("vault_allowed", default=frozenset())
_alias: contextvars.ContextVar[dict] = contextvars.ContextVar("vault_alias", default={})   # slot -> stored name, for the running task


class VaultError(Exception):
    """A credential is not available. The message names it and never contains a value."""


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(NAME.match(name))


def check_names(names) -> tuple[str, ...]:
    bad = [n for n in names if not valid_name(n)]
    if bad:
        raise ValueError(f"credential names are lowercase letters, digits and _, starting with a letter: {', '.join(map(repr, bad))}")
    return tuple(names)


# ---- where values come from: .env, and nothing else
def gather(names) -> dict[str, str]:
    """The values of these credentials in .env, as they are now. The program's own settings (env.RESERVED) are never one."""
    found = env.values()
    return {n: found[n] for n in names if valid_name(n) and n in found}


def sources(names) -> dict[str, bool]:
    """Whether .env has each of these names: yes or no, never a value."""
    found = env.values()
    return {n: n in found for n in names}


def use_aliases(slots: dict) -> contextvars.Token:
    """From here on, in this context, `get(slot)` reads the stored credential `slots[slot]`. Undo with reset_aliases(token)."""
    return _alias.set(dict(slots))


def reset_aliases(token: contextvars.Token) -> None:
    _alias.reset(token)


def stored_name(name: str) -> str:
    return _alias.get().get(name, name)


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


def hold_from_file(names) -> None:
    """What a top-level process holds from .env when it starts."""
    values = gather(names)
    hold(values)
    _from_file.update(values)


def forget_removed() -> None:
    """Let go of the values this process read from .env that are no longer in it, so removing one takes effect at the next task.
    (A running task keeps its own view.)"""
    for name in _from_file - set(env.values()):
        _held.pop(name, None)
        _from_file.discard(name)


def clear() -> None:
    _held.clear()
    _from_file.clear()


def held() -> list[str]:
    """The names (never the values) of the credentials this process holds."""
    return sorted(_view())


def available(name: str) -> bool:
    return stored_name(name) in _view()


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
    view, real = _view(), stored_name(name)
    if real not in view:
        points = f" (@{real})" if real != name else ""
        raise VaultError(f"credential {name!r}{points} is not available to this agent: set it in .env (or on the Setup page), and the "
                         "agent that starts this one must hold it and this role must declare it")
    return view[real]


def model_key(stored: str) -> str:
    """The API key called `stored` that this context holds ("" if it holds none): for the model client only."""
    return _view().get(stored, "")


def found_in(data: bytes) -> str | None:
    """The name of a held credential whose value is in the bytes, or None: for a binary file, which cannot be scrubbed."""
    for name, value in _view().items():
        if len(value) >= MIN_SCRUB and any(value.encode(enc) in data for enc in ("utf-8", "utf-16-le")):
            return name
    return None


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
