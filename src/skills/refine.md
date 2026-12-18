---
name: refine
group: delegate
runnable: bootagents.worker:Worker
input: plain text: what to write, and what makes it good enough (the checker judges the result against this).
output: plain text: the final version, which the checker accepted.
kind: repeat
worker: writer
check: done_check
max_rounds: 3
description: Writes something and improves it round by round until a checker judges it good enough, at most 3 times; fails if it never is.
use_when: the result must meet a stated bar (length, tone, covering every point) and a first draft may not.
avoid_when: one attempt is enough, or the bar cannot be stated in the task.
asks_user: only if essential information is missing
---
A repeat agent: no LLM of its own. Each round it runs the writer on the task (from round 2 with the previous draft and
the checker's feedback), then runs done_check on the draft. It returns the writer's latest draft as soon as done_check
says it is done.
