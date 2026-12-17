# Plan: parallel tasks and reused sub-agent processes

Status: built. The per-parent keeping of processes was then replaced by [ORGANIZER_PLAN.md](ORGANIZER_PLAN.md).

## Requirements

1. Tasks run in parallel.
2. A sub-agent process is started once for each specific parameter set.
3. It stays alive after its task is finished, until it has been inactive for a set time.
4. A request after that starts it again.
5. A second request for a task that is already running waits until the preceding one has finished, then runs.
6. This is built into the base classes, so every kind of agent has it.
7. All of the above is proven by automated tests and by an extensive live test.

## What happens today with a second request

Measured with the real `Agent` class (only `work()` replaced). The a2a library already runs the two in order, but:

- If the first one completes the task, the second caller receives **the first request's result**. The second request still
  runs afterwards, and its result is delivered to nobody.
- If the first one asks a question, the waiting request is **taken as the answer**, although it was sent before the question
  existed. This could approve a write nobody has seen.

Nothing in the program sends such a request today, but any local client can.

## The queue

- A message for a running task is either an **answer** or a **request**. An answer names the question it answers; only that
  is given to the question. Everything else waits in line. (An outside A2A client must echo the question's id to answer.)
- Requests run one at a time, in the order they arrived. The next starts when the preceding one has its result, so a
  question and its answer come first.
- Each caller gets only its own request's log lines, result and token count.
- The task is completed only when nothing waits. A request that arrives while the task is completing is refused with a
  clear message.
- A model agent takes the next request as the next turn of the same conversation. Other agents run it as new input.
- A queued request is held by the task's rules **and** its own, so it can only be tighter.
- If the preceding request fails or is cancelled, the waiting ones are refused with the reason and not run.
- At most 10 requests wait for one task, and none longer than `BOOTAGENTS_QUEUE_SECONDS` (default 600).

## Where it is built

| Base class | What it gets |
|---|---|
| `Runnable` | keeping child processes: start, reuse, idle stop, replace a dead one |
| `Agent` | the queue, telling answers from requests, cancelling one task, the budget per task |
| `LLMAgent` | a queued request as the next turn of the conversation |
| `LoopAgent` | works out the parameter set and asks `Runnable` for a child; `RepeatAgent` inherits it |

`serve.py` hands an incoming request to the agent's queue before the library sees it, and `send_task` and `run_child` put
the question's id on an answer.

## Behaviour

- Each loop agent keeps the sub-agents it starts and reuses them for later rounds and tasks. One process handles several
  tasks at once (`asyncio`, the way a top-level agent already does; no thread per task).
- **Parameter set** = the role and its definition, the skillset's own role definitions it needs, the resolved parameters
  and settings (model, endpoint, database, ...) and the credential values. A difference in any of them means another process.
- Shared by tasks in one process, because they are applied per task: the task text and brief, the skillset's allow and deny
  lists, guardrails, service id and budget.
- "Once" means **once per parent**. If the lead and a nested loop agent both need the same set, each has its own process.
  One process for the whole stack would need a shared broker that holds every parent's credentials; that is not planned.
- Only sub-agents are stopped when idle. The lead, the context agent and the monitor stay up.
- `BOOTAGENTS_IDLE_SECONDS` sets the time (default 300; 0 = today's behaviour, stop after the round). The clock starts when
  the last task on a process ends. A sub-agent waiting for an answer is busy.

## Steps

The program keeps working after each one.

1. **The queue** (`Agent`, `LLMAgent`, `serve.py`). First, prove that the library accepts a next request for a task that is
   left open after a result. It fixes the two faults above and does not depend on the pool.
2. **Budget travels with the task** (`Agent`). Today it is on the command line when a sub-agent starts. It moves into the
   message, and the sub-agent never accepts more than its command-line value. Depth stays on the command line.
3. **Cancel one task, not the process** (`Agent`, `LoopAgent`). A failed or cancelled round sends a cancel for each
   unfinished sub-task, and each sub-agent passes it on to its own. The parent notes each sub-task's id as it starts.
4. **The pool** (`Runnable`, used by `LoopAgent` instead of spawn and stop).
   - The key is the parameter set. The parent works it out for the child's role; values still never travel in messages, and
     credential values are only kept as a hash.
   - Two copies of a role (`writer`, `writer_2`) share one process. The copy's name goes with the task, so logs stay apart.
   - If two tasks need the same new process at once, only one is started. A dead one is replaced.
   - Each start, reuse and stop is a log line with the role and pid.
5. **Idle stop** (`Runnable`). The parent runs the clock, not the sub-agent, so a task is never sent to a process that is
   just exiting. Each parent keeps at most 12 idle processes and stops the longest idle first.
6. **Memory.** A sub-agent keeps only its last few finished tasks.
7. **Automated tests** (`tests/test_task_queue.py`, `tests/test_agent_pool.py`): real processes, the offline model, no
   tokens. Every row of the table below that does not need a real model, plus the budget and cancel steps. They need a
   test-only way to keep a task busy.
8. **Live test** (`python -m evals.pool_live`): real model, real processes, run by hand.
9. **Docs:** README, CLAUDE.md, AGENT_INTERFACES.md.

## Live test

It runs in a sandbox like the eval rig's: its own works folder, registry and `.env`, with only the model settings taken
from the project's `.env`. It uses a test role with one parameter, whose value must show up in the answer, and an idle time
of 30 seconds. It costs tokens; every task carries a `max_tokens` guardrail and the report gives the total.

It judges from facts, not from the model's wording: the start, reuse and stop log lines, pids, the registry and the times.

| # | Scenario | Passes when |
|---|---|---|
| 1 | 5 tasks sent at once | all succeed, their run times overlap, each answer holds only its own marker |
| 2 | Many tasks and rounds with one parameter set | exactly one process was started for it |
| 3 | Two parameter sets, tasks interleaved | two processes; every answer shows its own value |
| 4 | A value or credential changes in `.env` | new tasks go to a new process; the old one stops when idle |
| 5 | A task has finished | the process is alive, and a later task gets the same pid |
| 6 | No work for longer than the idle time | the process is gone and its registry entry too |
| 7 | A task just before the idle time ends | same pid, and the clock starts over |
| 8 | A request after the stop | a new process starts and the task succeeds |
| 9 | Requests arriving right around the idle time | none fails |
| 10 | One of two tasks is cancelled or fails | the other completes in the same process |
| 11 | A pooled process is killed by hand | the next task starts a new one |
| 12 | Nested sub-agents | reused and stopped the same way |
| 13 | The lead is stopped | no agent process is left |
| 14 | Soak: waves of tasks with random pauses | all succeed, nothing is left over, process count and memory stay level |
| 15 | Three requests for one running task | they run one after another, in order, and each caller gets only its own result |
| 16 | A request is sent before a question is asked | it is not taken as the answer; the answer is, and the request runs afterwards |
| 17 | The preceding request fails or is cancelled | the waiting ones are refused and never run |

The report (per scenario: pass or fail, pids, start counts, times, tokens) goes to `works/evals/`. The work is done when all
17 pass in three runs in a row.

## Risks

- After an idle stop the next live request waits for a new process again (about 11 s on the development machine: 3 s
  start, 8 s loading the model library).
- A tool already running in its thread finishes even when its task is cancelled, including a write.
- An idle sub-agent holds its credentials and accepts unauthenticated local messages for longer than today. A shorter idle
  time reduces this.
