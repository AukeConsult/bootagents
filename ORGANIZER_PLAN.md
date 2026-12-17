# Plan: one organizer in the lead for all sub-agent processes

Status: built. README "Concurrency" describes what it does now. It replaces the "each parent keeps its own processes" part of
[SUBAGENT_POOL_PLAN.md](SUBAGENT_POOL_PLAN.md). The request queue of that plan is not affected.

## What is wrong with what is built

Each loop agent keeps the sub-agent processes it started. So:

- Two parents that need the same role with the same parameters start two processes.
- A sub-agent belongs to its parent. When the parent process ends (idle stop, crash, kill), its sub-agents exit with it,
  although another parent could have used them.
- Nobody knows what runs in the whole tree.

(Cancelling a *task* does not stop processes, neither now nor in this plan.)

## The idea

The agent at the top of the tree (normally the lead) is the **organizer**. It alone starts, lends and stops sub-agent
processes, and keeps the book **in memory**. No process file, so nothing can be left locked.

**Every request into an agent carries the organizer's hook address**, and the agent reports the status of that task
straight to it, not by way of its parent.

**Cancelling cascades to tasks, never to processes.**

```mermaid
sequenceDiagram
    participant L as Lead (organizer)
    participant P as Parent agent
    participant S as Sub-agent process
    P->>L: lend me a "researcher" (ticket)
    alt none for this parameter set
        L->>S: start (credentials on stdin)
        S->>L: ready
    end
    L->>P: address + lease id
    P->>S: the sub-task, with the hook (port + ticket)
    S->>L: status: accepted t1
    S->>L: status: calling the model, running a tool, waiting
    S->>P: log lines, result (as today)
    S->>L: status: finished t1
    P->>L: release lease
    Note over L,S: no lease, no task, idle time passed: L stops S
```

Only management and status go to the lead. Tasks, logs, questions and results still go between parent and sub-agent.

## The hook travels with the request

Every message from one agent to another (a task, a follow-up request, an answer) has the metadata `organizer`:

| field | is |
|---|---|
| `port` | the lead's port. Only a number: the address is always `127.0.0.1`, so a message cannot point an agent elsewhere |
| `ticket` | a random secret the lead makes for one root task and everything below it. It dies with that task |

- A request **without** it comes from outside (you, the page, another program): the receiver is the organizer for it,
  makes the ticket and stamps every message it sends down.
- A request **with** it: the receiver reports that task to the hook and passes both fields down unchanged.
- A sub-agent accepts only the port of the lead that started it, and a top agent accepts none. Messages have no login, so
  without this a forged one could make a fake lead hand out sub-agents and receive their tasks. (Letting one process
  serve several leads is possible later and needs a login first.)
- The ticket is never logged, saved, put in a debug record or shown to a model.

## Who does what

| part | does |
|---|---|
| Organizer (in the lead) | the table: parameter set → process; leases; the live task tree; starting, stopping, idle time; cancels the sub-tasks of a task that ended; kills a process that stopped answering |
| Parent agent | asks for a process, sends the sub-task, releases the lease. Keeps no processes |
| Every sub-agent | reports its tasks to the hook; cancels its own tasks when told to; exits by itself if the lead is gone |

### The three calls (on the lead's own port, all with the ticket)

| call | body | answer |
|---|---|---|
| `lease` | role, the asking task, budget ceiling | address and lease id, once the process serves |
| `release` | lease id | ok (releasing twice is harmless) |
| `status` (the hook) | process id, task id, parent task id, state, activity, step, tokens so far | ok, or `cancel` |

States: `accepted`, `running`, `waiting for you`, `waiting for its caller`, `finished`, `failed`, `cancelled`, `lost`,
and the number of requests waiting in line for the task.
Activity: calling the model, running a tool (its name), waiting for sub-agents. No task text, no results, no values.

A report is sent at every change and every 5 seconds while a task runs. The organizer can answer `cancel`, so a cancel
reaches a task even if the cancel call itself got lost. The lead's `GET /organizer/tasks` shows the whole tree live
(the web page can use it).

### Cancel inside each process

| event | what happens |
|---|---|
| A task is cancelled or fails | the organizer finds its sub-tasks in the tree and cancels each. The processes stay |
| A parent process dies | the same, for the tasks it had asked for. Sub-agents it used stay and serve others |
| A sub-agent stops reporting and answering (15 s) | the organizer kills it; its other tasks fail with an error; the next lease starts a new one |
| The lead dies | every sub-agent cancels its tasks and exits (today's parent watch, made orderly) |
| A tool is running in a thread | Python cannot interrupt it. A `cancelled` flag is added that long tools can check; others finish |

## Rules that must always hold (each gets its own test)

1. A sub-agent never runs a task it cannot report: if the hook does not accept `accepted`, the task is refused.
2. A process is never stopped while it has a lease or reports a running task, unless it stopped answering.
3. A process being stopped is never lent out (one owner, one event loop: no race).
4. Nothing waits without a limit: `lease`, `release`, `status`, the start and the stop of a process.
5. The lead knows the end of every task it saw start: a report, a cancel, or "lost".
6. A lost `release` cannot keep a process for ever, and a wrong one cannot stop a busy one (leases **and** reports decide).
7. A ticket is useless after its root task ended.

## What has to change

1. **The hook on every message** between agents: a new metadata key, set where tasks and answers are sent down.
2. **Depth travels with the task.** Depth is now a start argument of the process (`--depth`), which a shared process
   cannot have. It moves into the task's metadata, like the budget, and so does the log indent.
3. **The organizer**, a new module `functions/core/organizer.py`: the keeping code of `Runnable` moves there.
4. **The lead computes the parameter set** (from the root task's skillset, values and credentials), so there is one place
   that decides, and no secret or role definition travels in a message. A parent only names the role.
5. **The status reports and the per-task cancel** in `Agent`, so every agent type has them.
6. **Tests**: the scenarios of `evals/pool_live.py` stay, and these are added: two different parents share one process; a
   parent process is killed and the sub-agent it used finishes its other task and stays; an idle parent stops and its
   sub-agents stay; a cancel reaches the third level; a lost release; a frozen sub-agent; the lead killed; a forged hook
   port and a wrong or dead ticket are refused; the live tree matches what runs.
7. **Docs**: README "Concurrency", CLAUDE.md, AGENT_INTERFACES.md, the skill document.

Built in this order, each part tested before the next: hook and reports (nothing else changes yet), the live tree and the
cancel cascade, then the organizer takes over the processes.

## Safety

The calls can start processes that hold credentials, so:

- The ticket is required on every call. Loopback only, `Host` checked.
- A lease is given only for a root task that is running, for a spawnable role its skillset allows, within its `max_agents`.
- A process gets exactly the credentials its asking parent could hand it today. Today a sub-agent of a sub-agent gets the
  model key, not other tokens; that stays, so the two can be different processes of one role.

## Limits and risks

- The lead is a single point. It already is: when it ends, everything ends.
- One organizer per tree. Two top agents (the lead and `dummy`, say) do not share processes.
- A shared process that crashes takes every task in it down. They fail with an error, they do not hang.
- A few small local calls per sub-task; no extra model tokens.
