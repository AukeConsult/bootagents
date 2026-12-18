# The frontend API

The JSON API that serves the web page in [webui/](webui). The handlers and the route list are in
[clientapi.py](clientapi.py), [monitor.py](monitor.py) serves it next to the page's files, and every call the page makes is
in [webui/api.js](webui/api.js). How a sent task travels on to an agent is in the
[README](../../README.md#the-path-of-a-sent-task).

It is the page's own API, not a public one: it has no version and no login, and it listens on 127.0.0.1 only. The base
address is `http://127.0.0.1:9000` (another port if 9000 is taken).

## Rules for every call

| Rule | Otherwise |
|---|---|
| The `Host` header is the page's own address (`127.0.0.1:<port>` or `localhost:<port>`) | 403 `unknown host` |
| An `Origin` header, if sent, is that same address | 403 `cross-site request refused` |
| A `POST` has `Content-Type: application/json`, also when its body is `{}` | 415 `send JSON` |

Reads are `GET` and changes are `POST`. A refused call answers `{"error": "text"}` with a 4xx or 5xx status. A value typed
for a secret is never quoted back.

```powershell
Invoke-RestMethod http://127.0.0.1:9000/api/agents
```

```powershell
Invoke-RestMethod http://127.0.0.1:9000/api/tasks -Method Post -ContentType application/json -Body '{"port": 9300, "text": "list three colors"}'
```

## Agents and tasks

| Call | `api.js` | What it does |
|---|---|---|
| `GET /api/agents` (also `/api`) | `getAgents` | every running agent |
| `GET /api/tasks` | `getTasks` | the runs, newest first |
| `POST /api/tasks` | `sendTask` | send a task |
| `POST /api/tasks/{id}/answer` | `answerTask` | answer a run's question |

**`GET /api/agents`** is a list, parents before their sub-agents. Each entry has `name`, `port`, `pid`, `role`, `kind`,
`about`, `depth`, `parent_port` (empty for a top-level agent), `live`, `model`, `credentials` (names only), `ready`,
`problems`, `up`, and the role's `input` and `output`. An agent that is up adds `uptime_s`, `active`, `completed`,
`errors`, `recent` and `logs`. One that does not answer has `up: false`, and is dropped after 30 seconds of silence.

**`POST /api/tasks`**

| Field | Type | Default | Meaning |
|---|---|---|---|
| `port` | number | required | a running top-level agent |
| `text` | string | required | the task, 1 to 20,000 characters |
| `context` | boolean | `true` | send what came before in the session |
| `history` | whole number, 0 to 20 | 5 | how many earlier tasks go along |
| `debug` | boolean | `false` | collect debug records |
| `guardrails` | object | none | limits for this task, see [Guardrails](../../README.md#guardrails) |

It answers **201** `{"id": "..."}` at once, without waiting for the agent. Errors: 400 (a bad field), 403 (the session's
skillset does not allow the role), 404 (not a running top-level agent).

**`GET /api/tasks`**: each run has `id`, `role`, `text`, `state` (`running`, `asking`, `completed` or `failed`), `logs`
(the last 300 lines), `question`, `asked` (which question it is), `result`, `tokens`, `secs`, `debug` and `guardrails`.
Runs are held in memory: a restart loses them, and only the last 20 are kept. The session keeps what happened.

**`POST /api/tasks/{id}/answer`** takes `{"text": "...", "asked": 1}` and answers `{"ok": true}`. `asked` is optional, and
refuses an answer meant for an earlier question. Errors: 400, 404 (no such run), 409 (not asking, or an earlier question).

## The current session

| Call | `api.js` | Body | Answer |
|---|---|---|---|
| `GET /api/session` | `getSession` | | `{name, settings, steps, file, error}` |
| `GET /api/settings` | `getSettings` | | `settings` alone: `{service_id, skillset}` |
| `POST /api/session/new` | `newSession` | `{name?, skillset?}` | `{name}` |
| `POST /api/session/name` | `renameSession` | `{name}` | `{name}` |
| `POST /api/session/skillset` | `setSessionSkillset` | `{name}` | the settings; only before the first task |
| `POST /api/session/open` | `openSession` | `{name}` | `{name}`; makes a saved session the current one |
| `GET /api/session/debug/{id}` | `getDebug` | | the debug records of one task |
| `GET /api/session.md`, `.json` | `sessionFileUrl` | | a download |
| `GET /api/session/attachments/{file}` | `attachmentUrl` | | a file of a result, always a download |

Errors: 400 (a bad name), 404 (no such session or skillset), 409 (the name is taken; the session already has tasks; a task
is still running).

**Steps.** Every step has `type`, `task_id` and `role`, and all but `log` and `debug` have `at` (seconds since 1970).

| `type` | Other fields |
|---|---|
| `input` | `text`, and `debug`, `guardrails` when they were sent |
| `log` | `lines`: `[{at, kind, text}]`, `kind` is `log`, `question` or `answer` |
| `context` | `text`, `after` (`input`, `question`, `answer` or `result`) |
| `result` | `ok`, `secs`, `text`, `agent_task_id`, and `tokens`, `media_type`, `attachments` when there are any |
| `debug` | `count` (the records are fetched separately), `full` when no more are stored |

An attachment entry has `name`, its media type and size, `sha256` and `file` (the name to fetch it by), or `error` if it
could not be saved. `tokens` is `{input, output, total, calls, by_role}`.

**`GET /api/session/debug/{id}?from=0`** takes a task's id, or `latest`, and answers
`{id, role, text, state, total, full, records}`, with the records from number `from` on.

## Saved sessions

| Call | `api.js` | Answer |
|---|---|---|
| `GET /api/sessions` | `getSessions` | the saved sessions, the current one first |
| `GET /api/sessions/{name}/md`, `/json` | `sessionFileUrl` | one session, shown; `?download=1` saves it |
| `GET /api/sessions/{name}/attachments/{file}` | | a file of a result, always a download |

A row is `{name, current, tasks, failed, unfinished, first, last, at, skillset, service_id}`, or has `error` for a file that
cannot be read.

## Roles

A role is called a skill in the API. Only your own roles, in `works/skills`, can be saved or deleted.

| Call | `api.js` | Body | Answer |
|---|---|---|---|
| `GET /api/skills` | `getSkills` | | every role and its definition; `?skillset=<name>` as under that skillset |
| `GET /api/skills/errors` | `getSkillErrors` | | `{file: reason}` for your files that were skipped |
| `GET /api/skill-options` | `getSkillOptions` | | what the form offers: kinds, runnables, tools, roles, requirements, guardrails |
| `GET /api/skills/{name}/template` | `getSkillTemplate` | | `{fields, instructions}` of any role, to copy |
| `GET /api/skills/{name}/source` | `getSkillSource` | | `{fields, instructions}` of your own role |
| `POST /api/skills` | `saveSkill` | `{fields, instructions}` | `{name}` |
| `POST /api/skills/{name}/delete` | `deleteSkill` | `{}` | `{ok}` |

Errors: 400 (the role breaks a rule), 404 (no such role), 409 (it cannot be deleted), 500 (it could not be written).

## Skillsets

| Call | `api.js` | Body | Answer |
|---|---|---|---|
| `GET /api/skillsets` | `getSkillsets` | | `[{name, description, builtin, summary, error, stored_as}]` |
| `GET /api/skillset-options` | `getSkillsetOptions` | | roles (each with `group`, `marks`, `needs`, `tools`), `catalog_groups`, tools (`tool_info`: what each does, with `group` and `marks`; `tool_groups`), credentials, shared values and limits for the form |
| `GET /api/skillsets/{name}` | `getSkillset` | | the data form, plus `builtin`, `file`, `json`, `md`, `warnings`, `status` |
| `POST /api/skillsets` | `saveSkillset` | the data form | `{name, warnings, status}` |
| `POST /api/skillset-tools` | `getSkillsetTools` | the data form | `{tools}`: what its roles need; saves nothing. `save` and `preview` also take `tools: "roles"` for that list |
| `POST /api/skillset-preview` | `previewSkillset` | the data form | `{json, md, problems, warnings, status}`; saves nothing |
| `POST /api/skillset-import` | `importSkillset` | `{text}`, at most 200,000 characters | `{skillset, format, reaches, problems}`; saves nothing |
| `POST /api/skillset-draft` | `draftSkillset` | `{description}` | `{skillset, explanation, notes, problems, warnings, source, tokens}`; saves nothing |
| `POST /api/skillset-draft` with `skillset` | `draftSkillset` | `{description, skillset}` | that skillset changed as the description says: `{skillset, changes, explanation, notes, problems, warnings, source}`; saves nothing |
| `GET /api/skillsets/{name}/json`, `/md` | `skillsetFileUrl` | | the document; `?download=1` saves it |
| `GET /api/skillset-export` | `skillsetsExportUrl` | | every skillset of your own in one JSON document |
| `POST /api/skillsets/{name}/delete` | `deleteSkillset` | `{}` | `{ok}` |

The **data form** is `{name, description, text, roles, deny_roles, tools, deny_tools, credentials, max_depth, max_agents,
max_children, max_tokens, overlays, values}`. What the fields mean is in [Skillsets](../../README.md#skillsets).

A draft takes one model call: one at a time, at most 120 seconds. Its `source` is `model` or `offline`. Errors: 400, 404,
500, and for a draft 502 (it failed) and 504 (too slow).

## Setup and MCP servers

| Call | `api.js` | Body | Answer |
|---|---|---|---|
| `GET /api/setup` | `getSetup` | | `{names: [{name, secret, set, required, used_by, value}], file}` |
| `POST /api/setup` | `saveSetup` | `{values: {name: "text" or null}}` | the new listing |
| `POST /api/mcp/inspect` | `inspectMcp` | `{url, key?, header?}` | what the server offers; calls no tool, saves nothing |
| `GET /api/mcp/servers` | `getMcpServers` | | `[{name, mode, url, auth_key, read, write, tools, error}]` |
| `GET /api/mcp/servers/{name}` | `getMcpServer` | | the saved definition |
| `POST /api/mcp/servers` | `saveMcpServer` | `{server, replace}` | the saved definition |
| `POST /api/mcp/servers/{name}/delete` | `deleteMcpServer` | `{}` | `{deleted}` |

**Setup** reads and writes `.env`. A secret's `value` is never sent. `POST` checks every value before it writes any, and
`null` or `""` removes one. Errors: 400, 500.

**MCP.** `key` is `@name` of a value in `.env` whose name ends in `_mcp_key`, never the key itself. `inspect` answers
`{protocol, server, instructions, capabilities, tools, rejected, incomplete}`. A definition is
`{name, mode, url, auth_key, auth_header, protocol, server, tools}`, with `mode` `client` or `api` and each tool
`{title, description, input_schema, annotations, access}`, `access` being `""`, `read` or `write`. Errors: 400, 404,
409 (that name is saved already and `replace` is not `true`).

## For the descriptive pages

| Call | `api.js` | Answer |
|---|---|---|
| `GET /api/workers` | `getWorkers` | the worker implementations, each with its text and roles |
| `GET /api/interfaces` | `getInterfaces` | the limits, metadata keys and a sample agent card that the Interfaces page quotes |
| `GET /api/docs` | `getDocuments` | the documentation files that are there: `[{name, title, group, path}]` |
| `GET /api/docs/{name}` | `getDocument` | one of them with its Markdown as `text`; 404 for a name that is not in the list |

## Changing the API

A new endpoint is a handler and a line in `routes` in `clientapi.py`, wrapped in `local_only` (with `write=True` for a
`POST`), a function in `webui/api.js`, and a row here.
