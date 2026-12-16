# bootagents

Multi-process agent demo built on the A2A protocol. Every agent, from the lead down, is its own Python process and
follows the same lifecycle (see below): it gets a task, works on it while sending logs back, may start sub-agents of
its own, and returns one result to its caller. There are six types of agent: plain Python functions, LLM agents with
tools, LLM loop agents that can start sub-agents, repeat agents that redo a task until a condition is met, sql agents
that read and write the database tables their skill describes, and web agents that read web pages and search the web.

## Layout

```
pyproject.toml
src/bootagents/     the runnables (lead, worker, dummy, context, send, monitor, server, demo: each can be started as its own process)
    worker.py       The standard agent: python -m bootagents.worker <role> <port> [--depth N --budget N --parent-port P]
    web_worker.py   The same for web roles (kind: web), which run in their own executable (bootagents-web)
    ports.py        (in functions/) Ports without a port authority: bind, announce, pid check: see "Ports"
    sql_worker.py   The same for sql roles (kind: sql), which run in their own executable (bootagents-sql)
    lead.py         The root agent (prefers port 9300): a Worker that runs under the 'lead' skill
    context.py      The context agent (prefers port 9500): an LLM agent that writes the running summary of a task, after each step
    dummy.py        A dummy top-level plain agent (prefers port 9400): a PlainAgent that echoes its task, with no LLM
    send.py         bootagents-send: sends one task to a running agent and prints the result (you, from the console)
    monitor.py      The web page, http://127.0.0.1:9000: agent tree with recent log lines, and a form to send a task
    server.py       bootagents-server: starts the page and the lead and keeps running, for use from the page
    demo.py         Starts monitor + lead, sends one request, prints the log, answers questions from the terminal
src/webui/         the monitor's pages (Tasks, Agents, Skills, Interfaces) as plain static files, with a shared top menu: html, css and ES modules (no build step); served by monitor.py
src/functions/      shared libraries (imported by the runnables, never started directly)
    core/           the core classes
        runnable.py     Runnable: the base class every runnable extends. Process basics: context flags (depth,
                        budget, parent port), log buffer, start/stop child processes, parent watch (plus run, main, popen)
        agent.py        Agent(Runnable): the A2A lifecycle (intake, run, finish), plus Job, Done, Pause, Result
        plain_agent.py  PlainAgent(Agent): base class of plain agents (runs a Python function, no LLM)
        llm_agent.py    LLMAgent(Agent): base class of LLM agents (an LLM conversation with tools)
        loop_agent.py   LoopAgent(LLMAgent): base class of loop agents (can also start sub-agents)
        repeat_agent.py RepeatAgent(LoopAgent): base class of repeat agents (a worker role until a checker role says done)
        sql_agent.py    SQLAgent(LLMAgent): base class of sql agents (tools generated from the tables a skill describes)
        web_agent.py    WebAgent(LLMAgent): base class of web agents (read-only tools to read pages and search)
    web.py          The locked-down fetcher (public addresses only, site list, robots.txt), the page parser and the web tools
    sql.py          The general SQL interface (`SqlInterface`, `SQLite`) and the five typed tools built over it
    tools.py        Registry of Python functions agents can run: as a plain agent's handler or an LLM tool
    task.py         The task contract (Task, log format, caller id in message metadata) and the spawn limits
    env.py          Loads settings (API key, model, ...) from a .env file when the package is imported
    llm.py          chat(): one model turn with tools. Claude if ANTHROPIC_API_KEY is set, else offline stand-in
    serve.py        Hosts an AgentExecutor as an A2A server; client helpers (connect, consume)
    runs.py         Runs: tasks sent from the web page, with their logs, questions and results held in memory
    session.py     Session: the page's JSON session of input/log/result steps per task, saved by name in works/sessions
    registry.py     Where running agents advertise themselves (override with A2A_REGISTRY)
src/handlers/       your Python functions (examples: a SQLite notes database, a word counter), registered as tools
src/skills/         agent skill catalog: one <role>.md per agent role (see below)
SKILLS.md           the generated skills document for planning: roles, inputs, limits, planning rules
tests/
```

## The agent lifecycle

Each agent (`functions.core.agent.Agent`) works the same way, whether it is the lead or a sub-agent:

1. **Intake.** Its caller (another agent, or the human through the demo) hands it a task: the A2A task id, the
   instruction text, and, for a sub-agent, the caller's own task id in the message metadata. Its role's skill supplies
   its standing instructions.
2. **Run.** It works on the task, sending log lines back to its caller as status updates. How it works depends on its
   type (below). It may ask the human a question: the task pauses with `INPUT_REQUIRED` and resumes with the answer.
3. **Spawn.** A loop agent whose task has independent parts starts sub-agents (new processes, roles chosen from the
   skill catalog; for each role it starts the runnable that role's skill names), forwards their log lines and questions
   upward, and waits for all their results.
4. **Finish.** It sends one result back to its caller, then stops the sub-agents it started.

Log lines are forwarded verbatim up the tree, indented by depth, so the root sees the whole run, for example
`    [generalist] finished` under `  [worker2] spawning 2 sub-agent(s)`. A sub-agent's question travels up through
every parent to the human, and the answer travels back down. If a sub-agent fails, its parent fails too, and the
failure reaches the caller as a `FAILED` task.

**Limits** (in `functions/task.py`): at most 4 sub-agents per agent, a depth of 2 below the root, and 12 sub-agents
for the whole request (each agent hands a share of its budget only to children that can start agents themselves, a loop agent
or a repeat agent; a web, sql, llm or plain sub-agent takes one agent and nothing more, so the rest is left for a later round). A sub-agent whose parent stops
answering exits on its own. These process basics (context, logging, child processes, the parent watch) belong to
`Runnable`, so any runnable has them; `Agent` adds only the A2A parts (tasks, status updates, questions, results).

## The six agent types

A role's skill file says which type it is (`kind:`). `bootagents.worker` reads it and starts the matching class (sql and web
roles name their own runnable, `bootagents.sql_worker` and `bootagents.web_worker`, because they run in their own executables). Each
type is a base class in its own module under `functions/core`, all built on `Agent`, which supplies the lifecycle; a
type only implements how it works (`work()`).

| Kind | Class | What it does |
|---|---|---|
| `plain` | `PlainAgent` | **No LLM.** Runs one Python function on the task text and returns its result. The function can do anything: read or update a database and return the rows, call a service, or run arbitrary code on its input. |
| `llm` | `LLMAgent` | One LLM conversation. The model may call the tools its skill lists (each result is fed back), ask the human, and finally answers. Capped at 6 model turns. |
| `loop` | `LoopAgent` | An `LLMAgent` that can also call `spawn_subagents`. The children's results come back as the tool result and the loop continues: it can delegate again or answer. Capped at 8 turns, and by the spawn limits. |
| `repeat` | `RepeatAgent` | **No LLM of its own.** Runs a `worker` role, then a `check` role that says whether the task is done, and goes round again until it is (see below). |
| `sql` | `SQLAgent` | An `LLMAgent` whose tools read and write the SQLite tables its skill describes (see below). The model never writes SQL. Capped at 6 model turns. |
| `web` | `WebAgent` | An `LLMAgent` whose tools read web pages and, if its skill allows, search the web (see below). Read-only, public sites only. Capped at 10 model turns and at the skill's `max_requests`. |

Loop and repeat agents start sub-agents; plain and LLM agents are always leaves. `lead` and `generalist` are loop agents.

### Repeating a task until a condition is met

A `repeat` role names two other roles in its skill, and how often it may try:

```
kind: repeat
worker: writer          # does the task each round
check: done_check       # says whether it is done
max_rounds: 3           # default 3, at most 10
```

Each round the worker does the task (from round 2 an LLM worker also gets its previous result and the checker's feedback; a
plain worker always gets the task text unchanged, so it can poll something until it is ready). Then the checker is given
`{"task", "result", "round"}` as JSON text (a plain checker only the fields its handler declares) and answers
`{"done": true|false, "feedback": "..."}`, or text that starts with `DONE`. When it says done, the worker's last result is
the agent's result; after `max_rounds` rounds without it, the agent **fails** and its message says what the last result was.

The condition is whatever the checker role is: a plain function for an exact test (`json_check` is valid JSON? a status is
`ready`?) or an LLM for a judgement (`done_check`: is this good enough?). `refine` is the example: `writer` until `done_check`
approves, at most 3 rounds. The worker and checker are leaves (they cannot start sub-agents) and each costs one agent of
the budget, so a round costs two. Questions from either are relayed to the human as usual.

```powershell
python -m bootagents.worker refine 9400                       # in one terminal
bootagents-send 9400 "Write a haiku about autumn in which no word has more than 7 letters"
```

Offline, the LLM checker never says done, so `refine` runs its three rounds and fails (that is the stand-in, not a bug);
with a key, or with a plain checker such as `json_check`, it ends as soon as the check passes.

### A general SQL interface (the `sql` role)

The `sql` role is a general interface to one SQLite database. You give it an instruction in words (or a SQL statement) and it
reads, inserts and updates rows; it cannot delete rows or drop tables. The built-in role uses the ad hoc test database
`testdb.db` in the work area (`works/testdb.db`, created on first use). Its skill only names the database (`src/skills/sql.md`):

```
kind: sql
database: testdb.db      # a SQLite file name in the work area (works/), created if missing; or `connection: <credential name>`
```

A sql skill can also name `table: contacts, orders` (optional): the role then works only on those tables, every tool refuses another one and
`sql_describe` lists just them (it may still create them if they are missing); without it the role may use any table of the database.
A skill can name `connection` instead of `database`: the NAME of a credential holding `sqlite:///<file>` (see [Minimum
requirements per agent type](#minimum-requirements-per-agent-type)). A role of your own with another `database` is a second interface.

**The model never writes SQL.** It turns the instruction into calls of five typed tools and the code builds the SQL:

| tool | does |
|---|---|
| `sql_describe` | the tables with their columns, keys and row counts |
| `sql_ensure_table` | checks first whether the table exists and creates it only when it is missing; an existing table is kept as it is (missing columns are added, a column of another type is reported, nothing is dropped) |
| `sql_select` | reads rows: conditions (`=`, `!=`, `<`, `<=`, `>`, `>=`, `contains`, `is_null`, `not_null`, all must hold), a text `search`, `order_by`, `limit` (default 20, at most 100) |
| `sql_insert` | adds up to 100 rows. When the instruction names a **key** (columns that identify a row), each row is looked up first and one that already exists is not added twice: `on_exists` is `skip` (default), `update` or `error` |
| `sql_update` | changes columns of the rows a required `where` selects (at most 100 rows) |

A table must exist before rows go into it, and every change is one transaction (a batch with a bad row is rolled back whole).
Names are checked (lower case letters, digits, underscores) and quoted, every value is a bound parameter and is checked against
the column's type, and the input is validated against each tool's schema before anything runs, so an unknown field or a wrong
type is an error the model sees and can fix. There is no tool that takes SQL, and none that deletes. A skillset that denies
`sql_insert` and `sql_update` makes the role read only. Only SQLite is supported. To try it offline, a task can call a tool:
`bootagents-send sql 'Make the table [use: sql_ensure_table {"table": "notes", "columns": [{"name": "text", "type": "text"}]}]'`.
In code, `functions.sql.SQLite(path)` is the same interface without a model (`SqlInterface` is the abstract class).

A runnable can be an agent of a given type directly, without the `Worker` factory: `bootagents.lead` is a loop agent,
and `bootagents.dummy` is a plain agent (`Dummy(PlainAgent)`) that you can start on its own and send a task to:

```powershell
bootagents-dummy                  # role 'dummy' on port 9400; echoes any task it is sent (handlers.dummy:dummy_echo)
```

Copy `dummy.py`, its skill `src/skills/dummy.md` and `src/handlers/dummy.py` as the starting point for a standalone
plain agent of your own.

### Ports

No agent has a port chosen for it and nothing hands ports out, so two agents can never be given the same one and a taken
port never stops anything. An agent asks the operating system for its port at the moment it starts listening and keeps
that socket open (`functions/ports.py`): the port is its own from then on, with no gap in which someone else can take it.

- The standard numbers (page 9000, lead 9300, dummy 9400, context 9500) are only the port an agent *prefers*. They are in
  `.env` as `BOOTAGENTS_MONITOR_PORT`, `BOOTAGENTS_LEAD_PORT`, `BOOTAGENTS_DUMMY_PORT` and `BOOTAGENTS_CONTEXT_PORT`, and
  the web and sql executables have 9600 (`BOOTAGENTS_WEB_PORT`) and 9700 (`BOOTAGENTS_SQL_PORT`) for a role started by
  hand without a port (`bootagents-web web_reader`); change
  one there (or in the environment) to move that agent, and restart. A value that is not a port number is ignored. If it is taken
  (a second server, another program) the agent takes any free port instead and logs `port 9300 is busy; listening on 51234
  instead`. Sub-agents ask for no particular port at all.
- A parent learns a child's real port from the child: it starts it with `--announce <file>`, the child writes its port there
  as soon as it is listening, and the parent waits for that file (and notices at once if the child died instead).
  `bootagents-server` and `bootagents-demo` do the same with the page, lead and context agent, and print the real address.
- Everyone else finds agents through the registry (`%TEMP%\bootagents-registry`, one `<port>.json` per agent, written by the
  agent itself with its pid): the page lists it, and `bootagents-send` accepts a **role** instead of a port
  (`bootagents-send lead "task"`). An entry whose process no longer exists is removed by whoever reads it next.
- Two separate stacks on one machine share the registry unless you give each its own `A2A_REGISTRY`; the page would
  otherwise list both.

### Tokens

Every model call is counted and every answer says what its task cost. The count rides with the answer (artifact metadata, or the
failure message for a failed task) as `{"input", "output", "total", "calls", "by_role": {role: {...}}, "estimated"}`:

- An LLM agent adds up the calls of its own conversation. A loop or repeat agent adds what each sub-agent reported, which
  already includes that sub-agent's own sub-agents, so the final result of a task carries the cost of the whole tree, with
  `by_role` saying who spent what. A plain agent reports zero calls. A failed task reports what it spent before it failed.
- Live, the numbers are the API's own (input includes prompt-cache writes and reads, which are billed). Offline, the stand-in
  has no tokenizer: it counts about four characters a token and marks the total `"estimated": true`; the mark survives every
  merge, so a total that includes an estimate says so.
- The page shows the line under each result, the session's `result` step keeps it in a `tokens` field (in the saved JSON too), the
  Markdown export has a `### Tokens` section, and `bootagents-send` and `bootagents-demo` print it after the answer.
- Not counted: the context agent's summaries (they are separate tasks, written by the page) and the question to the human.

#### Spending fewer tokens

Input is most of the bill: every step of an agent's tool loop sends the system prompt, the tools and the whole conversation again.
Four things keep that down (`TODO.md` section 4 has the next one, a cheaper model for simple roles):

- **Where it went.** Every live model call writes one log line: `model call: in 4,210, 3,800 cached, out 120, 2.1 s (input by part, about:
  system 3,800, tools 900, history 100, tool results 1,500)`. The parts are estimates (four characters a token); the totals are the API's,
  and the seconds are how long the API took to answer.
- **Prompt cache.** The system prompt and the end of the conversation carry a cache mark (`llm.cached_view`), so a later step pays a tenth
  for what it repeats and full price only for what was added. The ledger keeps `cache_read` and `cache_write` (both are part of `input`),
  and the line under a result says how much was read from the cache. The cache expires after a few minutes without a call. Switch it off
  with `BOOTAGENTS_PROMPT_CACHE=0` in `.env`.
- **Old tool results shrink, but rarely.** `functions.history.shrink` keeps the newest three tool results whole; an older one over 1,200
  characters (a web page, a table) becomes its first 500 characters plus a note of how much was dropped, and the model can call the tool
  again. It only happens when at least 40,000 characters would go (a history that has grown very long), all at once: changing text the
  cache has stored makes everything after it be written again, so shrinking at every step defeated the cache (the first live run showed
  it: almost nothing read from the cache). Until then the cache pays a tenth for the old results. The answers of sub-agents, the human's
  answers and errors are never shrunk.
- **Sub-agent results are capped.** What a sub-agent returns to the lead goes into the lead's conversation up to 4,000 characters each,
  then a note says how much was left out (`loop_agent.MAX_CHILD_RESULT`). The sub-agent's own result is not changed anywhere else.

### Reading web pages and searching the web

A `web` role reads web pages (text, links, tables) and, if its skill names a search provider, searches the web. The agent
only reads; it cannot log in, submit forms or run JavaScript. `web_reader` (reads pages at given addresses) and
`web_researcher` (reads the pages it is pointed to, follows links and compares sources) are the examples; no built-in role searches the
web yet (a role per search engine is on `TODO.md`), but any role of yours may name `search: brave`. The role says what it may do:

```
kind: web
runnable: bootagents.web_worker:WebWorker   # web roles run in their own executable (see "Standalone exe")
sites: docs.python.org, example.com         # the sites it may read, subdomains included; `*` is any public site
search: brave                               # optional: the search provider (needs the BRAVE_API_KEY credential)
max_requests: 10                            # most web requests (searches and page reads) one task may make; 1 to 50
```

The tools are `web_fetch` (title, text in pieces, links), `web_tables` and, with `search`, `web_search` (title, address and
snippet of the best hits). The model can only name those, with typed fields, never an arbitrary request. What a page says is
untrusted text from the internet: every result carries a reminder to the model, the skill bodies tell it to ignore
instructions found there, and the agent has no tool that changes anything, so a hostile page can mislead an answer but cannot
act. Rules that are in the code, not left to the model (`functions/web.py`):

- **Only public addresses.** Every agent here listens on `127.0.0.1` without a password, so a web agent that could be sent to
  `http://127.0.0.1:9000/api/...` (or a router, or `169.254.169.254`) would be a way to drive the other agents from a web
  page. A host is refused unless every address it resolves to is a public internet address (loopback, private, link-local,
  multicast and IPv4-mapped forms are all refused), and the check is repeated for every redirect. There is no setting that
  turns it off. Known limit: a host that changes its DNS answer between our lookup and the connection (DNS rebinding) is
  not caught; pin `sites` to domains you trust if that matters.
- **The `sites` list**, checked on every request and redirect. `*` means any public site, which is fine for reading but
  lets a prompt-injected page steer the agent to read anywhere; list the domains when the task allows.
- **robots.txt** is read once per site and obeyed (for the `bootagents` agent name, else `*`). A site whose robots.txt cannot
  be read (a server error) is not read at all; a missing one allows everything.
- **Limits**: https and http only, no user name or password in an address, 10 s per request, 2 MB per page, 5 redirects, one
  request per second to the same host, and `max_requests` per task (the page that would exceed it comes back to the model
  as an error telling it to answer with what it has). No cookies are kept between requests.
- **Search privacy.** A `web_search` query goes to the search provider, so the skill tells the model not to put anything private
  in it. The key is a credential (`BRAVE_API_KEY` in `secrets.env`, see Credentials) read only inside the tool.

**Searching one site (`search: site`).** `site_searcher` finds information on a single website by using that site's own
search, which is what to use when the answer is on a known site (documentation, a shop, a wiki, a knowledge base). Its task
starts with the site's address (`https://docs.example.com`) followed by what to find. Instead of the tools above it has
`site_find_search` (opens a page and lists the search forms it finds: the field to fill, what the form sends besides, an
example address), `site_search` (finds the best search form, fills the field with the query like a browser would and returns
the result page with its links) and `site_read` (reads a result or any other page of that site). The form is found without
JavaScript: a `GET` form with a search-like text field (`type=search`, a field named `q`/`s`/`query`..., a label that says
search, `role=search`), else the site's OpenSearch description (`<link rel="search">`). A `POST` form is never submitted
(a search that changes something is not a search), and a search box that only works through JavaScript is reported rather
than guessed; the role then tries a likely address (`/search?q=...`) with `site_read`. All its requests stay on the site's
domain (the site named in the task and its subdomains, `www.` ignored) and go through the same fetcher as above (public
addresses, robots.txt, limits). The address is taken from the task text, which is fixed when the task arrives, so a page cannot
change it.

An **optional bearer key** for a site that wants one: the credential `site_bearer_token`, sent as `Authorization: Bearer ...`.
It is sent only to the exact host the task names, only over https, and only by a role whose `sites` list **names that site**:
a role with `sites: *` (the built-in `site_searcher`) never sends it, because a poisoned task or page could otherwise name any
site and collect the key. So to use a key: in **Skills** make a role with *Copy from* `site_searcher`, put the site in *Sites*
(`docs.example.com`), and give the value as `site_bearer_token` in `secrets.env` or in a skillset (see Credentials and
Skillsets). The role then shows the credential, the key is never in a task, a log or a model query, and a `401`/`403` answer
tells the model what is missing. One value is used for every site such a role lists.

Respect the sites you read: the pacing and robots.txt are the floor, not permission to scrape what a site's terms forbid.

### Writing a plain agent or a tool

Put a function in `src/handlers/` and register it. The same registration serves both uses:

```python
from functions.tools import tool

@tool("note_add", "Store a new note in the database and return it.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def note_add(text):
    ...          # read or update your database, process the input, call a service; return a string or JSON-able data
```

- **As a plain agent:** add `src/skills/note_keeper.md` with `kind: plain` and `handler: handlers.notes:note_add`. The
  task text is passed to the function: a JSON object is used as its arguments, otherwise the text goes into its single
  required string field. A function with several required fields needs a JSON task, such as `{"id": 3, "text": "..."}`.
- **As an LLM tool:** list its name in an LLM skill, for example `tools: note_add, note_search`.

Inputs are checked against the schema before the function runs, calls time out after 30 seconds, and only registered
functions can be run, so a model can name a tool but never arbitrary code. The examples in `src/handlers/` are
placeholders over a small SQLite file (`BOOTAGENTS_DB`, default in the temp folder). They are one specific,
parameterised operation each, so a caller can never run arbitrary SQL; copy that style for your own data.

### Credentials

An agent that needs a password, token or key to reach a resource gets it as a **credential**: a name (`github_token`) and a
value. The value never goes into a model query, a task, a log line, the session or the agent registry; only the name does,
and only code inside a tool reads the value.

1. **Put the value in `secrets.env`** (copy `secrets.env.example`; the file is git-ignored; `BOOTAGENTS_SECRETS` names
   another file). One `NAME=value` per line, the name in capitals: `GITHUB_TOKEN=ghp_...`. It is not loaded into the
   environment, so child processes do not inherit it.
2. **Declare the name** where it is used: on the tool, `@tool("repo_list", "...", credentials=["github_token"])`, and
   read it inside the function with `vault.get("github_token")` (from `functions import vault`). It works only inside a
   tool that declared the name, and only while the tool runs. A skill may also list `credentials: github_token, db_main`;
   a loop agent that hands credentials to its own sub-agents lists them there.
3. **That is all.** A top-level agent reads from `secrets.env` only the names its role declares. When an agent starts a
   sub-agent it hands it the credentials that role declares, and only those the parent itself holds, so a child can never
   get more than its parent. The values go through the child's stdin (not its command line, not its environment, not a
   message). The root loop agent (`lead`) holds every credential any role it may start declares and gives each
   sub-agent only its own. The planner sees the names in `SKILLS.md` and is told never to write a secret into a task.

As well as keeping values out of prompts, every value an agent holds is replaced by `[secret:name]` in tool results, errors,
log lines, answers and results before they leave the tool or the agent, so a value a tool returns by mistake still does not
reach the model, the caller or the session. This catches the value as it is (and JSON-escaped), not a transformed copy, so
a tool must not return a secret at all, and you must not type one into an answer to an agent's question. A missing
credential is an error that names it; it is never asked of you through the model. The page shows each agent's credential
names (not values). Try the plumbing with the `credential_check` role: put `DEMO_TOKEN=anything` in `secrets.env`, restart
the server, and send it a task; it reports whether the value arrived and a short fingerprint of it.

**Where a value can come from.** In this order, the first one found wins: the **skillset** the task runs under (see
[Secrets in a skillset](#secrets-in-a-skillset)), then `secrets.env`, then the environment (`BRAVE_API_KEY` in `.env` or the
shell, the weakest: every child process inherits it, so the Skillsets page marks such a value). A top-level agent reads
`secrets.env` and the environment when it starts; the skillset's values are read for each task.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### Standalone exe (PyInstaller)

To run on a machine without Python, build the one-folder exes:

```powershell
pip install -e ".[build]"
pyinstaller bootagents.spec --noconfirm          # -> dist\bootagents\bootagents.exe, dist\bootagents-web\..., dist\bootagents-sql\...
dist\bootagents\bootagents.exe server            # or: demo "request", send 9300 "task", worker <role> <port>, ...
```

There are three builds, side by side in `dist\`: `bootagents` (the lead, the page and every plain, llm, loop and repeat role),
`bootagents-web` (the web roles) and `bootagents-sql` (the sql roles). The web agents will carry a browser (Playwright), which
is far bigger than everything else together, and the sql agents are only needed where there are databases, so the main
build contains neither agent class. A role picks its build through the `runnable` of its skill (`bootagents.web_worker:WebWorker`,
`bootagents.sql_worker:SQLWorker`); when the main exe (or any agent in it) starts such a role it runs
`..\bootagents-web\bootagents-web.exe -m bootagents.web_worker <role> <port> ...`, and that exe reads `.env`, `secrets.env`
and `works/` from the main folder (`BOOTAGENTS_HOME`, set for it). Keep the three folders side by side; a missing one is an
error that names it, and everything else keeps working. You can also start one directly: `dist\bootagents-web\bootagents-web.exe web
web_reader 9401`. From source nothing changes: every runnable is a module started with `python -m`.

`bootagents.exe <command>` is every console script in one: `server`, `demo`, `monitor`, `lead`, `worker`, `dummy`,
`context`, `send` (and `web` and `sql`, which belong to the other two exes). Agents start each other by running the exe again with `-m <module>` (what `python -m` does when not
frozen), so the whole tree comes from the one folder. Copy the whole folder, not just the exe. `.env`, `secrets.env` and
the `works/` folder are looked for next to the exe (or in the current directory for `.env`). It is a one-folder build on
purpose: a one-file exe would unpack itself once per agent process, and on Windows `terminate()` would end only its
unpacking stub. Rebuild after changing code, skills or handlers; `bootagents.spec` collects the `bootagents`, `functions`,
`handlers` and `skills` packages whole because roles and handlers are found by name at run time.

#### Linux

PyInstaller builds for the system it runs on, so the Linux package has to be built on Linux. `packaging/linux/` does that in a
Debian container, so it works from your Windows machine too (Docker Desktop must be running):

```powershell
packaging\linux\build.ps1                        # -> dist-linux\bootagents-linux-x86_64.tar.gz
packaging\linux\build.ps1 -Platform linux/arm64  # a package for ARM (Raspberry Pi, Graviton), built under emulation: slow
```

```sh
packaging/linux/build.sh [linux/arm64]           # the same from a Linux or macOS shell
```

The build installs the project, runs `pyinstaller bootagents.spec` (the same spec as on Windows), packs the three folders into one
`tar.gz` (a tar keeps the executable bit, which a copy to a Windows folder would lose), then unpacks that archive on a clean
Debian image with no Python and runs `packaging/linux/smoke.sh`: it starts the server, fetches every page and API, sends a task
through the lead and two sub-agents, and starts the web and sql executables. If any of that fails, the build fails and there is
no archive. The container build never sees `.env`, `secrets.env`, `apikeys.txt` or `works/` (`.dockerignore`).

On the Linux machine:

```sh
tar -xzf bootagents-linux-x86_64.tar.gz        # three folders: bootagents, bootagents-web, bootagents-sql
./bootagents/bootagents server                 # the page address is printed; or: send lead "task", demo "request", ...
```

Everything above for the exe applies, without `.exe` (`bootagents-web/bootagents-web` is started next to `bootagents/`). Keep the
three folders side by side, and put `.env`, `secrets.env` and `works/` in `bootagents/`. The package needs a glibc at least as new
as the build image's (2.36: Debian 12, Ubuntu 22.04 or newer); it carries its own Python and libraries, nothing else is installed.
`PYTHON=3.12 packaging/linux/build.sh` (or `-Python 3.12`) picks the Python the package is built with. Without Docker, on a Linux
machine with Python 3.10+: `pip install ".[build]" && pyinstaller bootagents.spec --noconfirm`.

## Run

There are three ways to give the agents a task: the web page, a one-shot console demo, and a console client.

### Settings

The basic settings can live in a `.env` file instead of being set in every terminal. Copy `.env.example` to `.env` and
fill it in (`.env` is git-ignored):

```
ANTHROPIC_API_KEY=your key
ANTHROPIC_MODEL=claude-sonnet-5-5
BOOTAGENTS_SERVICE_ID=shop-7
```

Every runnable reads it when it starts, from the current directory or else the project root. A variable already set in
the terminal wins over the file, and a blank value in the file is skipped. Without a key the agents use the offline
stand-in. The file can also set `BOOTAGENTS_WORKS` (where the page's session is saved, see [The session](#the-session)),
`A2A_REGISTRY` and `BOOTAGENTS_DB`. Set `BOOTAGENTS_ENV` to use a file elsewhere. Changes
apply to agents started afterwards, so restart the server after editing it.

**`BOOTAGENTS_WEB_CONTACT`** (optional) is what the web roles tell the sites they read about who runs them: a page address or an email, no
brackets, at most 120 characters. Some sites, Wikipedia for one, answer `403 Please respect our robot policy` to a client that gives no
contact (checked: the same request with a contact in the User-Agent is answered with the page). Nothing is sent unless you set it, and
it is only ever sent as part of the User-Agent of web requests. A site that asks the visitor to prove they are not a robot (Michelin
Guide, Visit Oslo, anything behind a "Just a moment..." page) cannot be read by these roles at all, and they do not try to get round it.

**`BOOTAGENTS_SERVICE_ID`** names the service this stack runs for (letters, digits and `. _ : @ / -`, at most 64
characters; anything else is ignored). It follows a task through every message between the agents: the task going down
(also to each sub-agent, and the human's answers), and the log lines, questions, result and failure coming back all carry
it in their metadata. A task is handled under the id of the message that brought it, else the id of the agent's own
environment, so one agent can serve callers of several services and each gets its own id back. The page's session
stores it under a top-level `settings` tag (see [The session](#the-session)).

### From the web page

```powershell
bootagents-server
```

While you are changing the code, start it with `--reload`: it watches the `.py` and `.md` files under `src/` (`bootagents`, `functions`,
`handlers`, `skills`) and, a moment after you save, stops everything it started and starts it again on the same ports. A start that fails
(a syntax error, say) or a process that dies is reported and the server starts again on the next save. A running task is lost on a restart
(the session file keeps what had happened). Changes to the page itself (`src/webui`) need no restart, only a reload of the browser tab, and
your own skills (`works/skills`) are picked up without one. It is for development, not for the packaged exe.

```powershell
bootagents-server --reload
```

By default the agents use the offline stand-in. To use real Claude, put the key and model in a `.env` file (see
[Settings](#settings)). This starts the page, the lead agent and the context agent and keeps running (Ctrl+C stops
everything it started). Open http://127.0.0.1:9000, then:

1. Pick an agent in the list (the lead by default; any other top-level agent you start, such as `bootagents-dummy` or
   `bootagents-worker <role> <port>`, appears there too). The line beside the list shows the input it takes and the
   output it returns.
2. Write the task and press **Send**.
3. The task appears in the **Session** section as one card, newest first: the input you sent, the log of the run (the
   agent's log lines stream in as it works, sub-agents included) and, when it ends, the result or the reason it failed.
   If an agent asks a question, it is in the log with an answer box (press Enter or **Answer**), and your answer is
   logged too. Between the input and the log the card shows the task's **context**: a short summary of where it stands,
   rewritten after each step (see below).

A banner at the top of the page says which mode the agents you can send to are in: yellow "OFFLINE stand-in" (they reply
with canned text, because `ANTHROPIC_API_KEY` was not set when they started) or green "LIVE Claude" with the model.

Below that is the agent tree, with each agent's status and recent log lines.

#### The session

The session is JSON with a `settings` tag (what it was made under: `service_id`, the `BOOTAGENTS_SERVICE_ID` of the
stack, or `null`, and the `skillset`: a snapshot of the rules, see [Skillsets](#skillsets)) and an array of steps. Every task adds an input, a log and a result step that share one
`task_id`, so a task is always a group, plus a `context` step for each step that was summarized:

```json
{"name": "Weekly review", "settings": {"service_id": "shop-7", "skillset": {"name": "default", "policy": {"...": "..."}, "user_skills": {}}}, "steps": [
  {"type": "input",  "task_id": "059b546b497a", "role": "critic", "at": 1765800000.1, "text": "suggest which database to pick"},
  {"type": "log",    "task_id": "059b546b497a", "role": "critic", "lines": [
      {"at": 1765800000.4, "kind": "log",      "text": "[critic] started task d16afed6: ..."},
      {"at": 1765800001.0, "kind": "question", "text": "Any constraints or preferences ...?"},
      {"at": 1765800009.2, "kind": "answer",   "text": "it must be free"}]},
  {"type": "context", "task_id": "059b546b497a", "role": "context", "at": 1765800009.9, "after": "answer",
   "text": "Goal: suggest which database to pick. Latest: the human answered: it must be free"},
  {"type": "result", "task_id": "059b546b497a", "role": "critic", "at": 1765800011.5, "ok": true, "secs": 11.4,
   "text": "...", "agent_task_id": "d16afed6..."}
]}
```

The input and an empty log are added when you press Send, log lines, questions and answers are appended as the run goes
on, and the result is added when it ends (a failure is a result with `"ok": false` and the reason as its text). The array
is in time order, so tasks that run at the same time are mixed: group by `task_id`. `task_id` is the page's id for the
task; `agent_task_id` is the id the agent gave it.

**Context.** After each step of a task, that is when it is sent, when the agent asks a question, when you answer and
when the run ends, the page asks the **context agent** (`bootagents-context`, port 9500, started by `bootagents-server`)
for a summary and adds it as a `context` step; `after` says which step it follows (`input`, `question`, `answer` or
`result`). The agent is given the goal (your task), the context it wrote last, the log lines since then and what just
happened, so each summary updates the one before. With Claude it is a real summary of under 120 words; offline it is the
goal plus the latest event. Summaries are written in the background, one at a time per task, so they can arrive a moment
after the step (even after the result). If the context agent is not running no summaries are added and nothing else
changes; the page says whether it is. The context agent never asks you a question.

**Follow-up tasks.** Everything in the session is one conversation. When you send a task, the agent is also told what
came before: the newest context summary and the last five completed tasks with their results (long results are cut, the
oldest are dropped first). So after "list five cities", the task "give it as CSV" arrives with the list. This reaches
agents that use Claude (the lead, workers); plain agents and the offline stand-in work from the task text only, and the
session still shows just what you typed. A lead's sub-agents get only the task the lead writes for them. **new session**
starts a new conversation with nothing before it. Under the task box, **send with context** turns this off for one
task (untick it and the agent gets the task alone), and **earlier tasks** is how many completed tasks go along, 0 to 20 (default 5;
0 sends only the summary). Both are remembered in the browser. The same two options are `context` and `history` in the body of
`POST /api/tasks`.

The session has a name and is saved as `<name>.json` in the `sessions` folder of the **work area**, after every change. The
work area is the folder in `BOOTAGENTS_WORKS` (in `.env`; a relative path is from the project root; default `works`), so
by default `works/sessions/<name>.json`; the folder is created when the first task is saved. (The sql roles' databases
are in the work area itself, `works/`.) A new server starts a new session named from the time (`session-2026-12-15-153045`).
Change the name in the box above the cards (the saved file is renamed; a name that is already saved is refused), and
**new session** starts an empty one while the saved one stays in `works/sessions` (a task still running when you press it
finishes into the old session). Names are letters, digits, spaces, `.`, `-` and `_`, up to 80 characters. **.md** and
**.json** download the session (the Markdown quotes every entry, so an agent's text cannot break its structure).
The page shows where the file is saved. Saved sessions are not loaded again, so after a restart they stay as files.

The run state (the answer box, the agent tree) lives in memory in the monitor process and is gone when the server stops,
and only the last 20 runs are kept; the saved session is what stays.

The page can make agents do work, so it only serves itself: requests must be addressed to `127.0.0.1:9000` or
`localhost:9000`, a request from another web site's page is refused, and a task can only be sent to a running
top-level agent, never to a sub-agent or an arbitrary port.

### From the console

```powershell
bootagents-demo "Compare SQLite, Postgres and DuckDB, and suggest which to pick."
```

`bootagents-demo` starts the monitor and the lead, sends one request, prints the log and the answer, and stops them
again. The individual runnables can also be started with `bootagents-lead`, `bootagents-dummy`, `bootagents-monitor` and
`bootagents-worker <role> <port>`, and a task sent to a running one with `bootagents-send` (below).

Without an API key the demo uses an offline stand-in. To see nested sub-agents offline, put a delegation marker in the
request; any loop agent will start one generalist per part, and `role -> task` picks a catalog role, including plain
agents that need no LLM at all:

```powershell
bootagents-demo "Review the draft and then polish it [delegate: check facts | check tone]"
bootagents-demo "Review the notes and then record one [delegate: note_keeper -> call the dentist | word_counter -> One two three. Four five!]"
```

An LLM agent can be made to call a tool offline with `[use: tool_name {"json": "args"}]` in its task.

### Talking to a single agent

`bootagents-send` sends one task to an agent that is already running and prints its result, so you can try any agent on
its own. Start the agent in one terminal and send to its port from another:

```powershell
bootagents-dummy                                   # terminal 1: the dummy agent, port 9400
```

```powershell
bootagents-send 9400 "hello from the console"      # terminal 2
```

```powershell
bootagents-worker note_keeper 9500                 # any role, on a port you choose (terminal 1)
bootagents-send 9500 "call the dentist"            # terminal 2
bootagents-send 9500 -q "buy milk"                 # -q hides the agent's log lines
"some text" | bootagents-send 9400                 # the task can come from stdin
bootagents-send http://127.0.0.1:9400 "hi"         # or give a full URL
```

The agent's log lines go to stderr and only the result goes to stdout, so the output can be piped. If the agent asks a
question, it is shown and your answer is read from the terminal. The exit code is 0 when the task completed, 1 when it
failed and 2 when no agent is answering on that port. A plain agent needs its exact input format (see `SKILLS.md`),
for example `bootagents-send 9500 '{"id": 1, "text": "new text"}'` for `note_editor`.

## Agent skill catalog

`src/skills/` describes the general function of each role. A loop agent sees the catalog (what each role does, its
kind, **which runnable it starts**, when to use it, when to avoid it) and may only pick roles from it, so its
suggestions for which sub-agents to run stay within what exists. The planner is told which roles are plain Python
functions with no LLM, so it can use them for data work. Each LLM agent then runs under its own skill file's
instructions.

Every skill names the code to run for its role in `runnable: module.path:Class`, for example
`bootagents.worker:Worker` (the standard agent, which then builds a plain, LLM or loop agent from the role's `kind`),
`bootagents.lead:Lead` or `bootagents.dummy:Dummy`. When a loop agent spawns a role it resolves that class
(`LoopAgent.runnable_for`) and starts it as `python -m <module> <role> <port> ...`, so a role can be backed by any
runnable that takes the standard arguments. Unknown roles fall back to `generalist`, and so to its runnable.

Current roles:
- **llm:** researcher, analyst, critic, summarizer, writer, coder, fact_checker, archivist (uses the notes tools)
- **plain:** word_counter, note_finder, note_keeper, note_editor, and `dummy` (a placeholder that echoes its task; it
  runs its own runnable, `bootagents.dummy`)
- **loop:** generalist (the fallback for unknown roles), and `lead` (the root agent; `spawnable: no`, so it is never
  offered as a sub-agent)

To add a role, drop a new `<name>.md` into `src/skills/`: frontmatter with `name` (same as the file name),
`description`, `use_when`, `avoid_when`, `asks_user` (one of three fixed texts: `never`, `only if essential information is
missing`, `only if it is unclear which item is meant`), `runnable`, `input` and `output`, plus optionally `kind`,
`handler` (plain agents), `tools` (llm and loop agents) and `worker`, `check` and `max_rounds` (repeat agents), then the
agent's instructions as the body.

`input` and `output` say what format the role takes and returns, for example `output: a JSON object {"words",
"sentences", "longest_word"}.` The planner reads them to write the right task and to know how to use the result. A plain
agent's exact input format is also derived from its handler's schema and shown beside `input`, and an LLM agent is told
its `output` format in its own prompt so its answer follows it. A test runs each plain skill's handler and checks that
every field it returns is named in `output`.
### Minimum requirements per agent type

Each kind of agent has a minimum a skill must say (`functions/requirements.py`, one table per kind), and the form on the Skills
page marks it:

| kind | a skill of this kind must also have |
|---|---|
| all | `name`, `description`, `use_when`, `avoid_when`, `asks_user`, `runnable`, `input`, `output`, and instructions |
| plain | `handler`: a function registered with `@tool` (and no `tools`) |
| llm, loop | nothing more (`tools` and `credentials` are optional; the tools must exist) |
| repeat | `worker` and `check`: roles that exist and are not repeat roles |
| web | `sites` (`*` or domains); `search` and `max_requests` are optional |
| sql | exactly one of `database` (a SQLite file in the work area) or `connection` (see below) |

A skill that lacks them is refused with **all** the missing pieces in one message. A `sql` skill does not carry a connection
string, which has a password in it: `connection: orders_db` names a credential, and the string `sqlite:///orders.sqlite` (a relative
file is in the work area) is the value of `orders_db` in `secrets.env`. Only SQLite is supported for now; any other scheme is
refused, without echoing the value.

What an agent needs where it runs is checked again when it starts. A problem is an **error** if the role cannot do its job (a
sql role without its connection credential, a handler that does not import, a repeat role whose worker is gone) or a
**warning** if one call will fail (the brave key of a web search). An agent with an error shows *not ready* with the reason on the
Agents page (`ready` and `problems` in its registry entry) and refuses tasks with that reason. A loop agent does not offer such
roles to the planner (it is told they cannot be used and why) and refuses to start them. A skillset can also starve a role: when it
refuses the credential a role cannot work without, the role is unusable under it, and the Skillsets page says so when you save
(and which tools it takes from the roles it allows).

### Skills of your own

Besides the skills in `src/skills/`, the catalog takes roles you add yourself, as files in `works/skills/<name>.md` (the same
format; the **Skills** page has a form that writes them, and a file dropped into the folder is used within a second, no restart).
A skill of yours cannot bring code, so it can only combine what exists: its `runnable` is one a built-in role uses, a plain
skill's `handler` and a skill's `tools` are functions already registered with `@tool` in `src/handlers/`, a `web` or `sql` skill
runs in the executable of its kind, and the name must be lowercase letters, digits and `_`, not a built-in role's (a file cannot
replace `lead` or `researcher`) and not ending in `_` and a number. A file that breaks a rule is skipped and listed, with the
reason, at the top of the Skills page, and never stops an agent from starting. `SKILLS.md` stays about the built-in roles.

### Skillsets

A **skillset** is a document that follows a session and says which roles, tools and credentials its agents may use, and some limits.
It only narrows what the catalog offers; it grants nothing. It is stored as a **JSON file** in `works/skillsets/<name>.json` (the
**Skillsets** page writes them; the built-in `default` allows everything and cannot be changed) and can be shown and exchanged in two
forms, JSON and Markdown (below). Files in the older form, `works/skillsets/<name>.md`, are still read (the list marks them) and are
replaced by a `.json` file the next time they are saved. The **Markdown** form, which is also what you can write by hand and import:

```
---
name: readonly-research
description: Reads and researches, never writes.
roles: researcher, critic, generalist
deny_roles: coder
deny_tools: note_add, note_edit
credentials: none
max_depth: 1
max_agents: 6
max_children: 3
max_tokens: 50000
---
Research only. Cite a source for every claim.
```

`roles`, `tools` and `credentials` say what is allowed (`*` or no line: everything the catalog has; `none`: nothing), the `deny_`
lists refuse even what is allowed. `max_depth` is the levels of sub-agents below the root (0: none), `max_agents` the sub-agents
for the whole request, `max_children` the sub-agents of one spawn call and `max_tokens` what one agent may spend, its sub-agents
counted as they report. The text after the frontmatter is added to the planner's prompt. A line is `key: value`, there are no comments.

A session has one skillset, chosen with the select beside "new session" (or `POST /api/session/new {"skillset": ...}`) and
changeable only until its first task. The session keeps a **snapshot** of the rules (`settings.skillset`), so editing or deleting
the file later never changes a session that already ran. The rules are enforced, not suggested, in four places:

1. **What the planner sees:** the `spawn_subagents` tool only offers the allowed roles, the prompt lists only those, and the
   skillset's text is added to it.
2. **Spawning:** a request for a role that is not allowed is refused (an unknown role name, which would fall back to
   `generalist`, counts as that role), and `max_depth`, `max_children` and `max_agents` cap the tree.
3. **Every agent checks for itself:** the rules travel with each task in the `skillset` message metadata and on to every
   sub-agent's task, and the agent that receives them refuses a role they do not allow (messages are not authenticated on
   127.0.0.1, so a sender is not trusted to have checked). Roles that never run as sub-agents (`lead`, `context`) are entry
   points you pick yourself and are not governed by the roles lists.
4. **Tools, credentials and tokens:** a tool that is not allowed is neither offered to the model nor run if the model names it, a
   credential that is not allowed is not handed down, and an agent stops before a model call once it has used `max_tokens`.

A skillset that does not parse fails the task; it never means "everything". To apply one to the whole stack, set
`BOOTAGENTS_SKILLSET` in `.env` (new sessions start under it and every agent applies it besides the task's own: what both allow).

#### The Skillsets pages: suggest, edit, run, saved list

The pages are grouped in four menu sections (Work, Skillsets, Roles, System) with the pages of a section as tabs. **Skillsets** (`/skillsets`) is the
clean working page: *1. Suggest* (draft from a description), *2. Edit* (`?name=<skillset>` opens a saved one) and *3. Use*, a link to the **Tasks** page
with the skillset picked. The Tasks page has the session on top (its id, the skillset it stores, **new session**), the send form, the live status of
the agents and the tasks; **Sessions** (`/sessions`) lists the saved sessions to open and go on in (refused while a task of the current session
is running). Clicking a role name in a log line or the agent list shows that role's rules; "view session" shows the session as Markdown or JSON, to copy or download. The monitor goes on in the session that was last open (with its skillset) when it is restarted; **Saved skillsets** (`/saved-skillsets`) lists the skillsets there are, with a filter, links to edit or run each and the downloads;
**Run** (`/run?id=<task id>`, without an id the newest run of the session) is where a run opens: live log, an agent's question to answer,
the result and its tokens, and the session's `.md`/`.json`.

- **Three views of one skillset.** The editor has tabs: the **Form**, the **JSON** document (what is stored: `format`, `name`,
  `description`, the `roles`/`tools`/`credentials` lists with `null` for "everything", the `deny_` lists, the limits and `text`) and the
  **Markdown** document (the frontmatter form above). The JSON and Markdown views show what a save would write, rendered by the
  server from the form; edit one, press **Apply to form** (the server reads it, nothing is saved) and review it, **Undo my edits**,
  **Copy** or **Download**. **Save** is held back while a view has edits that were not applied.
- **Downloads.** Every skillset in the list has a `JSON` and a `.md` link (`GET /api/skillsets/<name>/json` and `/md`, with
  `?download=1` for a file), and **Download all (JSON)** gives `{"format": 1, "skillsets": [...]}` (`GET /api/skillset-export`).
- **Import.** **Import a file...** reads a JSON or a Markdown document into the form (`POST /api/skillset-import`); nothing is saved
  until you press Save.
- **No view, download, export or import ever has a secret value**: they have the credential *names* (`secret_names` in JSON, `secret.<name>: (hidden)` in
  Markdown), and a value in an imported file is not loaded (type it again in the form). Only the stored file holds values.
- **Draft from a description.** Describe what sessions are for ("a read-only research assistant that looks things up on the web and
  summarizes, and never changes any data") and **Suggest a skillset** asks the `skillset_designer` role (`POST /api/skillset-draft`).
  It is given the whole catalog (every role with what it is for, whether it can **change data**, its tools, credentials and the sites
  it reads), the tools, credentials and limits, and proposes the few roles the purpose needs (least privilege: no role that can change
  data unless asked, no credential no allowed role uses), the limits, rules for the planner and an explanation. What it answers is
  cleaned (names that do not exist are dropped and said so, numbers are clamped, the name is made a free one) and checked like a
  hand-made file; the page puts it in the form, unsaved, with what it can change and what to check. The description and the catalog of
  roles go to the model, never a secret value; without an API key a rule-based stand-in drafts from the words of the description.

#### Roles in a skillset

A skillset can **define roles of its own**: complete skills (any kind) kept inside its file, for sessions that run under it, with no
file in `works/skills/` first. On the Skillsets page tick a role in "Roles that may run" and press its **embed** button: the role is
copied into the skillset under a new name (`custom_<role>`; a role cannot take the name of another, and the original is no longer ticked),
and the copy is edited right there in "Roles in this skillset" (name, description, kind, input and output, tools, database, sites,
instructions, ...). In the JSON file they are `"skills": [{"fields": {...}, "instructions": "..."}]`; in the Markdown form each is a
`=== skill ===` line followed by an ordinary skill document, after the planner text. A role a skillset defines is **allowed by it**
(the `roles:` list narrows the other roles; `deny_roles` still refuses it), is spawnable by the planner like any role, and is not
a top-level target of the Tasks form (those are running processes).

They are checked like the files of `works/skills/` and bring no code: only a runnable some built-in role uses, registered tools and
handlers, a name no other role has (not a built-in, not one of your skills, not ending in `_<digits>`), at most 10 roles of at most 8,000
characters of instructions. A repeat role's worker and checker may be catalog roles or roles of the same skillset. A skillset whose
roles are not valid cannot be saved, and a task under one that no longer defines a role it names fails instead of running without it.

**Definitions never travel in a message** (messages on 127.0.0.1 are unauthenticated: a sender could otherwise invent a role with
`sites: *`). A task carries the policy with `embedded_names` only; the top-level agent reads the definitions from the skillset's file at
intake and holds them for that task (`skills.use_embedded`, a per-task view like the vault's), and each sub-agent is handed, by its
parent, only the ones it can need (its own; a loop role gets all of them) as one more line on its stdin (`--skills-stdin`, after the credentials) before it builds its agent. A session's snapshot keeps a
hash of each role, so a later edit shows. A role can only use credentials a catalog role already declares (the root holds those).

#### Secrets in a skillset

A skillset can hold the values of the credentials its roles need, so one document says what a session may use *and* gives it the
keys. The Skillsets page shows, for every credential that a role the skillset lets run uses, a masked input (what it is used by,
whether it is required, and whether `secrets.env` or the environment already has one). In the file each is a line
`secret.<credential name>: <value>` in the Markdown form, or `"secrets": {"brave_api_key": "..."}` in the JSON file, next to the
`credentials` list that says what is handed down. The values are in that file only (`works/skillsets/`, git-ignored, and owner-only on Linux), so anyone who can read
the folder can read them: they are as safe as `secrets.env`, not safer.

Everything that travels has them stripped. The session snapshot, the message metadata, the registry, the logs, the session download
and every answer of the page carry the credential **names** (`secret_names`) and never a value, and the page never gets a value
back (a blank field keeps what is stored; the remove tick deletes it). A message cannot carry one either: the skillset data form
has no field for it. The values reach the agents through the credential system above, not through a message: a **top-level** agent
that receives a task under a skillset with secret names reads the values from the skillset file itself, the way it reads
`secrets.env`, keeps only the ones its role declares and the skillset's `credentials:` list allows, and holds them **for that
task only** (they shadow the other sources and are gone when the task ends, so tasks never see each other's). Its sub-agents are
handed their own through the existing hand-down (`vault.grant`, the child's stdin), exactly as for `secrets.env`; a sub-agent never
reads the file. The file is read again for every task, so a changed value applies to the next task without a restart.

Saving says what happened, without ever showing a value: the secrets added, changed and removed, the ones stored but unused (no
allowed role needs them, or the skillset does not hand them down) and, for every credential the roles need, where its value comes
from or what a missing one costs ("`brave_searcher`: a tool that needs it will fail"). Like every endpoint of the page, saving
works only from the page itself (`local_only`).

### Agent interfaces

[AGENT_INTERFACES.md](AGENT_INTERFACES.md) documents how to talk to any agent (the A2A messages, states, results and
registry entry), how an agent process is started, what the plain, LLM, loop, repeat, sql and web types each do and need, and how to write a
new agent or reuse this code in another project.

### The skills document

[SKILLS.md](SKILLS.md) is the overall skills document, written for a planning LLM (or a person) to read and use to plan
a task. It explains how the six kinds of agent run, the spawn limits, rules for planning, a quick-pick table of every
role with the input it needs and the output it returns, and a section per role (what it does, runnable, input, output,
tools, use/avoid/asks). It is generated from the skill files, including each plain agent's exact input format from its
handler's schema, so it cannot drift:

```powershell
python -m skills                      # print it
python -m skills --write SKILLS.md    # refresh the checked-in copy after changing a skill
```

A test fails while `SKILLS.md` is out of date. Give it to any LLM as planning context; the loop agents' own prompt uses
the compact version of the same catalog.

## Test

```powershell
pytest
```

These check the code, offline. How well the AI does each role's job is measured by the eval rig, run by hand with the real
model (`python -m evals`): see [EVALUATION.md](EVALUATION.md) for the plan and [evals/README.md](evals/README.md) for the commands.
