# bootagents

Multi-process A2A agent demo. Every agent (the lead and all sub-agents) is its own Python process running the same
lifecycle: intake a task, run it while logging to its caller, optionally spawn sub-agents and wait for them, then finish
with one result. See README.md for the full description.

## Layout and terminology

- `src/bootagents/` holds the **runnables**: `lead`, `worker`, `web_worker`, `sql_worker`, `dummy`, `context`, `send`, `monitor`, `server`, `demo`. Each
  can be started as its own process and has a `main()` plus a console script (`bootagents-demo`, `-lead`, `-worker`, `-dummy`, `-context`,
  `-send`, `-monitor`, `-server`). `server` starts `monitor` + `lead` + `context` and stays up; `monitor` is the web page (port 9000)
  with a form that sends a task to a registered top-level agent. Its runs (`functions.runs.Runs`) are in memory: the
  page polls them, and an agent's question holds the run until `POST /api/tasks/<id>/answer`. `Runs.document`
  (`functions.document.Document`) is the page's document: JSON `{"name", "steps"}`, an array of `input`, `log` and
  `result` steps that share the run id as `task_id`. `Runs.start()` adds the input and an empty log, `drive()` appends log
  lines, the question and the human's answer (`kind` log/question/answer) and `finish()` adds the result (`ok` false for a
  failure). After each milestone (sent, question, answer, result) `Runs.milestone()` has the context written in the
  background, one summary at a time per task: `Runs(summarizer=...)` calls it with `functions.context.payload()` (goal,
  role, the previous context, the new log lines, the event) and adds the answer as a `context` step (`after` says which
  milestone); `monitor.summarize` sends it to the running top-level agent with role `context` (`bootagents.context:Context`,
  port 9500, an `LLMAgent` with `can_ask = False`; offline it answers `functions.context.offline_summary`). No context
  agent, or a failure: no step, and the run is unaffected. The history also goes forward: `Runs.start()` sends each task
  with a **brief** (`functions.context.brief(*document.earlier())`: the newest summary plus the last 5 completed
  tasks and their results, capped) in the message metadata (`task.with_brief`/`brief_of`, `Task.brief`, `send_task(brief=)`).
  `LLMAgent` passes `job.task.brief` to `llm.chat(..., brief)`, which puts it in the live system prompt; the task text
  stays the first message, so the offline stand-in, plain agents and the document's input are unchanged. Sub-agents are
  not given it (the lead writes their tasks); a new document is a new conversation. Events for a task not in the document (sent before `new()`)
  are ignored, so there is no generation counter. It is
  saved as `<name>.json` after every change in the work area `works_dir()` (`BOOTAGENTS_WORKS`, relative to the project
  root, default `works/`, git-ignored; names are validated by `clean_name`, never a path); the monitor builds it with a
  store, `Runs()` alone is in memory (what tests use, and `tests/conftest.py` points `BOOTAGENTS_WORKS` at a temp folder).
  Routes: `/api/document`, `.md`, `.json`, `POST /api/document/name` (rename) and `POST /api/document/new`. Every agent writes `live` and `model`
  (from `llm.LIVE`/`llm.MODEL`) into its registry entry; the page's mode banner is built from the top-level LLM/loop
  agents' `live` flags. Every monitor route goes
  through `local_only` (Host must be `127.0.0.1:9000`/`localhost:9000`, no foreign Origin, writes must be JSON); keep new
  routes behind it, because the page can start agents' work. `send` is the human's console client for one running agent (result on stdout, logs on stderr, exit codes
  0/1/2); `demo` and `send` share `functions.serve.send_task`, which relays an agent's questions to the human.
  `dummy` is a top-level `PlainAgent` subclass (port 9400, skill `dummy`, handler `handlers.dummy`): the template for a
  standalone agent of a fixed type, which skips the `Worker` factory. It is also spawnable, as the example of a role whose
  skill names a runnable other than `Worker`.
- `functions.core.agent.Agent` implements the A2A lifecycle (`execute` -> `drive` -> `work` -> `finish`), with `Job`,
  `Done`, `Pause` and `Result`. The six agent types are base classes in their own modules and only differ in `work()`:
  `core.plain_agent.PlainAgent` (no LLM; runs the skill's `handler` function), `core.llm_agent.LLMAgent` (tool loop with
  `llm.chat`, capped by `max_steps`) and `core.loop_agent.LoopAgent(LLMAgent)` (adds the `spawn_subagents` tool; a spawn
  call is a "round": `start_round` -> wait on `job.events` -> `end_round`, and its result goes back to the model as the
  tool result), and `core.repeat_agent.RepeatAgent(LoopAgent)` (no LLM of its own: rounds of the skill's `worker` role then its
  `check` role as leaf sub-agents, via `LoopAgent.start_round(leaf=True)`/`collect`, until the checker's verdict is done, else
  a failure after `max_rounds`; its round state lives in `Job.round/phase/last/feedback`). `core.sql_agent.SQLAgent(LLMAgent)`
  offers the tools `functions.sql.make_tools` generates from the `## Tables` section of its skill's body (`kind: sql`,
  `database: <file in works/>`): one typed, parameterised tool per table and `Allow:`ed operation, so an LLM never writes SQL
  (identifiers only from the description, values bound, schema-validated by `tools.run`; keep it that way when extending it, and
  keep writes opt-in). `core.web_agent.WebAgent(LLMAgent)` (`kind: web`; skill fields `sites`, `search`, `max_requests`) offers
  the read-only tools `functions.web.make_tools` builds: `web_fetch`, `web_tables` and, with `search: brave`, `web_search`. All
  requests go through `web.Fetcher`, which is the security boundary and must stay so: public addresses only (every address a host
  resolves to, re-checked on each redirect: all agents listen unauthenticated on 127.0.0.1, so a web agent that could fetch
  loopback would let a page drive them; there is deliberately no switch for it), the `sites` list, robots.txt, size/time/rate
  limits, and `job.requests` against `max_requests`. Page text is untrusted: keep the `warning` on results and keep web agents
  without any tool that writes. The search key is a credential (`brave_api_key`). **`sql` and `web` roles run in their own
  executables**: their skill's `runnable` must be `bootagents.sql_worker:SQLWorker` / `bootagents.web_worker:WebWorker`
  (`skills.KIND_RUNNABLE`, enforced by the parser), `Worker.kinds` says which kinds a runnable hosts and `Worker.agent_class`
  imports the classes lazily, so the main build never imports `core.web_agent`/`core.sql_agent` (a test checks it). A new type
  is a new `Agent` subclass in its own module there, plus an entry in `Worker.agent_class` and `skills.KINDS`.
  `work()` returns `Done(text)` or `Pause(text, who)`; a Pause is how a question to the human suspends the task, and
  `deliver_answer` resumes it (the job keeps the whole LLM message history, queue of pending calls, and spawn state).
- `bootagents.worker.Worker` is a factory, not an agent: its `from_argv` reads the role's `kind` and returns the matching
  class (`agent_class`; a loop agent is just `LoopAgent`, it starts sub-agents by the role's `runnable`). `Lead` is a `Worker` with default role `lead` and port 9300. Do not add agent logic to those two;
  change the classes in `functions.core`. Roles differ only by skill file.
- `functions.tools` is the registry of Python functions (`@tool(name, description, schema)`), used both as a plain
  agent's `handler` and as an LLM `tools:` entry. Put your functions in `src/handlers/` (every module there is imported
  automatically). Inputs are validated against the schema and calls time out; the LLM can only name registered tools.
  Write handlers as specific, parameterised operations (never "run this SQL"), because their input comes from an LLM.
- `functions.task` holds the `Task` contract and the limits (`MAX_DEPTH`, `MAX_CHILDREN`, `MAX_AGENTS`). The caller's task
  id travels in message metadata (`with_parent`/`parent_id_of`); process context (role, depth, budget, parent port)
  travels on the command line.
- Every runnable subclasses `functions.core.runnable.Runnable`: call `super().__init__()`, implement `run()`, override
  `from_argv()` if it takes CLI args, and expose `main = MyClass.main` at module level (the console-script entry point).
  Start one from another with `MyClass.popen(*args)`, which runs `python -m <its module> <args>`.
- The generic process basics live in `Runnable`, not in `Agent`: context (`port`, `depth`, `budget`, `parent_port` and
  `context_parser()` for their CLI flags), the log buffer (`log`/`record`, shown by the monitor), child processes
  (`spawn_child`, `stop`, `free_port`, `wait_for_http`) and the parent watch (`main` starts it when `parent_port` is set).
  Put anything not specific to A2A there; `Agent` keeps only tasks, status updates, questions and results.
- `src/functions/` holds the shared libraries. The core classes sit under `functions/core/`: `runnable` (`Runnable`),
  `agent` (`Agent`), `plain_agent`, `llm_agent` and `loop_agent`. The helpers they use stay at the top level: `llm`, `tools`,
  `serve`, `task`, `registry`. New base classes go in `core`, new helpers beside `llm`. Runnables import from here;
  nothing in `functions` imports from `bootagents`, and it is never started directly.
  `functions.tools` imports the sibling `handlers` package lazily (`ensure_loaded`), which is the only upward import.
- `functions.agents.AGENTS` is the hardcoded list of every agent role by name with its executable (the runnable,
  `module:Class`); `agents.table()` prints it. `tests/test_agents_list.py` keeps it equal to the skill catalog, so a new
  role goes in both.
- `src/skills/` is the skill catalog: one `<role>.md` per agent role (frontmatter: name, description, use_when,
  avoid_when, asks_user, `runnable: module.path:Class`, `input` and `output` (the formats the role takes and returns; shown
  to the planner, and `output` is added to an LLM agent's own prompt; a test checks that a plain skill's declared
  `output` names every field its handler returns); optional `kind: plain|llm|loop|repeat|sql`, `database` (sql; the tables are described in the body), `handler` (plain), `tools`
  (llm/loop), `worker`/`check`/`max_rounds` (repeat; `skills.load` checks both roles exist and are not repeat roles), `spawnable: no`; body: the agent's instructions). `runnable` is the code a loop agent starts for the role
  (`LoopAgent.runnable_for` -> `core.runnable.resolve_runnable`, a lazy import by name, so `functions` still has no
  hard import of `bootagents`); most roles use `bootagents.worker:Worker`, `lead`, `dummy` and `context` have their own. A loop
  agent's prompt lists only the spawnable roles, with their kinds and runnables. Add a role by adding
  a file; the file name must match `name`, and `generalist` must stay (it is the fallback, and a loop agent so unknown
  roles can still delegate). `lead` is root-only. `SKILLS.md` at the project root is the generated planning document
  (`skills.catalog_markdown()`, written for an LLM to plan with; plain agents' input formats come from their handler's
  schema). After changing a skill file, a handler's schema or the limits in `functions.task`, run
  `python -m skills --write SKILLS.md`; a test fails while it is stale. Never edit it by hand.
- **Credentials** (`functions.vault`; README "Credentials"): values live in the git-ignored `secrets.env`
  (`BOOTAGENTS_SECRETS`), never in `.env`/`os.environ` (children inherit that) and never in a model query. A skill
  (`credentials:`) or `@tool(..., credentials=[...])` declares names; `skills.credentials_needed(role, root)` is what an
  agent holds (the root loop agent also holds every spawnable role's, so it can hand them down). `Runnable.main` loads
  them (top-level: from the file; a child: from its stdin, when `Runnable.popen(credentials=...)` added `--secrets-stdin`),
  `LoopAgent.start_round` passes each child `vault.grant(its role's names)`, a tool reads one with `vault.get` (only
  inside `tools.run`'s `vault.scope`), and `vault.scrub` runs on tool results, errors, `Runnable.record`, `Agent.send`,
  results, failures and questions. Do not log, return or print a value, put one in a task, or ask for one with `ask_user`
  (the answer goes into the conversation). Never read or print `secrets.env`, or create one holding a user's real values;
  `tests/conftest.py` points `BOOTAGENTS_SECRETS` at a missing file so tests never see it, and `tests/test_vault.py`
  checks with a canary value that nothing leaks (model messages, logs, results, registry, command line). The `credential_check`
  role and `handlers/credentials.py` are the diagnostic and the template.
- **Standalone exe** (README "Standalone exe"): `pyinstaller bootagents.spec --noconfirm` builds three folders side by side in `dist/`: `bootagents/` (everything else), `bootagents-web/` and `bootagents-sql/` (the web
  and sql roles; the web one will hold Playwright, which is very large, hence its own build). A `Runnable` with
  `executable = "bootagents-web"` is started by `Runnable.popen` (when frozen) from `<dist>/bootagents-web/bootagents-web.exe`
  with `BOOTAGENTS_HOME` = the main folder so `.env`, `secrets.env` and `works/` stay there; a missing exe is a `RuntimeError`
  naming it. Each is one-folder (on
  purpose: one-file would unpack per agent process and `terminate()` would only end the stub). `bootagents.__main__`
  (`bootagents <command>` or `-m <module>`; also the `bootagents` console script and `python -m bootagents`) is the exe's
  entry point and is not a runnable. It exists because a frozen exe has no `python -m`: `Runnable.popen` still builds
  `<sys.executable> -m <module> ...`, and in the exe that re-runs itself, which runs the module with `runpy` as `__main__`.
  When frozen, `env.ROOT` is the exe's folder (`.env`, `secrets.env`, `works/`). A module that is only named by a string
  (skill `runnable:`, `handlers/` auto-import) is invisible to PyInstaller, so the spec collects whole packages; a new
  top-level package or data file needs a line in `bootagents.spec`. `build/` and `dist/` are git-ignored.
- `AGENT_INTERFACES.md` documents the agent interfaces (wire protocol, start-up arguments, the plain/llm/loop types, writing a
  new agent, reusing the code in another project). Written by hand: update it when you change `functions.core`, `serve`,
  the skill fields or the task/limits contract.
- `tests/` holds the pytest suite.

Call the contents of `src/bootagents/` "runnables" in docs.

## Commands

```powershell
pip install -e ".[dev]"      # after adding or moving packages, reinstall so the editable install sees them
pytest                       # offline tests, no API key or network
bootagents-demo "request"    # end-to-end run; monitor at http://127.0.0.1:9000
```

## Conventions and gotchas

- Runnables launch each other via `Runnable.popen` (`python -m`), never by file path, so they work from any directory.
- `llm.py` uses Claude when `ANTHROPIC_API_KEY` is set, otherwise an offline stand-in. Default model is
  `claude-sonnet-5-5` (override with `ANTHROPIC_MODEL`). Keep the offline path working; the tests rely on it.
- Do not force `tool_choice` to `{"type": "tool"}`: current models reject it with a 400. Use `auto` and say so in the
  system prompt.
- Offline stand-in rules (see `llm.py` docstring): the lead splits on "and"/commas/`;`; any other agent offered the spawn
  tool does so for a `[delegate: a | role -> b]` marker in its task, and an agent calls a tool it has for `[use: tool {json}]`.
  Tests and demos use these to exercise nesting, plain agents and tools without an API key.
- `llm.chat` talks the Anthropic tool-use protocol (assistant `tool_use` blocks, then a user message of `tool_result`
  blocks answering every one). `LLMAgent.work` keeps that history in the `Job`; keep every tool call answered. The live
  path has not been exercised against the real API since it was written, so check it with one small live run when changing it.
- On Windows a connection to a closed local port takes ~2s to fail, so never retry-loop on connects without also checking
  the process is alive (`wait_for_card` does). A failing agent reports `up.failed(...)` and does not re-raise.
- Never block an agent's event loop: while it is blocked it cannot answer `/status`. `import anthropic` takes ~3s cold, so
  `llm._client()` does it in a thread and caches the client (the first live task used to freeze the lead, and the monitor
  then deleted its registry entry). For the same reason the monitor (`monitor.one`) shows a silent agent as down and only
  removes its registry entry after `GRACE` seconds of silence, never on one missed answer: an agent registers itself once.
- Inside a `python -m pkg.mod` process a class's `__module__` is `__main__`; `Runnable.popen` resolves the real name so
  agents can start agents. Run runnables with `-m`, never as plain scripts.
- The agent registry lives in the temp dir (`%TEMP%\bootagents-registry`, override with `A2A_REGISTRY`). On Windows,
  `terminate()` skips cleanup hooks, so stale entries can remain; `monitor` removes them.
- Credentials for agents go in `secrets.env` (git-ignored, template `secrets.env.example`), see the Credentials bullet above.
  The user's API key is in `apikeys.txt` (git-ignored). Never print it, commit it, or write it to another file; pass it
  to a process through the environment only. Settings (key, `ANTHROPIC_MODEL`, ...) can also come from a git-ignored
  `.env`, loaded by `functions.env.load()` from `functions/__init__.py` (so before `llm`/`registry` read the
  environment); real environment variables win, values are never printed, `.env.example` is the template, and I must not
  create a `.env` containing the user's key. `tests/conftest.py` sets `BOOTAGENTS_NO_ENV_FILE=1` so the suite stays
  offline whatever `.env` holds; a new test that needs the file must clear that variable (see `tests/test_env.py`).
- Dependencies are declared in `pyproject.toml` (there is no requirements.txt). The a2a-sdk must be 1.x.
- Shell is PowerShell on Windows. Ports used: 9000 (monitor), 9300 (lead), 9400 (dummy), 9500 (context), random free ports for workers.
- `bootagents-server` starts children that `terminate()` does not stop on Windows (no cleanup hooks run), so a test that
  starts it must kill the whole tree (`taskkill /PID <pid> /T /F`, see `tests/test_server.py`).
