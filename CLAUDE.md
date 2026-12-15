# bootagents

Multi-process A2A agent demo. A lead agent asks an LLM which sub-agents to start; each sub-agent is its own Python
process. If a sub-agent needs the human, the lead pauses with `INPUT_REQUIRED`, relays the question, and forwards the
answer back. See README.md for the full description.

## Layout and terminology

- `src/bootagents/` holds the **runnables**: `lead`, `worker`, `monitor`, `demo`. Each can be started as its own process
  and has a `main()` plus a console script (`bootagents-demo`, `-lead`, `-worker`, `-monitor`).
- Every runnable subclasses `functions.runnable.Runnable`: implement `run()`, override `from_argv()` if it takes CLI
  args, and expose `main = MyClass.main` at module level (that is the console-script entry point). Start one from
  another with `MyClass.popen(*args)`, which runs `python -m <its module> <args>`.
- `src/functions/` holds the shared core libraries: `runnable`, `llm`, `serve`, `registry`. Runnables import from
  here; nothing in `functions` imports from `bootagents`, and it is never started directly.
- `src/skills/` is the worker skill catalog: one `<role>.md` per sub-agent role (frontmatter: name, description,
  use_when, avoid_when, asks_user; body: the worker's instructions). `llm.plan` restricts the planner to these roles and
  `llm.work` runs each worker under its skill's instructions. Add a role by adding a file; the file name must match
  `name`, and `generalist` must stay (it is the fallback). `python -m skills` prints the catalog.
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
- The agent registry lives in the temp dir (`%TEMP%\bootagents-registry`, override with `A2A_REGISTRY`). On Windows,
  `terminate()` skips cleanup hooks, so stale entries can remain; `monitor` removes them.
- The user's API key is in `apikeys.txt` (git-ignored). Never print it, commit it, or write it to another file; pass it
  to a process through the environment only.
- Dependencies are declared in `pyproject.toml` (there is no requirements.txt). The a2a-sdk must be 1.x.
- Shell is PowerShell on Windows. Ports used: 9000 (monitor), 9300 (lead), random free ports for workers.
