# bootagents

Multi-process agent demo built on the A2A protocol. A lead agent uses an LLM to decide which sub-agents to start.
Each sub-agent is a new Python process. If a sub-agent needs the human, the lead pauses with `INPUT_REQUIRED`,
relays the question, and forwards the answer back.

## Layout

```
pyproject.toml
src/bootagents/     the runnables (lead, worker, monitor, demo: each can be started as its own process)
    lead.py         Lead agent (port 9300): plans, spawns worker processes, relays questions, merges results
    worker.py       Generic sub-agent: python -m bootagents.worker <role> <port>
    monitor.py      Status page for all running agents: http://127.0.0.1:9000
    demo.py         Starts monitor + lead, sends one request, answers questions from the terminal
src/functions/      shared core libraries (imported by the runnables, never started directly)
    runnable.py     Runnable: the base class every runnable extends (run, main, popen)
    llm.py          LLM helpers (plan, work, synthesize). Claude if ANTHROPIC_API_KEY is set, else offline stand-in
    serve.py        Hosts an AgentExecutor as an A2A server; client helpers (connect, consume)
    registry.py     Where running agents advertise themselves (override with A2A_REGISTRY)
src/skills/         worker skill catalog: one <role>.md per sub-agent role (see below)
tests/
```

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

Open http://127.0.0.1:9000 while it runs to watch the agent processes. The individual runnables can also be started
with `bootagents-lead`, `bootagents-monitor` and `bootagents-worker <role> <port>`.

## Worker skill catalog

`src/skills/` describes the general function of each kind of sub-agent. The lead's planning model sees the catalog
(what each role does, when to use it, when to avoid it) and may only pick roles from it, so its suggestions for which
sub-agents to run stay within what exists. Each worker then runs under its own skill file's instructions.

Current roles: researcher, analyst, critic, summarizer, writer, coder, fact_checker, generalist (the fallback).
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
