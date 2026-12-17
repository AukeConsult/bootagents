# MCP plan: calling MCP servers, and being one

MCP works in two directions here: an LLM role **calls tools** of other MCP servers, and bootagents **is a server** that other
MCP clients can call (step 5). Calling out is one of the two ways for an installation to reach out (the other, calling a task
in another installation, is section 5 of [TODO.md](TODO.md)). The rules at the top of TODO.md apply here too. Tick a box
when it is built, tested and in the docs.

**First version: authentication is a fixed key (`auth_key`). No OAuth.** A server we call may have a key or none; our own
server only accepts clients that send one. OAuth is under "Later".

## Calling MCP servers

**Not a new kind and not a sub-agent**: a role attaches servers and tools, its
own model proposes a call, and the call is made in that agent's process. Two modes, chosen per server:

- **client** (main case): the agent calls the server itself. External `https` servers, and servers on this
  computer or the local network (the agent makes the call, so they need not be public).
- **api**: the Claude API calls the server during the model request (MCP connector, beta). Read tools only.

Facts checked 2026-12-17: MCP spec 2026-07-28 (no sessions, no `initialize` handshake), Python SDK `mcp` 2.3.0 (v2 is a
breaking change from v1; its client can fall back to the old handshake).

Two definitions, separate on purpose:

```
works/mcp/github.json   {"mode": "client", "url": "@github_mcp_url", "auth_key": "@github_mcp_key",
                         "tools": {"get_issue": {"description": "...", "input_schema": {...}, "access": "read"}}}
a skill file            mcp.github: search_issues, get_issue
```

The key is sent as `Authorization: Bearer <key>`, or in the header an optional `auth_header` names, to that server's host only.
A server saved without a key is sent none. `api` mode can only send it as a bearer token.

Rules that hold in every step: the address, key, command and tool list are configuration, never from a task, message or model;
the model sees only the reviewed (pinned) tool text; results are marked as data from outside; a tool is `read` or `write` as a
human marked it (the server's own annotations are not trusted); result text is never cut (a limit refuses).

## Built
- [x] A page to read a server (System > MCP, `functions/mcp_client.py`, 2026-12-17): name, instructions, tools and argument
  schemas; no tool is called. It is our own `httpx` client, not the SDK: the address check, no redirects, size limit and key
  handling are in our code, and nothing new is installed. Current and older Streamable HTTP protocol; key `@..._mcp_key`.
  Tested with a mock and by hand against one public server without a key.
- [x] Saving a server from that page (`functions/mcp_definitions.py`, `works/mcp/<name>.json`): mode, address, `@name` key, header,
  pinned tool texts and the read / write mark of each tool; open, compare with a new reading, delete. The key's name is listed on
  the Setup page. A server may be saved without a key.
- [x] Step 3 builds on this client (`tools/call` added), not on the SDK, so step 0 is not needed for calling.
- [x] Checked 2026-12-17 with a real agent process and the offline model against `mcp.deepwiki.com`: the call goes out and its
  answer comes back to the model. That server refuses any call that carries a key, so servers without a key are allowed
  (the user's decision). Without one the call succeeds; a successful answer with a key has only been seen with a mock.

## Step 0: spike (before any design is final)
- [ ] `mcp` 2.3 against one real server that takes a key, and against the SDK's own test server: list and call a tool.
- [ ] Confirm we can hand the SDK our own `httpx2` client or transport (address check, no redirects, size limit, key to one
  host). `web.Fetcher` is `httpx` and synchronous, so its address check has to be moved somewhere both can use.
- [ ] The SDK's server side: Streamable HTTP with a key check we control, called by a client of the old and the new spec.
- [ ] See what the SDK adds to the three exe builds and the Linux build (pydantic, httpx2, sse-starlette, opentelemetry-api).

## Step 1: server definitions and import
- [x] `functions/mcp_definitions.py`: load and validate definitions (names `[a-z0-9_]`, no `__`), `works/mcp/*.json` for `url`
  servers.
- [ ] `mcp.json` in the project root, which no web page or agent writes, for `command` servers.
- [x] `auth_key` is `@name` only and passes `functions.refs` (never a model key). One key per server.
- [ ] Runnable `bootagents-mcp`: `import` (read the tool list, every tool starts as not offered until marked), `check` (show
  what changed on the server), `call` (try one tool by hand). No module may be named `mcp` (it is the SDK's package).

## Step 2: attach to roles
- [x] `mcp.<server>: tool, tool` as a property of `LLM` and `Loop`; `SQL`, `Web` and `Repeat` drop it. `skills.parse`,
  `properties`, `PROPERTIES.md`, a field on the Skills page.
- [x] Credentials: the server's key is a slot of every role that attaches it, fixed to the definition's `@name` (a skillset
  cannot point it at another value, or it could send any secret to that server). Loaded and handed down like other credentials.
- [x] `requirements`: unknown server or tool, a tool that is not marked, or a missing key, blocks the role with the reason.
- [x] Skillsets: tools are named `<server>__<tool>` (at most 64 characters), so `tools`/`deny_tools` work, and a role of a
  skillset narrows them with `tools`. The names are in `/api/skillset-options`.
- [x] Planner: the catalog line says which servers and tools the role reaches, no schemas.

## Step 3: client mode, read tools
- [x] `functions/mcp_tools.py`: one call as an ordinary `tools.Tool`, so validation, `vault.scope`, scrubbing, timeout,
  attachments and `trace` work as for any tool. A connection per call (the current spec has no sessions). `x-mcp-header`
  arguments are sent as headers.
- [x] `LLMAgent.tool_specs` and `run_call` offer and run them (not `extra_tools`, which subclasses replace).
- [x] `tools.validate` copes with a `type` list and `additionalProperties`; `anyOf` and nested values are left to the server.
- [x] Results: text and structured content as text; images, audio and embedded files as attachments; links shown, never fetched;
  server errors go back to the model as tool errors. Server requests for input (`input_required`) are declined.
- [x] Tests offline with an injected transport (`tests/test_mcp_tools.py`): canary key, a tool not attached, a skillset that
  denies one. A redirect and the address rules are covered by the client's own tests.
- [ ] One run with a real model against a real server that takes a key.
- [ ] An eval case for a role that uses a server.

## Step 4: write tools
- [x] Before each write the agent asks the human (`Pause`), in words made by code: server, tool and all arguments. Only an
  explicit yes runs it, once, with exactly those arguments. A role with no one to ask (`can_ask = False`) cannot write.
- [x] Checked 2026-12-17 with real processes (lead, sub-agent, a test server on this computer) and on the monitor page:
  after "no" nothing was sent, after "yes" one call was.
- [ ] Buttons for yes and no on the monitor (today the answer is typed).

## Step 5: bootagents as an MCP server
Other programs' agents call roles of this installation. Clients that can only sign in with OAuth cannot connect.
**Every MCP server we make goes in `src/mcpservers/`**, this one too; the first adds the package to `pyproject.toml` and
`bootagents.spec`.

- [ ] Each server has its own startup so it can be run and tested alone: `python -m mcpservers.<name> [--port N]`, a `Runnable`
  that needs no monitor, lead or other agent, listens on 127.0.0.1, requires its `auth_key` and prints its address.
- [x] Testing it from the MCP page: the page reads a server on 127.0.0.1 since client mode allows local addresses.

- [ ] One gateway, shared with TODO section 5: a runnable `bootagents-gateway`, off by default and the only thing that listens
  beyond 127.0.0.1, over https (its own or behind a reverse proxy). MCP (Streamable HTTP) here, A2A there; agents stay on
  loopback.
- [ ] Each role the operator lists is one MCP tool: its name, a description from `description` and `use_when`, input
  `{"task": "..."}`, and the result as text with attachments as embedded files. Nothing else is listed or callable.
- [ ] One `auth_key` per calling client, in `.env`, sent as `Authorization: Bearer`, compared in constant time. A missing or
  wrong key gets 401. Rate limit; the key is never logged or returned.
- [ ] Tasks run under a skillset the operator sets as a floor, with its depth, agent and token limits. Nothing in a request
  widens it.
- [ ] A remote caller is not the human: an exposed role has no one to ask (a question comes back as the call's error, so the
  caller can call again with the information). A role that writes is exposed only if the operator says so for that role.
- [ ] Long tasks: log lines go out as progress notifications; check how long real clients wait.
- [ ] Tests: bad and missing key, a role not listed, a question, an attachment, limits, canary key in logs and results.

## Step 6: api mode
- [ ] `llm.chat`: the beta endpoint with `mcp_servers` and a pinned `mcp_toolset` holding only the role's tools
  (`mcp-client-2026-09-15`); keep the `mcp_tool_use`, `mcp_tool_result` and `mcp_tool_listing` blocks in the history (today only
  `text` and `tool_use` are kept); log and trace each call from them.
- [ ] Refused: write tools, local or private servers, no live model (no offline stand-in). The key goes to Anthropic: say so
  where the mode is set.

## Step 7: page and generic role
- [ ] A Servers page: add a `url` server, import, mark tools. Behind `local_only`; never a command.
- [ ] `mcp_user`: a role with nothing attached, hidden from the planner until a skillset's role picks an already defined server
  (read tools only) and gives it a description and notes. Needs an eval case file and an `agents.AGENTS` entry.

## Step 8: local servers
- [ ] stdio, from `mcp.json` only, with a minimal environment holding just that server's credentials; the program is stopped
  with its agent (check on Windows, where `terminate()` runs no cleanup).

Docs at each step: README, AGENT_INTERFACES, CLAUDE.md, `.env.example`, `pyproject` and `bootagents.spec`.

## Later (not in the first version): OAuth
- [ ] Calling servers that require sign-in (many hosted ones do): protected-resource and authorization-server discovery, PKCE,
  the `resource` parameter, `iss` check. Client id: pre-registered first; a Client ID Metadata Document needs a file hosted at
  a public address; dynamic registration is deprecated.
- [ ] The human signs in from a command or the Setup page, never an agent. Decide first where refresh tokens live (today `.env`
  is the only store of values) and who refreshes, since several agent processes may use one server at once.
- [ ] OAuth for our own server, so clients that only support it can connect.
