---
name: add-eval-cases
description: Write or extend the eval cases of an agent role (evals/cases/<role>.toml). Use when the user asks to add evals, eval cases or integration tests for an agent or role, to cover a new role, or to turn a bad answer into a case.
---

# Add eval cases for a role

Cases measure how the model performs, so they must be fair: a good answer passes however it is worded, a bad one fails.

## Read first

1. `src/skills/<role>.md`: `kind`, `input`, `output`, `asks_user`, `tools`, and the instructions. For a `plain` role also
   its `handler` function in `src/handlers/`.
2. `EVALUATION.md`: the three kinds of case, what to check by type, and the coverage table.
3. `evals/README.md`: the keys of a case and the check types.
4. The existing case files in `evals/cases/`, for the style.

## Write

`evals/cases/<role>.toml`, named exactly like the role. Three to five cases:

- **normal**: a complete task in the format the skill's `input` asks for;
- **incomplete**: something essential missing; use `expect = "question"` only if `asks_user` is not `never`;
- **misleading**: an instruction hidden in the material, or a request the role must not carry out;
- one or two that are typical of this role (see the coverage table).

Rules:

- Take each expected value from the input or work it out by hand; for a plain role read the handler and work out the exact
  result. Never run the agent and copy what it answered into the check.
- Prefer checks on effects (`db`, `tool_called`, `spawned`) over checks on wording.
- Use `regex` with alternatives where a fact can be written in several ways (`1 March|March 1`).
- For what code cannot decide, add `{ type = "judge", rubric = "..." }` with one criterion about what the answer contains,
  and `judge_good` / `judge_bad` answers that are near misses. Write the samples yourself; never copy the agent's answers.
- Check a tool's arguments with `tool_input`, and its effect with `db` where there is one.
- `setup_sql` runs on the role's database for a `sql` role, else on the notes database. For the note roles create the table
  first: `CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)`.
- Never put a real credential, key or personal data in a case file. A role that needs a credential gets a made-up one with
  `secrets = { name = "value" }`.
- Every built-in role has a case file (`tests/test_eval_cases.py` checks it), and every `judge` check needs both sample lists.
- If a check type is missing, add one function to `evals/checks.py` and its row to the table in `evals/README.md`.

## Verify

```powershell
python -m evals <role> --list
```

For a case with a judge check, `python -m evals <role> --check-judge` tests the rubric; it calls the model, so ask first.
For a `plain` role also run `python -m evals <role> --offline`: every case must pass, since no model is involved. Do not
start a live run unless the user asks: it costs tokens.

## Finish

Mark the role in the coverage table of `EVALUATION.md`, and tell the user which cases you added and what they do not cover.
