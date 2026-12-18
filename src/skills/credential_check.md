---
name: credential_check
group: example
runnable: bootagents.worker:Worker
input: any text (it is ignored).
output: a JSON object {"credential": "demo_token", "available": true or false, "fingerprint": the first 8 hex characters of the SHA-256 of the value, or null}.
kind: plain
handler: handlers.credentials:credential_check
description: Diagnostic that reports whether the demo_token credential reached this agent, with a short fingerprint of it, and never returns the value. It is also the example of a role that needs a credential.
use_when: you need to check that credentials are passed down the agent tree correctly.
avoid_when: any real work; it only reports on the demo_token credential.
asks_user: never
---
A plain agent: no LLM. It runs handlers.credentials:credential_check, which reads the demo_token credential inside the tool
and reports whether it is there. The credential comes from .env (top-level agent) or from the agent that started it.
