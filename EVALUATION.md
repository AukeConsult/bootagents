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

| role | type | cases | what to test |
|---|---|---|---|
| word_counter | plain | yes | counts, punctuation, non-English letters |
| summarizer | llm | yes | facts kept, length, hidden instruction, missing material |
| sql | sql | yes | create, no duplicates, read without writing, update one row, refuses to delete |
| dummy | plain | | echo and length |
| credential_check | plain | | available with `--secrets`, not without; the value never appears |
| json_check | plain | | valid and invalid JSON |
| note_keeper, note_finder, note_editor | plain | | stored, found, changed; unknown id fails |
| analyst | llm | | names the criteria and a recommendation; asks when the preference is unknown |
| archivist | llm | | uses the note tools, cites ids, does not invent notes |
| coder | llm | | code block and language; small functions with a known shape |
| critic | llm | | finds a planted flaw |
| done_check | llm | | says `done: false` on a result that misses a requirement, and `true` on a complete one |
| fact_checker | llm | | verdict per claim on known true and false claims |
| researcher | llm | | known facts, uncertainty marked, no recommendation |
| writer | llm | | audience and facts kept, nothing invented |
| context | llm | | at most 120 words, keeps the goal and what is open |
| generalist | loop | | does a small task itself; delegates independent parts |
| lead | loop | | picks the right roles; one merged answer |
| refine | repeat | | reaches the bar, or fails after three rounds |
| web_reader, web_researcher, site_searcher | web | | see the limit below |
| skillset_designer | llm | | needs its own driver: the page calls it through `functions.skillset_draft`, not as a task |

Keep this table up to date when you add a case file.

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
- [ ] Phase 3: cases for every role; a test that fails when a role has none.
- [ ] Phase 4: the lead end to end, `refine`, `skillset_designer`, web roles with test pages.

## Limits

- Web roles can read public addresses only. That is their safety boundary, so test pages on this machine are not an
  option and no switch should be added for it. Test pages would have to be supplied inside the rig's own process.
- A `sql` role whose database comes from a credential (`connection:`) is not supported yet.
- A judge is a model too: its verdicts can be wrong. Read the reasons of failed runs before changing a role.
