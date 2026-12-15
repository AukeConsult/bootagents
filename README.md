# bootagents

Multi-process agent demo built on the A2A protocol. Every agent, from the lead down, is its own Python process and
follows the same lifecycle (see below): it gets a task, works on it while sending logs back, may start sub-agents of
its own, and returns one result to its caller.

## Layout

```
pyproject.toml
src/bootagents/     the runnables (lead, worker, monitor, demo: each can be started as its own process)
    worker.py       The standard agent: python -m bootagents.worker <role> <port> [--depth N --budget N --parent-port P]
    lead.py         The root agent (port 9300): a Worker that runs under the 'lead' skill
    monitor.py      Status page: agent tree with recent log lines, http://127.0.0.1:9000
    demo.py         Starts monitor + lead, sends one request, prints the log, answers questions from the terminal
src/functions/      shared core libraries (imported by the runnables, never started directly)
    agent.py        Agent: the standard lifecycle (intake, run, spawn, finish) every agent process follows
    task.py         The task contract (Task, log format, caller id in message metadata) and the spawn limits
    runnable.py     Runnable: the base class every runnable extends (run, main, popen)
    llm.py          LLM helpers (step, synthesize). Claude if ANTHROPIC_API_KEY is set, else offline stand-in
    serve.py        Hosts an AgentExecutor as an A2A server; client helpers (connect, consume)
    registry.py     Where running agents advertise themselves (override with A2A_REGISTRY)
src/skills/         worker skill catalog: one <role>.md per agent role (see below)
tests/
```

## The agent lifecycle

Each agent (`functions.agent.Agent`) works the same way, whether it is the lead or a sub-agent:

1. **Intake.** Its caller (another agent, or the human through the demo) hands it a task: the A2A task id, the
   instruction text, and, for a sub-agent, the caller's own task id in the message metadata. Its role's skill supplies
   its standing instructions.
2. **Run.** It thinks (one LLM step) and works, sending log lines back to its caller as status updates. It may ask the
   human a question: the task pauses with `INPUT_REQUIRED` and resumes with the answer.
3. **Spawn.** If the task has independent parts, it starts sub-agents (new processes, roles chosen from the skill
   catalog), forwards their log lines and questions upward, and waits for all their results.
4. **Finish.** It sends one result back to its caller, then stops the sub-agents it started.

Log lines are forwarded verbatim up the tree, indented by depth, so the root sees the whole run, for example
`    [generalist] finished` under `  [worker2] spawning 2 sub-agent(s)`. A sub-agent's question travels up through
every parent to the human, and the answer travels back down. If a sub-agent fails, its parent fails too, and the
failure reaches the caller as a `FAILED` task.

**Limits** (in `functions/task.py`): at most 4 sub-agents per agent, a depth of 2 below the root, and 12 sub-agents
for the whole request (each agent hands a share of its budget to its children). A sub-agent whose parent stops
answering exits on its own.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Run

```powershell
# optional: use real Claude instead of the offline stand-in
$env:ANTHROPIC_API_KEY = "..."
bootagents-demo "Compare SQLite, Postgres and DuckDB, and suggest which to pick."
```

Open http://127.0.0.1:9000 while it runs to watch the agent tree and each agent's recent log lines. The individual
runnables can also be started with `bootagents-lead`, `bootagents-monitor` and `bootagents-worker <role> <port>`.

Without an API key the demo uses an offline stand-in. To see nested sub-agents offline, put a delegation marker in the
request; any agent allowed to spawn will start one generalist per part:

```powershell
bootagents-demo "Review the draft and then polish it [delegate: check facts | check tone]"
```

## Worker skill catalog

`src/skills/` describes the general function of each kind of agent. Any agent that may start sub-agents sees the
catalog (what each role does, when to use it, when to avoid it) and may only pick roles from it, so its suggestions
for which sub-agents to run stay within what exists. Each agent then runs under its own skill file's instructions.

Current roles: researcher, analyst, critic, summarizer, writer, coder, fact_checker, generalist (the fallback), and
`lead` (the root agent; marked `spawnable: no`, so it is never offered as a sub-agent).
To add a role, drop a new `<name>.md` into `src/skills/`: frontmatter with `name` (same as the file name),
`description`, `use_when`, `avoid_when` and `asks_user`, then the worker's instructions as the body.
Print the whole catalog as one document with:

```powershell
python -m skills
```

## Test

```powershell
pytest
```
