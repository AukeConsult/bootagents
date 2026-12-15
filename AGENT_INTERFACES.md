# Agent interfaces

How to talk to an agent, what each agent type does, and how to write a new one, for building agents in another project
from this code. It describes what the code does today; the source is the reference
(`src/functions/core/`, `src/functions/serve.py`, `src/functions/task.py`, `src/functions/tools.py`, `src/skills/`).
[SKILLS.md](SKILLS.md) is a different document: the generated catalog of roles for a planning LLM.

Contents: [1. What an agent is](#1-what-an-agent-is) · [2. Talking to any agent](#2-talking-to-any-agent-the-wire-interface) ·
[3. Starting an agent](#3-starting-an-agent-the-process-interface) · [4. The three agent types](#4-the-three-agent-types) ·
[5. Special agents](#5-special-agents-lead-dummy-context) · [6. Writing a new agent type](#6-writing-a-new-agent-type) ·
[7. Reusing this in another project](#7-reusing-this-in-another-project)

## 1. What an agent is

An agent is one OS process that serves the [A2A protocol](https://a2a-protocol.org) (a2a-sdk 1.x, JSON-RPC over HTTP) on
`127.0.0.1:<port>`. It runs one task at a time per task id through a fixed lifecycle, whatever its type:

1. **Intake**: a caller (the human, or another agent) sends a task as a text message.
2. **Run**: the agent works and streams log lines back. It may stop to ask the human a question, and carries on once it
   has the answer.
3. **Spawn** (loop agents only): it starts sub-agents, relays their logs and questions upward and waits for their results.
4. **Finish**: it returns exactly one result (or one failure), then stops the sub-agents it started.

What an agent *is* (its role) is a skill file, `src/skills/<role>.md`. What it *does* is decided by its **type**
(`kind` in the skill):

| kind | class | uses an LLM | what `work()` does |
|---|---|---|---|
| `plain` | `PlainAgent` | no | runs one registered Python function on the task text and returns its output |
| `llm` | `LLMAgent` | yes | a model conversation with tools until the model answers |
| `loop` | `LoopAgent(LLMAgent)` | yes | the same, plus a `spawn_subagents` tool that starts child agents |

Every agent process runs the same code (`Agent`); the types differ only in `work()`.

## 2. Talking to any agent (the wire interface)

The interface is the same for all types, so a caller does not need to know which type it is talking to.

### Endpoints

| URL | What |
|---|---|
| `GET /.well-known/agent-card.json` | the A2A agent card: `name` = the role, `description` = the skill's description, one skill (id `work`), the JSON-RPC binding (A2A protocol 1.0) at `http://127.0.0.1:<port>/`, `streaming: true`, `text/plain` in and out. It is also how you tell an agent is up. |
| `POST /` | A2A JSON-RPC (`SendMessage` and the other A2A methods) |
| `GET /status` | JSON: `name, pid, port, uptime_s, active, completed, errors, recent[] (id, input, state, secs), logs[]` (the last log lines) |
| `GET /dashboard` | a small HTML page that polls `/status` |

### Sending a task

A task is a text message from the user role. Optional metadata keys on the message:

| metadata key | meaning |
|---|---|
| `parent_task` | the caller's own task id, when the caller is an agent (shown in the agent's first log line) |
| `brief` | what came before this task: earlier tasks and their results as one text. An `llm`/`loop` agent adds it to its system prompt; a `plain` agent ignores it. Never sent to sub-agents (the parent writes their tasks). |

The agent itself is started with the rest of the task's context (role, depth, budget); see section 3.

### What comes back

The response is a stream. Only the states below are used:

| state | when | `text` |
|---|---|---|
| `WORKING` | many times | one log line, `"  " * depth + "[role] message"`, for example `[word_counter] running handlers.text:word_stats` |
| `INPUT_REQUIRED` | the agent (or one of its sub-agents) needs the human | the question; for a sub-agent's question it starts `[role] asks: ` |
| `COMPLETED` | finished | no status text: the result is an **artifact** named `"<role> result"` with one text part. The last `WORKING` line before it is `[role] finished`. |
| `FAILED` | any exception, a bad input, a step cap, a sub-agent failure | `"<role> failed: <repr of the error>"` |

To **answer a question**, send a new message with the same `task_id` and `context_id` the question came with. The agent
resumes where it stopped. A task that is cancelled (`cancel`) drops its state and stops its sub-agents.

A result and every log line, question and failure are scrubbed of credential values the process holds (section 4.4).

### As a client in Python

`functions.serve` has the client side. One call sends a task, shows the log, and relays questions to you:

```python
from a2a.types import TaskState
from functions.serve import send_task

async def ask_human(question: str) -> str:
    return input(question + "\n> ")

r = await send_task("http://127.0.0.1:9300", "Compare SQLite and DuckDB",
                    on_status=lambda state, text: text and print(text),
                    ask=ask_human)               # without ask=, a question ends the call (r["state"] is INPUT_REQUIRED)
# r = {"state", "task_id", "context_id", "text", "artifacts": [result text, ...]}
if r["state"] == TaskState.TASK_STATE_COMPLETED:
    print("\n".join(r["artifacts"]))
```

From the console: `bootagents-send <port|url> "task"` (result on stdout, logs on stderr, exit code 0 completed, 1 failed, 2 no
agent answering). `consume()` turns any A2A response stream into the same summary dict, and `connect(url)` makes a client
with no read timeout.

### The registry entry

While an agent runs it writes `<registry>/<port>.json` (the registry is `%TEMP%\bootagents-registry`, or `A2A_REGISTRY`)
and removes it on exit. The monitor uses these to list agents; you can too.

```json
{"name": "researcher", "port": 51234, "pid": 4321, "role": "researcher", "kind": "llm", "depth": 1,
 "parent_port": 9300, "live": false, "model": null, "credentials": []}
```

`credentials` holds names only, never values. `live` is true when an API key is set (the agent calls the real model).

## 3. Starting an agent (the process interface)

```text
python -m bootagents.worker <role> <port> [--depth N] [--budget N] [--parent-port P]
bootagents.exe worker <role> <port> ...            (the PyInstaller build; see README "Standalone exe")
```

| argument | meaning | default |
|---|---|---|
| `role` | the skill to run under (`skills.get(role)`; an unknown role falls back to `generalist`, `researcher_2` maps to `researcher`) | none, or the class's `default_role` |
| `port` | the port to serve on | none, or the class's `default_port` |
| `--depth` | 0 for the root; one more per level | 0 |
| `--budget` | how many more sub-agents this agent and its descendants may start | `MAX_AGENTS` (12) |
| `--parent-port` | the port of the agent that started this one | none |
| `--secrets-stdin` | credentials arrive as JSON on stdin (see 4.4); added by a parent, never by hand | off |

Every runnable is started the same way (`MyClass.popen(*args)` runs `python -m <module> <args>`), so one process can
start another from anywhere.

**Lifetime.** A top-level agent (no `--parent-port`) stays up until stopped. A child checks its parent's `/status` every
2 seconds and exits after 3 misses, so a crashed parent leaves no orphans. A parent ends its children with
`terminate()` when the round or the task is over.

**Limits** (`functions.task`): `MAX_DEPTH = 2` (an agent at depth 2 cannot spawn), `MAX_CHILDREN = 4` per spawn call,
`MAX_AGENTS = 12` for a whole request (the budget is split down the tree).

## 4. The three agent types

### 4.1 Plain agent (`kind: plain`): no LLM

Runs one Python function on the task text, in a thread with a 30 second timeout (`tools.TIMEOUT`), and returns what it
returns. Use it for a database read or update, a calculation, a call to a service: anything where the work is fixed code
and an LLM would only add risk.

**Input.** The task text is the function's input, in one of two forms:
- a JSON object, used as the function's arguments (checked against its schema);
- any other text, which goes into the function's single required string field. If the function needs several fields,
  the task must be a JSON object, or the task fails with `the task for <tool> must be a JSON object with the fields: ...`.

**Output.** The function's return value: a string as is, anything else as JSON text. The same value is the artifact.

**To add one**, two files:

```python
# src/handlers/text.py            (every module in src/handlers is imported automatically)
from functions.tools import tool

@tool("word_stats", "Count the words and sentences in a text and find its longest word.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def word_stats(text):
    ...
    return {"words": 12, "sentences": 2, "longest_word": "analytics"}
```

```markdown
<!-- src/skills/word_counter.md -->
---
name: word_counter
runnable: bootagents.worker:Worker
input: the text to analyse.
output: a JSON object {"words", "sentences", "longest_word"}.
kind: plain
handler: handlers.text:word_stats
description: Counts the words and sentences in a text and finds its longest word. A plain Python function, no LLM.
use_when: exact counts for a given text are needed.
avoid_when: the task needs judgement about the text rather than counts.
asks_user: never.
---
Runs handlers.text:word_stats on the task text.
```

Run `python -m skills --write SKILLS.md` afterwards (a test fails while it is stale). A plain skill's `output` must name
every field its handler returns (a test checks this). A plain agent cannot ask the human.

**As a standalone top-level agent** (a fixed port, started by you, not spawned): subclass `PlainAgent`, set the defaults,
and expose `main` (this is `src/bootagents/dummy.py` in full):

```python
from functions.core.plain_agent import PlainAgent

class Dummy(PlainAgent):
    default_role, default_port = "dummy", 9400

main = Dummy.main
if __name__ == "__main__":
    main()
```

Handlers take their arguments from an LLM or a person, so write them as specific, parameterised operations (never "run
this SQL"). Inputs are validated against the schema, with a flat schema of `string`, `integer`, `number`, `boolean`,
`array` and `object` fields.

### 4.2 LLM agent (`kind: llm`)

A model conversation with a fixed set of tools. The skill file's body is the model's instructions; the skill's `output` is
appended to them as "The result you return must be: ...".

**Loop** (`LLMAgent.work`): ask the model; if it calls tools, run each and give all the results back; repeat until it
answers without a tool call (that answer is the result). Capped at `max_steps = 6` model turns, and then the task
fails (`<role> used all 6 steps without finishing`).

**Tools the model sees:**
- every tool named in the skill's `tools:` line (comma-separated names registered with `@tool`);
- `ask_user(question)`: only if the class has `can_ask = True` (the default) and it has asked fewer than 2 times.
  This pauses the task with `INPUT_REQUIRED` and resumes with the human's answer as the tool result.

The model can only name registered tools: an unknown tool name comes back to it as an error result. A tool that raises
comes back as an error result too (with credential values removed), so the model can recover. The same function can be a
plain agent's handler and an LLM tool.

**Minimal role:**

```markdown
---
name: archivist
runnable: bootagents.worker:Worker
input: plain text saying what to find or store.
output: plain text: what was found or stored.
kind: llm
tools: note_finder, note_keeper
description: Looks up and stores notes.
use_when: ...
avoid_when: ...
asks_user: only if it is unclear which note is meant.
---
You are an archivist. Use the notes tools to answer. Do not invent notes.
```

**Customising.** Subclass `LLMAgent` to change `max_steps` or `can_ask`, to offer more tools (`extra_tools(job)` returns
tool specs) and to run them (`run_call(job, up, call)` returns a `Result`, or a `Pause` to wait for the human). See
`bootagents/context.py` (`can_ask = False`).

**Offline.** Without `ANTHROPIC_API_KEY`, `llm.chat` answers with a scripted stand-in (rules in the `functions/llm.py`
docstring) so the whole flow runs and is testable with no network. Keep that path working. `ANTHROPIC_MODEL` picks the
model (default `claude-sonnet-5-5`). Do not force `tool_choice` to a specific tool: current models reject it, so the
prompt tells the model to use the tool and `tool_choice` stays `auto`.

### 4.3 Loop agent (`kind: loop`)

An LLM agent that can also delegate. It has everything in 4.2 (but `max_steps = 8`) plus the tool
`spawn_subagents`:

```json
{"subagents": [{"role": "researcher", "task": "self-contained instruction"},
               {"role": "word_counter", "task": "the text to count"}]}
```

- `role` is one of the skills that are `spawnable` (the model is given the catalog: each role's kind, runnable, input and
  output format, so it can write a task a plain agent accepts). `lead` and `context` are `spawnable: no`.
- Each call is a **round**: the parent starts one process per sub-agent, each on a free port, runs them in parallel,
  forwards their log lines upward verbatim and relays a sub-agent's question as its own (`[role] asks: ...`, answered
  by the same human), and waits for all of them. The results go back to the model as the tool result, one block per role:

  ```text
  ## researcher
  <its result>

  ## word_counter
  {"words": 12, ...}
  ```

  The model may then spawn again or answer. A repeated role in one call becomes `role_2`, `role_3`.
- The tool is offered only while `depth < MAX_DEPTH` and the budget has room. If a round cannot start, the model gets an
  error result.
- If any sub-agent fails, the parent fails too (`<role> failed: ...`).
- **Which code runs for a sub-agent** is the `runnable:` line of its skill. The class there is started with
  `<role> <port> --depth <n> --budget <n> --parent-port <port>`, so a custom runnable for a role must accept those
  arguments (subclass `Worker`, or `Agent`, which parses them for you).

A loop agent is the right choice for the root of a request. For a sub-agent, prefer `llm` or `plain`: delegation costs a
process per child and counts against the budget.

### 4.4 Credentials (all types)

A secret must never reach a model, a task, a log or a result. Values live in `secrets.env` (git-ignored; template
`secrets.env.example`), never in `.env` or `os.environ` (children inherit those).

- A skill (`credentials: github_token`) or `@tool("name", ..., credentials=["github_token"])` **declares names**.
- A top-level agent loads the names it needs from `secrets.env`. A loop agent hands each child only the names that child's
  role declares, on the child's stdin (`--secrets-stdin`), never the command line or environment.
- A tool reads a value with `vault.get("github_token")`, which works only inside a tool that declared it.
- Everything an agent sends out (log lines, question, result, failure, the report to the model) is scrubbed of every value
  it holds.
- Do not log, return or print a value, put one in a task, or ask for one with `ask_user`.

`credential_check` (role) and `handlers/credentials.py` are the diagnostic and the template.

## 5. Special agents (lead, dummy, context)

These are not new types; they are the three types with fixed ports.

| role | runnable | type | port | notes |
|---|---|---|---|---|
| `lead` | `bootagents.lead:Lead` | loop | 9300 | the root agent: `Worker` with default role `lead`. Splits a request and delegates; `spawnable: no`. |
| `dummy` | `bootagents.dummy:Dummy` | plain | 9400 | echoes its task; the template for a standalone plain agent. It is spawnable. |
| `context` | `bootagents.context:Context` | llm, `can_ask = False` | 9500 | writes the running summary of a task for the monitor page; `spawnable: no`. |

`bootagents.worker.Worker` is a factory, not an agent: its `from_argv` reads the role's `kind` and returns a `PlainAgent`,
`LLMAgent` or `LoopAgent`. To fix a role and port, subclass `Worker` and set `default_role` and `default_port`
(`Lead` is five lines). To fix the class too, override `agent_class(kind)` (as `Context` does). Do not add agent logic to
`Worker`; put it in a class in `functions/core`.

## 6. Writing a new agent type

A new type is a subclass of `Agent` with a `work()` method, in its own module in `functions/core/`. This is the whole
contract:

```python
from functions.core.agent import Agent, Done, Pause

class MyAgent(Agent):
    async def work(self, job, up):
        # job.task: Task(id, text, role, depth, budget, parent_id, brief)
        # up: where status updates go; use `await self.say(up, "doing X")` to log a line to the caller
        ...
        return Done("the result")                        # finish
        # or: return Pause("a question for the human", ("self", None))   # wait for the answer
```

What you get for free from `Agent`: the A2A lifecycle (`execute` → `drive` → `work` → `finish`), the server, `/status`,
the registry entry, log lines, failure reporting (any exception becomes `FAILED`), credentials, the parent watch and
cleanup.

Rules for `work()`:
- It is called again after a `Pause`, once the human has answered; the answer arrives in `job.pending_answer`
  (when `Pause.who` is `("self", None)`). Keep what you need to resume in the `Job` (its fields persist between calls),
  because the process holds no other per-task state.
- It must not block the event loop (an agent that blocks cannot answer `/status` and the monitor shows it as down). Run
  blocking work in a thread (`asyncio.to_thread`).
- Return one `Done` or `Pause`. To fail, raise.
- Every tool call a model makes must be answered with a tool result, or the next model call is rejected.

Then wire it in: a subclass of `Worker` whose `agent_class` returns it for a `kind`, a `kind` value the skill parser
accepts (`skills.KINDS`), and a skill file. Add a test next to the existing ones in `tests/`.

## 7. Reusing this in another project

The agent code is a library, `src/functions/`, with no import from `src/bootagents/`. To start an agent project from it:

1. **Copy** `src/functions/` (all of it, because `llm` imports `functions.context`), `src/skills/` (the catalog loader,
   plus whichever `.md` roles you keep; `generalist` must stay, it is the fallback) and `src/handlers/` (your functions).
   Keep them as top-level packages: `functions` imports `skills` and, lazily, `handlers` by those names.
2. **Copy** the entry points you need from `src/bootagents/`: `worker.py` (the factory), plus `lead.py` /
   `dummy.py` as 10-line templates for a fixed role and port. `monitor`, `server`, `demo` and `send` are optional tools.
3. **Dependencies** (`pyproject.toml`): `a2a-sdk[http-server]>=1.0` (it must be 1.x), `anthropic`, `httpx`, `uvicorn`,
   `starlette`, Python 3.10+. `pip install -e .` again whenever you add or move a package.
4. **Settings**: `.env` for `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` (loaded by `functions.env`, real environment
   variables win), `secrets.env` for credentials.
5. **Then**: write handlers, write skill files, run `python -m skills --write SKILLS.md`, start an agent with
   `python -m <your module> <role> <port>`, and send it a task with `functions.serve.send_task`.

Calling an agent from a project that does **not** use this code needs nothing but an A2A client: section 2 is the whole
contract, so any A2A 1.x client can send tasks and answer questions.

Things to know when starting out:
- Run runnables with `-m` (`python -m pkg.mod`), never as plain scripts; `Runnable.popen` depends on that.
- Local ports are slow to fail on Windows (about 2 seconds a connect), so wait for an agent with `wait_for_card`, which
  also checks the process is still alive, not with a bare retry loop.
- Agents bind `127.0.0.1` only and have no authentication. Do not expose them on a network as they are.
