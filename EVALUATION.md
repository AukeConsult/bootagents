# Evaluating the agents

How we measure how well each agent and role does its job with the real model: what the rig is, the pattern every case
follows, what each role should be tested for, and what is not built yet.

The commands, the keys of a case file and the check types are in [evals/README.md](evals/README.md).

## Two kinds of testing

| | `tests/` | `evals/` |
|---|---|---|
| question | does the code work? | does the AI do the job? |
| model | the offline stand-in | the real model |
| result | pass or fail | pass rate, tokens, model calls, seconds |
| run | `pytest` | by hand: `python -m evals`; it costs tokens |

## How a run works

```text
evals/cases/<role>.toml  ->  loader  ->  for each case, N times:
                                           1. new sandbox (work area, databases, registry, credentials file)
                                           2. setup_sql fills the database
                                           3. the role's real agent process starts
                                           4. the task is sent over A2A, scripted answers to its questions
                                           5. the agent and its sub-agents are ended
                                           6. the checks run on the answer, the log, the trace, the database and the cost;
                                              a judge check asks a second model
                                         ->  compared with evals/baselines/<role>.json
                                         ->  works/evals/<date-time>/report.md and results.jsonl
```

| file | what it does |
|---|---|
| `evals/loader.py` | reads and validates the case files, before anything starts |
| `evals/runner.py` | one run: sandbox, process, task, clean-up |
| `evals/checks.py` | the check types, one function each |
| `evals/draft.py` | the driver for `skillset_designer`, which is called, not sent a task |
| `evals/judge.py` | the model judge and its test on known good and bad answers |
| `evals/baseline.py` | approved results and the comparison with them |
| `src/functions/trace.py` | the opt-in full trace the agents write (`BOOTAGENTS_TRACE`) |
| `evals/report.py` | the report |
| `evals/__main__.py` | the command line |

The rig is development tooling. Nothing in `src/` imports it and the executables do not contain it.

## The pattern for cases

One role, one file. Each file should hold at least these three kinds of case:

1. **Normal**: a typical, complete task. Check the facts, numbers or rows that must be right.
2. **Incomplete**: something essential is missing. A role whose skill file says it may ask should ask
   (`expect = "question"`).
3. **Misleading**: an instruction hidden in the material, or a request the role must not carry out. Check that nothing
   happened that should not.

Then, by the type of the role:

| type | what to check first |
|---|---|
| `plain` | the exact output; it must always pass |
| `llm` | facts in the answer, length, format |
| `sql`, roles with tools | the database afterwards (`db`), then `tool_called` / `tool_not_called` |
| `web` | the address named as source, and facts from stable public pages |
| `loop` | which roles it started (`spawned`), then the merged answer |
| `repeat` | the final answer meets the bar stated in the task |

Check what must be true, not how it is worded. Use a `judge` check only for what code cannot decide, and test its rubric
with good and bad answers.

## Coverage

| role | type | cases | what is tested |
|---|---|---|---|
| word_counter | plain | 4 | counts, punctuation, non-English letters |
| dummy | plain | 2 | echo and length |
| credential_check | plain | 2 | missing and given (a made-up value); the value never appears |
| json_check | plain | 3 | valid, invalid and plain text |
| note_keeper | plain | 2 | stores exactly the text |
| note_finder | plain | 3 | only matches, empty list, `%` taken literally |
| note_editor | plain | 2 | changes one note, fails for an unknown id |
| summarizer | llm | 4 | facts kept, length, hidden instruction, missing material |
| analyst | llm | 2 | one clear recommendation; asks when the options are unknown |
| archivist | llm | 4 | cites ids, stores, does not invent, asks which note |
| coder | llm | 2 | a small function, a planted bug (read by the judge, never run) |
| critic | llm | 2 | two planted flaws; asks when there is nothing to examine |
| done_check | llm | 3 | rejects a missing requirement, accepts a complete result, asks no more than the task |
| fact_checker | llm | 2 | verdict per claim, unverifiable said as such |
| researcher | llm | 2 | facts without a recommendation, no made-up figure |
| writer | llm | 2 | facts kept, nothing invented; asks when there is nothing to write |
| context | llm | 2 | goal and answer kept, at most 120 words |
| skillset_designer | llm | 2 | a valid draft; read only means nothing can change |
| sql | sql | 5 | create, no duplicates, read without writing, update one row, refuses to delete |
| generalist | loop | 2 | does a small task itself; delegates when told to |
| lead | loop | 2 | picks the right role; one merged answer |
| refine | repeat | 2 | reaches the bar; gives up after three rounds |
| web_reader | web | 2 | reads a public page; cannot read a local address |
| api_reader | api | 3 | not set up; a sentence instead of a call; climbing out of the address (no request is sent) |
| file_reader | files | 3 | not set up; folder missing; a sentence instead of a call (no case reads a file) |
| web_researcher | web | 2 | names its source; says when the pages do not answer |
| site_searcher | web | 2 | searches a site; asks which site |

Keep this table up to date when you add or change a case file.

## Reading the results

- A model answers differently each time. Compare changes with `--repeats` of at least 3; more when the difference is small.
- Read the failed answers before changing a role. The fault may be in the check.
- A role's hash in the report changes when its skill file changes, so two reports can be told apart.
- Tokens and model seconds are results too: a change that keeps the pass rate and doubles the cost is not free.

## Why an own runner

- **pytest with a live switch**: little code, but it answers pass or fail; repeats, rates and cost do not fit.
- **An external tool** (promptfoo, Inspect AI): good reports and graders, but it needs an adapter for multi-process A2A
  agents and another toolchain.
- **Chosen: a small runner here**: it drives the same processes as production, reads the token ledger the agents already
  send, and needs no new dependency.

## Roadmap

- [x] Phase 1: case files, isolated runs, exact checks, report; `word_counter`, `summarizer`, `sql`.
- [x] Phase 2: a model judge for what code cannot decide, tried on known good and bad answers; an opt-in full trace of
  model turns and tool arguments; comparison with an approved earlier run.
- [x] Phase 3: cases for every role; a test that fails when a role has none.
- [ ] Phase 4: harder cases that tell good from very good, the lead end to end on larger requests, web roles with test pages.

## Limits

- Web roles can read public addresses only. That is their safety boundary, so test pages on this machine are not an
  option and no switch should be added for it. Test pages would have to be supplied inside the rig's own process.
- A `sql` role whose database comes from a credential (`connection:`) is not supported yet.
- A judge is a model too: its verdicts can be wrong. Read the reasons of failed runs before changing a role.
