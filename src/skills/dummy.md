---
name: dummy
group: example
runnable: bootagents.dummy:Dummy
input: any text.
output: a JSON object {"echo": the text, "length": its number of characters}.
kind: plain
handler: handlers.dummy:dummy_echo
description: Placeholder plain agent that echoes its task text back with its length. It also shows a role that runs its own runnable (bootagents.dummy) instead of the standard worker.
use_when: a test or demo only needs to see that a sub-agent was started and answered.
avoid_when: any real work; it does nothing useful with the text.
asks_user: never
---
A dummy plain agent: no LLM. It runs handlers.dummy:dummy_echo on the task text and returns the echo.
