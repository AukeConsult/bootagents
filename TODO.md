# TODO: new agents

Plans for agent types and roles that do not exist yet. Each follows the rules the existing ones live by (README, CLAUDE.md):
an LLM never writes the query or the request, only fills typed fields; the boundary that keeps it safe is in code, not in the
prompt; credentials go through `functions.vault` (never in a skill, task, log or model query); writes are opt-in; a new type is
an `Agent` subclass in its own module with an entry in `agents.IMPLEMENTATIONS`, `skills.KINDS` and `requirements.KINDS`.
Tick a box when it is built, tested and in the docs.

## 1. MongoDB roles (`kind: mongo`)

Same idea as the sql roles: the model never writes a query.

- [ ] `functions/mongo.py`: parse a `## Collections` section of the skill body (collection, fields with types, the key field,
  `Allow:` find / add / update / delete) and generate one typed, parameterised tool per collection and allowed operation, the way
  `sql.make_tools` does. Filters are field = value (and a few operators from a fixed list: `eq`, `lt`, `gt`, `in`, `contains`);
  never a raw filter document, never `$where`, `$function` or an aggregation pipeline from the model.
- [ ] `core/mongo_agent.py`: `MongoAgent(LLMAgent)`, `kind: mongo`, runs in its own executable (`bootagents-mongo`, because it
  needs `pymongo`; keep it out of the main build like `web` and `sql`). Entry in `Worker.agent_class`, `KIND_RUNNABLE`, the spec.
- [ ] Connection: skill field `connection` = the NAME of a credential holding the connection string
  (`mongodb://user:pass@host/db`); the string is never in a skill, log or error (`vault.scrub`). The database name comes from the
  string or a skill field; the collections are the only ones the skill lists.
- [ ] Limits in code: `max_results` per find (default 50), `max_time_ms` on every call, string length caps, `_id` handling
  (key field is explicit, as for sql), no `$`-prefixed keys or dots in field names from the model.
- [ ] Roles: a general `documents` role over a `DocumentInterface`, like the `sql` role over `SqlInterface`.
- [ ] Tests with `mongomock` (or a fake client) offline; a test that an operator injection such as `{"$ne": null}` as a value
  is stored or matched as a plain string, never interpreted; canary test that the connection string never leaks.
- [ ] Docs: README, AGENT_INTERFACES (new type), CLAUDE.md, `.dockerignore`/spec/`pyproject` extra (`[project.optional-dependencies] mongo`).

## 2. API roles: read and write (`kind: api`)

An agent that calls a REST/JSON API. The risky part is an LLM choosing URLs and bodies, so the skill describes the API and the
model only picks a described operation.

- [ ] `functions/api.py`: an `## Endpoints` section in the skill body (name, method, path template such as `/orders/{id}`,
  parameters with types, body fields with types, `Allow:` read / write). One typed tool per endpoint; the model fills fields,
  never a URL, header or method. Path parameters are URL-encoded; the base URL is a skill field.
- [ ] Reads (GET) and writes (POST/PUT/PATCH/DELETE) are separate roles, writes opt-in (`api_read`, `api_write`), like sql.
  A write tool says what it will do in its description, and the skillset can deny it.
- [ ] Reuse the web fetcher's safety (`functions/web.py` `Fetcher`): public addresses only (no loopback/private/metadata), the
  `sites` list as the allowed hosts, redirects re-checked, size/time/rate limits, `max_requests`. No robots.txt for an API the
  user owns, so that is a documented difference, not a silent one. A private/internal API needs an explicit, separate switch
  that is off by default and never available to a `*` role (all agents listen unauthenticated on 127.0.0.1).
- [ ] Auth as credentials: bearer, API key header, basic (`api_token`, `api_key`, `api_user`/`api_password`), sent only to the
  exact host the skill lists, over https, never on a redirect to another host (same rule as `auth_token`).
- [ ] Response handling: JSON only, depth/size limits, results marked untrusted like web pages; pagination as a typed
  `page`/`cursor` field; HTTP errors go back to the model as text without headers or the key.
- [ ] OpenAPI import: a `python -m skills --from-openapi spec.yaml` helper that drafts the `## Endpoints` section for a human to
  review (never trusted blindly; writes default to off).
- [ ] Tests with `httpx.MockTransport`: no URL/method/header from the model, key never in messages or logs, redirect to another
  host drops the key, write tools absent from a read role, injection in a path parameter is encoded.

## 3. More web search engines (`search:` providers)

`search: brave` is the only provider today (`web.PROVIDERS`). Make the provider list real.

- [ ] Refactor `brave_search` into a small provider interface in `functions/web.py` (build request, parse hits into
  `{title, url, snippet}`, map errors to the same messages); `PROVIDERS` maps name -> (credential, function).
- [ ] Providers, each with its own credential in `.env`: `tavily` (`tavily_api_key`), `serper` (`serper_api_key`),
  `bing` (`bing_api_key`; Bing Search API is being retired, check first), `google_cse` (`google_api_key` + `google_cx`),
  `searxng` (a self-hosted instance URL, no key; the URL is a skill field and the host is checked like `sites`),
  `duckduckgo` (no official API: instant answers only, or skip).
- [ ] `search: brave, tavily` (several providers): the role may use them in order or the model picks one by a `provider` field.
  A fallback when one is out of quota (429) or its key is missing, reported to the model, not hidden.
- [ ] Skill form: the Search select is built from `web.SEARCHES`; the credentials show up on the Skillsets page automatically.
- [ ] **A role per engine.** `web_researcher` no longer searches (its `search: brave` and the search key were removed from it; it reads
  the pages it is pointed to). Add specific search roles instead: a `brave_searcher` (`search: brave`, its `auth_token`) first, then one for each engine
  above (`tavily_searcher`, `serper_searcher`, ...), each a `web` role with its own credential, instructions and `use_when`, so a skillset can allow one
  engine and refuse another. Then let `web_researcher` be started after a search role (the planner chains them), or give it a search role as a helper.
- [ ] A `search_compare` option for the search roles: run the same query on two engines and merge/dedupe by URL.
- [ ] Tests with mock transports per provider; one test that every provider's key stays out of results, logs and the registry.

## 4. A cheaper model where it is enough (token plan, step 7)

Planning and research need the large model; a summary, a check or a simple extraction do not. Each model call of a cheap role would cost a fraction. The `llm_model` property (a skill file, a skillset role or a skillset's `values`) is built.

- [ ] Use `llm_model` for the roles where quality does not suffer: the `context` summariser (called after every milestone), `critic`, `fact_checker`, `word_counter`-style helpers. Keep the planner (`lead`, `generalist`) and the researchers on the default.
- [ ] A skillset limit or switch (`cheap_models: yes/no`) so one session can force the default model everywhere, and the token ledger records the model per role so the page can show a cost, not only a count.
- [ ] Tests offline: the field is parsed and validated (unknown model refused), `chat` is called with the role's model, an empty field uses the default.

## 5. Call a task in another bootagents installation (`kind: remote`)

One way for an installation to reach out: a role here whose work is done by a role in another installation. To the planner it is
an ordinary role (name, description, `use_when`, input, output). Today every agent listens unauthenticated on 127.0.0.1, so
this needs an inbound side with its own security, not only a client.

- [ ] Calling side: `core/remote_agent.py`, a connector (no model) with `endpoint` and a per-role `auth_token`; it sends the task
  text as an A2A message and returns the result and its attachments, marked as data from outside.
- [ ] Called side: a gateway runnable (`bootagents-gateway`), off by default and the only thing that listens beyond 127.0.0.1:
  https (its own or behind a reverse proxy), one token per calling installation, only the roles the operator lists, run under a
  skillset the operator sets as a floor.
- [ ] Nothing sent by the caller widens anything: no credentials, values or role definitions travel. Depth, agent budget, token
  limit and time limit travel and only go down (which also stops A calling B calling A).
- [ ] A question the other side asks reaches the human here (`Pause`); token counts and the service id come back and go along.
- [ ] Describing peer roles: the gateway lists what it offers, and an import step drafts local roles from it for a human to
  review. The peer's text never reaches the planner unreviewed.
- [ ] A peer on a private network (LAN, VPN) is refused by the public-address rule: allow it by a switch only the operator can
  set, never a skill, skillset or web page.
- [ ] Tests with two installations on one machine (separate work folders and registries): bad token, a role not listed, a loop,
  an oversized attachment, and the token never in logs or results. Docs: README, AGENT_INTERFACES, CLAUDE.md.

## 6. MCP: an LLM role calls tools of MCP servers

The other way for an installation to reach out. The plan is in [MCP_PLAN.md](MCP_PLAN.md).

## Other suggestions

Ordered roughly by value for the effort. Not decided: pick, cut or reorder.

- [ ] **Vector / document store (`kind: vector`)**: search notes and documents by meaning. A local store (SQLite with sqlite-vec,
  or Chroma) filled by an `index_documents` role; `search_documents` returns passages with their source. Pairs with the existing
  note roles and `archivist`. Embeddings come from a provider (credential), never a prompt.
- [ ] **File reader (`kind: files`)**: read-only access to a folder under `works/` or a folder the user lists: list, read text,
  read PDF/DOCX/CSV into text. Paths checked against the root (no `..`, no symlink escape), size limits. A separate, opt-in
  `file_writer` that can only create files in `works/outputs/`.
- [ ] **Browser agent (Playwright)** in the `bootagents-web` build, as planned in the spec: for sites that need JavaScript or a
  login page (the gap `site_searcher` reports). Needs the same fetcher rules applied to every request the page makes, and no
  access to the user's own browser profile or cookies.
- [ ] **Email / calendar (read first)**: an IMAP/Graph/Gmail reader (search, read a message as untrusted text) and a separate
  draft-only writer; sending is a human confirmation, never an agent action.
- [ ] **Code and repo reader**: a read-only `git`/GitHub role (list, search, read files, issues, PRs) through the API kind above
  with a token credential; no write role until the API write kind is built and reviewed.
- [ ] **Approval gate (`kind: gate`)**: a role that turns any write-capable tool into "ask the human first" with a typed summary
  of the exact change (the human sees rows/fields, not the model's wording). Uses the existing question path (`Pause`).
- [ ] **Scheduler / watcher**: run a task on a timer or when a page, API value or table row changes, and put the result in the
  session. Needs a persistent task store and limits (budget, tokens per day) so it cannot run away.
- [ ] **Data analysis (`kind: python`)**: run model-written Python in a sandbox for tables and charts. Highest risk of all (code
  execution); only with a real sandbox (container or WASM, no network, CPU/memory/time caps), so likely last.
- [ ] **Translation and document extraction roles** (plain LLM roles, cheap): `translator`, `extractor` (fields from text into
  JSON, checked against a schema by `json_check`), `classifier`.
- [ ] **Cost and quality tooling**: a per-skillset token budget report from the existing ledger, and an evaluation run (a fixed
  list of tasks with checks via `done_check`) so a prompt or model change can be compared.
