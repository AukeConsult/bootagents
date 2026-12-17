---
name: agent-interfaces
description: How agents talk to each other and to their callers (the A2A wire, the agents' token, start-up arguments and stdin, the message metadata keys, the calls to the lead, results, questions), the rules that keep those messages safe, and how to add or change one. Use before adding or changing a message, a metadata key, an endpoint, a start-up argument or what a result holds, when writing another caller of an agent, and when a call is refused or a value does not arrive.
---

# Interfaces and communication between agents

[AGENT_INTERFACES.md](../../../AGENT_INTERFACES.md) is the full description (sections 2 and 3). This says which channels
there are, where each lives, what must stay true and how to change one. For lifecycle, queues, processes and cancel use
the `core-mechanisms` skill.

## The channels

| from → to | how | where |
|---|---|---|
| caller → agent | A2A JSON-RPC over HTTP on `127.0.0.1:<port>`, `POST /`; `GET /status` | `functions.serve` (`serve`, `connect`, `send_task`) |
| agent → caller | the response stream: log lines, debug records, questions, the result or failure | `Agent.message`, `serve.consume` |
| parent → sub-agent | the same A2A call, with the task's rules in the metadata | `LoopAgent.run_child` |
| parent → new process | command line, then stdin for credentials and a skillset's own roles; the child writes its port to the `--announce` file | `Runnable.popen`, `spawn_child` |
| sub-agent → lead | `POST /organizer/status`, `/lease`, `/release` with its ticket and port | `core.organizer` (`Remote`, `Reporter`) |
| anyone local → agent | `GET /.well-known/agent-card.json` and `/dashboard`: the only public paths | `serve.build_card` |

The monitor finds agents in the registry folder and reads `/status`. The page's own API is `src/client/API.md`.

## The metadata keys

Declared in `functions.task` (`tokens` in `functions.tokens`).

| key | direction | says |
|---|---|---|
| `parent_task` | down | the caller's task id |
| `service_id` | both | the service a task belongs to |
| `skillset`, `request` | down | the rules of the task; debug, guardrails, deadline |
| `budget`, `depth` | down | how many sub-agents it may start; how deep it is |
| `organizer` | down, on every message to a sub-agent | the lead's port and the ticket |
| `brief` | caller → top agent | what came before; never sent to a sub-agent |
| `answers` | down | which question this message answers |
| `question`, `ask` | up | the question's id; `caller` if it stops at the parent |
| `request_id`, `request_done` | up | which request this is about; it is done, the task goes on |
| `debug` | up | this update is a record, not a log line |
| `tokens` | up, with the result or failure | what the task cost |

## What must stay true

- **One interface for every kind.** A caller does not need to know the type of the agent it calls.
- **The token.** Every call but the two public paths carries `auth.headers()`. It says the caller may talk, not that the
  message is right: any process of the same user can read it, so the receiver checks everything again at intake.
- **What an agent sends about a task goes through `Agent.message`** (records through `send_record`): it removes
  credentials, applies the result filter, and adds the service id and request id. Never build a bare message to a caller.
- **A value that does not parse fails the task** (`skillset`, `request`, `budget`, `depth`, `organizer`): never run
  without it. A malformed `service_id` is ignored.
- **Never in a message:** a credential or a parameter's value, a skillset's role definitions (names only), anything a
  model chose as metadata. Only a port travels, never a host.
- **A sub-agent is never looser than its parent:** rules, guardrails and deadline go down with the task.
- **A message for a running task is an answer only if `answers` names the open question.** Otherwise it is a new request.
- **Results:** the text is never cut. Files are `raw` parts, never `data` parts, and a model never sees their content.
- **A2A library details stay in `serve`** and the agent base class; an agent type only returns `Done` or `Pause`.

## Adding or changing a metadata key

1. The key and its `with_x` / `x_of` pair in `functions/task.py`; `x_of` raises `ValueError` on a bad value.
2. Stamp it where it is sent: `LoopAgent.run_child` for a task going down (and its answers, if they need it),
   `serve.send_task` if the human's side sends it.
3. Read it at intake (`Agent.execute`), or in `serve.consume` if the caller must see it.
4. Show it on the Interfaces page: add it to `metadata` in `client/clientapi.py` and a `data-fill="metadata.<key>"` in
   `webui/interfaces.html`. A test fails for a `*_KEY` of `functions.task` that is missing; a key written as plain text or
   declared elsewhere (`parent_task`, `brief`, `tokens`) it cannot find, so add those yourself.
5. The table in `AGENT_INTERFACES.md` section 2 and the table above.
6. A test that a bad value fails the task.

A new start-up argument is read in `Runnable.main` or `context_parser`, passed in `spawn_child`, and listed in
`AGENT_INTERFACES.md` section 3. A secret never goes on the command line. A new call to another agent needs the token and
a time limit.

## Testing

Run these after any change to the above. All the test files at once (offline, no API key):

```powershell
python -m pytest tests/test_task.py tests/test_service.py tests/test_auth.py tests/test_auth_process.py tests/test_task_queue.py tests/test_organizer.py tests/test_debug_and_ask.py tests/test_results.py tests/test_skillsets.py tests/test_guardrails.py tests/test_monitor.py
```

| what | command | covers |
|---|---|---|
| the task contract | `python -m pytest tests/test_task.py` | the caller's task id, the budget split and its limits, the indent of a log line |
| the service id | `python -m pytest tests/test_service.py` | it is on every message, down and back, and on a failure |
| the token | `python -m pytest tests/test_auth.py tests/test_auth_process.py` | the token file, who is refused, a real agent against a caller without it |
| requests and answers | `python -m pytest tests/test_task_queue.py` | one request at a time, what counts as an answer, the request id |
| the hook and the lead | `python -m pytest tests/test_organizer.py` | the hook and depth on a message, the calls to the lead |
| questions and records | `python -m pytest tests/test_debug_and_ask.py` | a question to the caller and its answer, debug records up the tree |
| results | `python -m pytest tests/test_results.py` | the text, the media type, attachments and their limits |
| rules that travel | `python -m pytest tests/test_skillsets.py tests/test_guardrails.py` | the skillset and the task request going down with a task |
| the Interfaces page | `python -m pytest tests/test_monitor.py -k interfaces` | its numbers come from the code, every metadata key is on it, the sample card is a real one |

## A call is refused or a value does not arrive

1. **401:** the caller has no token, or reads it from another `A2A_REGISTRY` than the agent.
2. **A sub-agent refuses a task:** no `organizer` hook, or one that does not name the lead that started it.
3. **The task fails at once:** a metadata value did not parse; the failure text says which.
4. **A second message does nothing:** it has no `answers`, so it waits behind the request before it.
5. **A value is missing below the first level:** it is not stamped in `LoopAgent.run_child`.
