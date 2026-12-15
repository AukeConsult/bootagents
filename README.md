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

## Test

```powershell
pytest
```
