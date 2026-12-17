---
name: core-mechanisms
description: The base mechanisms every agent rests on (task lifecycle, parallel tasks, the request queue of a task, the organizer and its hook, shared sub-agent processes, cancel, the classes that hold them) and how to test them so that nothing hangs. Use before changing src/functions/core, serve.py, task.py or how tasks, answers and sub-agents are sent, when adding an agent type, and when a task hangs, waits for ever or leaves processes behind.
---

# Core mechanisms and their tests

Read `README.md` "Concurrency" for the behaviour from outside. This says where it lives, what must stay true and how to
check it.

## Who holds what

| class / module | holds |
|---|---|
| `core.runnable.Runnable` | the process: context, log, child processes; kept children (`lease_child`, `release_child`, `rest`, `reap`, `discard_child`) |
| `core.agent.Agent` | the task lifecycle (`execute` → `drive` → `work` → `finish`), one `Job` per running task, the queue of a task (`queues`, `wait_turn`), `release_children`, `cleanup`, `cancel` |
| `core.llm_agent.LLMAgent` | `follow_up`: the next request of a task is the next turn of the conversation |
| `core.loop_agent.LoopAgent` | rounds, `borrow`, `parameter_set`, `starter`, `run_child`; `core.repeat_agent` uses the same |
| `core.organizer` | `Organizer` (in the top agent: tickets, the live tree, leases, lending, health), `Remote` (a sub-agent's three calls), `Reporter` (one per task) |
| `core.task_queue.TaskQueue` | the line of one task: one holder, FIFO, bounded, closable |
| `serve.QueueingHandler` | takes a turn **before** the a2a library sees a message; gives it back if the agent never got it |
| `functions.task` | the metadata keys: `question`, `answers`, `request_id`, `request_done`, `budget`, `organizer` (the `Hook`), `depth` |

A new agent type overrides `work()` (and perhaps `follow_up`, `check_guards`). It gets all of this from `Agent`; it must
not keep per-task state on `self`, start processes itself, or finish a task by another way than returning `Done`.

## What must stay true

**Tasks and requests**
- State of a task is in its `Job` (or a ContextVar), never on the agent instance: tasks run side by side.
- A message for a running task is an answer only if `answers` names the open question. Anything else waits. Never guess:
  a request taken as an answer could approve a write nobody saw.
- One request of a task runs at a time. Each caller sees only events stamped with its own `request_id`
  (`serve.own_events`). Send agent messages with `Agent.message`, which stamps.
- Every turn taken is given back: success, failure, cancel, a caller that gave up. A closed queue refuses everyone waiting.
- A later request is never looser than the earlier ones (rules and guardrails are combined).

**The organizer and the hook**
- Every message from an agent to a sub-agent has the hook (`with_hook`) and a task the depth (`with_depth`). A new kind of
  message between agents must carry them.
- A sub-agent never runs a task it cannot report, and takes a hook only of the lead that started it; a top agent takes none.
  The ticket is never logged, saved, traced or shown to a model. Only a port travels, never a host.
- A process is stopped only when nothing leases it **and** no task in it reports, or when it does not answer.
- Releasing is by lease id and may happen twice. Never call `release_child` for a lent process yourself.
- Lending is done in the root task's context (`Tree.context`): a sub-agent names a role, never credentials or definitions,
  and gets no more than it was given itself.
- Cancel tasks, not processes.
- A last report (finished, failed, cancelled) counts whenever it comes, also after its request has ended. `Reporter.end`
  sends it even if the task sending it is being cancelled. Lose either and the lead keeps the task on its tree, cancels it
  a second time and takes the process to be busy.

**The agents' token** (`functions.auth`)
- Every call to an agent carries `auth.headers()`; only its card and the static `/dashboard` page are public. That holds for
  the A2A client (`serve`), the organizer's calls, a status probe, the monitor and a child's check on its parent
  (`watch_parent`). Without it the agent answers 401, which a caller takes for silence: a sub-agent then thinks its parent
  is dead and exits. A new call to an agent needs the header.
- The token is a file in the registry folder, so every process and caller of one stack must see the same `A2A_REGISTRY`.
  It never goes on a command line, into the environment, a message, a registry entry or a log.

**Processes**
- A child's parent is a process, not a port (`--parent-pid`): a restarted lead takes the same port, knows nothing of the
  old sub-agents and would never stop them.
- A process is shared only if `LoopAgent.parameter_set` is equal. Anything fixed at process start (arguments, stdin
  secrets and roles, what is resolved at intake from the environment) must be in that hash. What may differ per task must
  travel with the task.
- Whatever leases must release, on every path: use `release_children` / `cleanup`. A count that is one too high keeps a
  process for ever; one too low stops a busy one.
- A pooled process is never terminated because one task ended. Cancel the task (`cancel_subtask`), keep the process.
- Depth and budget come with the task (`job.task`), never from the process (`self.depth` is only the process's floor).
- Every wait has a limit (start, status probe, queue turn, cancel). A new `await` on another process needs one.
- Never block the event loop (it cannot answer `/status`, and a parent then thinks it is dead).

## Testing

Run these after any change to the above. All the test files at once (real processes, offline model, no API key):

```powershell
python -m pytest tests/test_task_queue.py tests/test_organizer.py tests/test_agent_pool.py tests/test_runnable.py tests/test_ports.py tests/test_auth_process.py tests/test_server.py
```

| what | command | covers |
|---|---|---|
| the line of a task | `python -m pytest tests/test_task_queue.py` | order, own results, stale answer, a request before a question, fail and cancel refuse the waiting, the limits, a caller that gives up |
| the organizer's rules | `python -m pytest tests/test_organizer.py` | who may report, lease and release; what ending a task stops; a silent process; the reporter; the HTTP calls |
| kept processes | `python -m pytest tests/test_agent_pool.py` | the lease bookkeeping with stand-ins, then every scenario below with real processes, offline |
| start, stop, parent watch | `python -m pytest tests/test_runnable.py` | what a child is started with; `stop()` kills what will not end and never hangs; a child exits when its parent is gone |
| ports | `python -m pytest tests/test_ports.py` | a child picks its port and tells its parent; a taken port gives another |
| the token | `python -m pytest tests/test_auth_process.py` | a real agent refuses a call without it; a child watching its parent is answered |
| the whole server | `python -m pytest tests/test_server.py` | page, lead and context agent start and run a task, also when the usual ports are taken |
| start and stop scenarios | `python -m evals.pool_live --offline --only 5,6,7,8,9,11,13,19` | kept after a task, stopped when idle, started again, killed, lead or parent gone |
| the scenarios alone | `python -m evals.pool_live --offline [--only 6,13]` | 23 scenarios; `evals/pool_live.py` |
| the real model | `python -m evals.pool_live --runs 3` | the same; costs tokens, so only when the user asks |

Reports are in `works/evals/pool-<time>/report.json`; a failed scenario holds the end of the top agent's output. `HUNG` in
the output means a scenario passed its time limit: treat it as the most serious kind of failure.

### Writing a test for these

- Use real processes and real time limits. A stand-in for the thing under test proves nothing about hangs.
- **Every await has a limit** (`asyncio.wait_for`, `until(...)`), and the failure says what was waited for.
- Make the timing yours: hold a sub-agent busy by having it ask and answer when you want (`Held` in `pool_live`, `Probe`
  and `hold:` in `test_task_queue`). Do not sleep and hope.
- Judge facts the program reports (the `started`/`reusing`/`stopped` lines, pids, the registry, states), never what a
  model wrote, except markers the task asked it to repeat.
- A scenario that must show a race first checks that the race happened (as `not_taken_as_answer` checks that the question
  came after the second request).
- Kill the whole process tree afterwards, and check nothing is left (`ports.pid_alive`).
- Settings: `BOOTAGENTS_IDLE_SECONDS` (tests use 0 unless they test keeping; `tests/conftest.py`),
  `BOOTAGENTS_QUEUE_SECONDS`.

## Something hangs

1. Which wait? The top agent's stderr and each agent's `/status` (registry entry → port) show the last line.
2. A task waiting on a question nobody shows: the question went to a caller without `ask=`.
3. A second message that "does nothing": it has no `answers` metadata, so it waits behind the question it meant to answer.
4. A process that never stops: it has a lease or a task that still reports. `GET /organizer/tasks` on the lead shows the
   tasks; look for a path that ends a job without `release_children` or `reporter.end`.
5. A reused process that behaves like an old configuration: something fixed at start is missing from `parameter_set`.
6. A sub-agent that exits a few seconds after it started: its check on its parent is refused (401, no token) or the parent
   is gone.
