# bootagents

Multi-process agent demo built on the A2A protocol. A lead agent uses an LLM to decide which sub-agents to start.
Each sub-agent is a new Python process. If a sub-agent needs the human, the lead pauses with `INPUT_REQUIRED`,
relays the question, and forwards the answer back.

| File | Role |
|---|---|
| `lead.py` | Lead agent (port 9300): plans, spawns `worker.py` processes, relays questions, merges results |
| `worker.py` | Generic sub-agent, started as `python worker.py <role> <port>` |
| `llm.py` | LLM helpers (planning, work, synthesis). Uses Claude if `ANTHROPIC_API_KEY` is set, else an offline stand-in |
| `serve.py` | Helper to host an `AgentExecutor` as an A2A server, plus client helpers (`connect`, `consume`) |
| `monitor.py` | Status page for all running agents: http://127.0.0.1:9000 |
| `run_ask_demo.py` | Demo driver: starts monitor + lead, sends one request, answers questions from the terminal |

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Run

```powershell
# optional: use real Claude instead of the offline stand-in
$env:ANTHROPIC_API_KEY = "..."
python run_ask_demo.py "Compare SQLite, Postgres and DuckDB, and suggest which to pick."
```

Open http://127.0.0.1:9000 while it runs to watch the agent processes.
