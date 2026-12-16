"""An opt-in full trace of what the agents did: every task, model turn and tool call with its whole input and output.

Off unless BOOTAGENTS_TRACE names a folder (the eval rig sets it for each run). Each agent process appends JSON lines to its
own file there, so processes never write into each other's. Credential values are replaced before anything is written. The
trace holds prompts, tool results and whatever data the tasks carried, so turn it on only to look into a run."""
import json
import os
import time
from pathlib import Path

from functions import vault

VAR = "BOOTAGENTS_TRACE"


def _clean(value):
    """The value with every held credential replaced, in every text of it (keys too)."""
    if isinstance(value, str):
        return vault.scrub(value)
    if isinstance(value, dict):
        return {_clean(str(k)): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return vault.scrub(str(value))


def write(role: str, task_id: str, event: str, **data) -> None:
    """Add one event. Never fails a task: a trace that cannot be written is left out."""
    folder = os.environ.get(VAR, "").strip()
    if not folder:
        return
    record = {"time": time.time(), "role": role, "task": task_id, "event": event, **_clean(data)}
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        with open(Path(folder) / f"trace-{os.getpid()}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
