# bootagents

Multi-process A2A agent demo. Every agent (the lead and all sub-agents) is its own Python process running the same
lifecycle: intake a task, run it while logging to its caller, optionally spawn sub-agents and wait for them, then finish
with one result. See README.md for the full description.

## Layout and terminology

- `src/bootagents/` holds the **runnables**: `lead`, `worker`, `monitor`, `demo`. Each can be started as its own process
  and has a `main()` plus a console script (`bootagents-demo`, `-lead`, `-worker`, `-monitor`).
- `functions.agent.Agent` implements the agent lifecycle (`execute` -> `drive` -> `spawn`/`run_child` -> `finish`). `Worker`
  is the one concrete agent (it only says its sub-agents are Workers); `Lead` is a `Worker` with default role `lead` and
  port 9300. Do not add agent logic to those two; change `Agent`. Roles differ only by skill file.
- `functions.task` holds the `Task` contract and the limits (`MAX_DEPTH`, `MAX_CHILDREN`, `MAX_AGENTS`). The caller's task
  id travels in message metadata (`with_parent`/`parent_id_of`); process context (role, depth, budget, parent port)
  travels on the command line.
- Every runnable subclasses `functions.runnable.Runnable`: implement `run()`, override `from_argv()` if it takes CLI
  args, and expose `main = MyClass.main` at module level (that is the console-script entry point). Start one from
  another with `MyClass.popen(*args)`, which runs `python -m <its module> <args>`.
- `src/functions/` holds the shared core libraries: `agent`, `task`, `runnable`, `llm`, `serve`, `registry`. Runnables
  import from here; nothing in `functions` imports from `bootagents`, and it is never started directly.
- `src/skills/` is the skill catalog: one `<role>.md` per agent role (frontmatter: name, description, use_when,
  avoid_when, asks_user, optional `spawnable: no`; body: the agent's instructions). `llm.step` offers an agent only the
  spawnable roles and runs it under its own skill's instructions. Add a role by adding a file; the file name must
  match `name`, and `generalist` must stay (it is the fallback). `lead` is root-only. `python -m skills` prints it.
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
- Offline stand-in rules (see `llm.py` docstring): the lead splits on "and"/commas/`;`; any other agent allowed to spawn
  does so for a `[delegate: a | b]` marker in its task. Tests and demos use this to exercise nesting without an API key.
- On Windows a connection to a closed local port takes ~2s to fail, so never retry-loop on connects without also checking
  the process is alive (`wait_for_card` does). A failing agent reports `up.failed(...)` and does not re-raise.
- Inside a `python -m pkg.mod` process a class's `__module__` is `__main__`; `Runnable.popen` resolves the real name so
  agents can start agents. Run runnables with `-m`, never as plain scripts.
- The agent registry lives in the temp dir (`%TEMP%\bootagents-registry`, override with `A2A_REGISTRY`). On Windows,
  `terminate()` skips cleanup hooks, so stale entries can remain; `monitor` removes them.
- The user's API key is in `apikeys.txt` (git-ignored). Never print it, commit it, or write it to another file; pass it
  to a process through the environment only.
- Dependencies are declared in `pyproject.toml` (there is no requirements.txt). The a2a-sdk must be 1.x.
- Shell is PowerShell on Windows. Ports used: 9000 (monitor), 9300 (lead), random free ports for workers.
