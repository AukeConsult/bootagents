---
name: json_check
group: check
runnable: bootagents.worker:Worker
input: a JSON object {"result": the text to check}.
output: a JSON object {"done": true when the text is valid JSON, "feedback": what is wrong with it}.
kind: plain
handler: handlers.checks:json_valid
description: Checks that a text is valid JSON. A plain Python function, no LLM; the checker of a repeat role whose worker must return JSON.
use_when: it is named as the `check` of a repeat role, or a text must be tested for being JSON.
avoid_when: the text only needs to read well; use done_check for a judgement.
asks_user: never
---
Runs handlers.checks:json_valid on the worker's result and says whether it parses. This is the example of an exact
condition for a repeat role: copy it and the handler to test something else.
