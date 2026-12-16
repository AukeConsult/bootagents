"""The opt-in trace (functions.trace): off by default, and never holding a credential's value."""
import json

from functions import trace, vault

CANARY = "canary-value-93751-do-not-write"


def test_nothing_is_written_without_a_folder(tmp_path, monkeypatch):
    monkeypatch.delenv(trace.VAR, raising=False)
    trace.write("lead", "t1", "task", text="hello")
    assert not list(tmp_path.iterdir())


def test_a_held_credential_is_replaced_everywhere_it_appears(tmp_path, monkeypatch):
    monkeypatch.setenv(trace.VAR, str(tmp_path))
    token = vault.use_task_secrets({"demo_token": CANARY})
    try:
        trace.write("lead", "t1", "tool", name="x", input={CANARY: [f'a "{CANARY}" b', 3]}, output=CANARY, error=False)
    finally:
        vault.reset_task_secrets(token)
    [path] = tmp_path.glob("trace-*.jsonl")
    text = path.read_text(encoding="utf-8")
    assert CANARY not in text and "[secret:demo_token]" in text
    event = json.loads(text)
    assert event["role"] == "lead" and event["event"] == "tool" and event["input"]["[secret:demo_token]"][1] == 3
