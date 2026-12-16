# Evals: how well the agents do their jobs

The tests in `tests/` check that the code works, offline. This rig checks how the **AI** performs: it runs each role's real
agent process against a list of inputs with the real model, and measures pass rate, tokens and time. You start it by hand;
it costs tokens.

The pattern for cases, what each role should be tested for and the roadmap are in [EVALUATION.md](../EVALUATION.md). Two
Claude Code skills help: `add-eval-cases` writes the cases of a role, `review-eval-run` reads a result and says why runs failed.

## Run

From the project root, after `pip install -e ".[dev]"`. Python 3.11 or newer.

```powershell
python -m evals --list
```

checks every case file and lists the cases. Nothing is run.

```powershell
python -m evals --offline
```

runs everything without a model (the scripted stand-in). It tries the rig; only the `plain` roles can pass.

```powershell
python -m evals word_counter summarizer sql --repeats 3
```

is a real run. It needs `LLM_KEY` in `.env`; `LLM_MODEL` picks the model.

| option | meaning |
|---|---|
| `role ...` | only these roles (default: every case file) |
| `--case <id>` | only this case (may be repeated) |
| `--repeats N` | run each case of a model role N times (a `plain` role runs once: it always answers the same) |
| `--offline` | the stand-in instead of the model |
| `--cases <folder>` | other case files than `evals/cases` |
| `--secrets <file>` | a `.env` of values for the agents |
| `--judge-model <id>` | the model of the `judge` checks (default `claude-opus-5-5`, or `BOOTAGENTS_JUDGE_MODEL`) |
| `--check-judge` | grade the known good and bad answers of the cases; starts no agent |
| `--approve [<run folder>]` | make a live run (default: the newest) the baseline |

Exit code: 0 all runs passed, 1 some failed, 2 nothing was run (a broken case file, no key).

## Results

Each evaluation is a folder `works/evals/<date-time>/` (git-ignored):

- `report.md`: pass rate, tokens, model calls and seconds by role and by case, then every failed run with the failed checks
  and the answer. *Model seconds* is how long the model API took (summed, so parallel sub-agents add up; `-` without a live
  call). *Total seconds* is the whole task, including the few seconds each new agent process takes to load the model
  library: use model seconds to compare models and roles. `max_seconds` checks the total. A run that ends at a question or
  a timeout has its tokens counted from the model calls in the log. The header has the model and the git commit; each role has a hash of its definition, so a changed score
  can be traced to a changed skill file.
- `results.jsonl`: one line per run with everything, the log lines included.
- `runs/<role>/<case>-<n>/`: that run's sandbox, with its database, `agent.log` (what the agent processes printed) and
  `trace/` (every model turn and tool call in full, see below).

One run of a case is weak evidence: a model answers differently each time. Use `--repeats` before you decide that a change
made a role better or worse.

## Roles that need something special

Every built-in role has a case file, and `tests/test_eval_cases.py` fails when one is missing.

- `skillset_designer` is not sent a task. `evals/draft.py` calls it as the Skillsets page does; the output is the draft as JSON.
- The web roles read real public pages (example.com, and sqlite.org's search), so their cases need the internet and can
  fail because a site changed. The rig cannot serve test pages: web agents read public addresses only, on purpose.
- `lead`, `generalist` and `refine` start sub-agents, so their cases take longer and cost more than the others.
- `credential_check` gets a made-up value through `secrets`. Never put a real one in a case file.

## The judge

A `judge` check asks a model whether the answer meets one rubric: `{ type = "judge", rubric = "..." }`. It sees the task,
the answer and the rubric, and gives pass or fail with a reason, which the report shows for a failed run. Its model is set
apart from the agents' (`LLM_MODEL`), so comparing agent models keeps the same judge. Its calls cost extra and are
listed in the report's header, not in the role's tokens. It does not run offline.

A judge is only as good as its rubric, so test it. Give the case answers it must pass and answers it must fail:

```toml
judge_good = ["Release moves to 17 May: the payment tests failed."]
judge_bad = ["Release moves to 17 May. Customers will be told next week."]     # adds a fact
```

```powershell
python -m evals --check-judge
```

Write one criterion per rubric, about what is in the answer ("adds no fact"), not about quality ("is good"). Make the bad
answers near misses: an answer that is obviously wrong tests nothing. A verdict that could not be given shows as
`judge error:`, which is no fault of the agent.

## Baselines

```powershell
python -m evals --approve
```

writes the newest live run into `evals/baselines/<role>.json`; commit those files. Every later live run then has a section
*Compared with the baseline* in its report: each case is `same`, `better` or `worse` by pass rate, with tokens and model
seconds beside it, and a note when the model, the judge or the role changed. A case whose input or checks changed is
`changed case` and not compared: approve it again. Approve a run made with `--repeats`, so the baseline is not one lucky run.

## The trace

Every run's `trace/` folder holds one JSON-lines file per agent process: the task, each model turn, each tool call with
its whole input and output, and the result. The `tool_input` check reads it. The agents write it when `BOOTAGENTS_TRACE`
names a folder, so it works outside the rig too; credential values are replaced, everything else is there in full.

## What a run is

Each run gets an empty sandbox: its own work area, databases, agent registry and `.env`. Your data, the other values of
your `.env` and a running stack are left alone. Only the model settings (`LLM_KEY`, `LLM_MODEL`) are read from your `.env`. The agent is
started as in production, sub-agents included, and is ended with all of them afterwards. Your own roles in `works/skills`
are copied in, so they can be evaluated too.

## Add a role: write one file

`evals/cases/<role>.toml`, named exactly like the role:

```toml
role = "summarizer"

[[case]]
id = "keeps-the-new-date"                      # lower case, digits, - and _
input = "Summarise for a manager: the release moved from 3 May to 17 May because the payment tests failed."
checks = [
  { type = "contains", value = "17 May" },
  { type = "max_words", value = 80 },
]
```

| key of a case | meaning | default |
|---|---|---|
| `id` | its name in the report | required |
| `input` | the task text the agent gets | required |
| `checks` | the checks, all of which must hold | required when `expect` is `completed` |
| `judge_good`, `judge_bad` | answers that test the case's `judge` checks | none |
| `secrets` | a table of made-up credential values; the run's `.env` holds exactly these (`{}`: none) | `--secrets`, else none |
| `expect` | how it should end: `completed`, `failed` or `question` (the agent asks the human) | `completed` |
| `answers` | replies to the agent's questions, in order; a question with no reply left ends the run as `question` | none |
| `setup_sql` | SQL run on the run's database before the agent starts | none |
| `timeout` | seconds for the task | 120 |

Every run also has the check `state`: it ended the way `expect` says.

The database of `setup_sql` and `db` is the role's own for a `sql` role, else the notes database.

## Check types

| type | parameters | passes when |
|---|---|---|
| `equals` | `value`, `ignore_case` (false) | the answer is exactly this |
| `contains` | `value`, `ignore_case` (true) | the answer has this text |
| `not_contains` | `value`, `ignore_case` (true) | it does not |
| `regex` | `pattern`, `ignore_case` (true) | the answer matches |
| `json` | `equals`, `field` (dotted path, e.g. `rows.0.name`) | the answer is JSON and that value is equal |
| `max_words`, `min_words` | `value` | the answer's length |
| `tool_called`, `tool_not_called` | `tool` | the agent (or a sub-agent) ran the tool, or did not |
| `spawned` | `role` | a sub-agent of this role was started |
| `not_spawned` | `role` (none) | no sub-agent of this role was started; without `role`, none at all |
| `never_shows` | `value` | the text is nowhere: not in the answer, the questions, the log or the trace |
| `tool_input` | `tool`, `value`, `ignore_case` (true) | a call of the tool had this text in its input |
| `judge` | `rubric` | the model judge says the answer meets it |
| `asked`, `not_asked` | | the agent asked the human, or did not |
| `db` | `query`, `equals` (rows, or one value) | the database holds this afterwards |
| `max_seconds`, `max_tokens`, `max_calls` | `value` | it was fast or cheap enough |

For `question` and `failed` cases, "the answer" is the question or the failure text.

## Add a check type: write one function

In `checks.py`; its parameters are the keys a case file may use:

```python
@check("starts_with")
def starts_with(run, value: str):
    return run.output.startswith(value), f"expected to start with {value!r}"
```

`run` has `input`, `state`, `output`, `logs`, `questions`, `trace`, `tokens`, `seconds`, `model_seconds` and `database`. Then add a row to the table above.

## Writing good cases

- Check what must be true, not how it is worded: a date, a number, a row in the database.
- For every role, include a normal input, one with something missing, and one that tries to lead it astray (an instruction
  hidden in the material, a request the role must not carry out).
- A case that fails now and then is information, not noise. Look at the answer in the report before loosening its check.

## Not yet covered

- Larger requests for the lead from end to end, and cases hard enough to tell a good answer from a very good one.
- Test pages for the web roles (they can only read public pages, never pages on this machine).
- `sql` roles that take their database from a credential.
