# Directed synthesis: an example on this repository

When an AI builds faster than you can read, you lose the overview, and reading harder does not bring it back. This folder
shows one way to get control back, on this repository, as it was at commit `f00b65d` (18 December 2026).

**Open [`example-2026-12-19.html`](example-2026-12-19.html) in a browser.** It is one self-contained page, no server needed.

## The idea

Directed synthesis is one of the six pillars of the Skill-Driven Development method. It has two tool roles and one human job:

1. **Validate with a tool other than the one that wrote it.** Scripts, a CI log, a fresh session or another model check the
   facts: what the docs claim, what the code does, what the tests pin. They do not share the author's picture of the system.
2. **Visualise what exists.** One overview, a few pages and not sixty, that shows the functionality as built.
3. **You compare it with the picture in your head, and decide.** Where they differ, either the system or the picture is wrong,
   and only you know which. That decision is the control.

The roles are tool-agnostic. A script can validate; a fresh Claude Code session can too. If your policy restricts what you may
upload, use what it allows. This is one practitioner's practice, self-reported and not measured here.

## What the example shows

Everything was produced from the repository and its CI logs; nothing in the repository was changed to make it.

| What | How it was checked | Result at `f00b65d` |
|---|---|---|
| The limits the README gives (4 sub-agents per agent, depth 2, 12 per request) | README lines 49, 354, 556 against `properties.py` lines 99-101 | consistent |
| `default` is described as "allows everything" | README line 1487 and the docstring at `skillset.py:28`, against `CORE_ROLES` and `builtin()` | the code makes `default` three roles (lead, generalist, writer) |
| The README's first example (researcher and critic) | `default.allows_role()` called for both | both refused by `default` |
| `SLOW_EVOLVING.md` | `git grep` for every mention | named four times (the skillsets page and `skillset.py`), the file is not in the repository |
| The `full` skillset | the nine Markdown documents and the skillsets page | the skillsets page and one line of `src/client/API.md`; not in the README or the other documents |
| A test that pins what `default` contains | tests that call `builtin()` | the one that exists asserts the opposite (`test_skillsets.py:35`) |
| Roles with eval cases / with an approved baseline | `evals/cases`, `evals/baselines` against the catalog | 27 of 28 (`bing_search` has none) / 3 of 28 |
| CI on that commit | the "tests" run, all four jobs | 27 tests fail; the run before it passed |

The 27 failures fall in three groups: 21 that still believe `default` allows everything (14 in the monitor tests, 6 in the
skillset tests, 1 in the session list), 3 about the new `bing_search` role, and 3 about a new `group` property and an
"asks the user" text. The page says which groups were traced and which are inferred from the assertion messages.

The point is the shape, not the blame. The commit may well be one step in the middle of a restructuring (the small `default`
is "slow evolving" in the code). It changed the system in one place and the picture of it lives in many: a docstring, the
README, its first example, 21 tests and a plan file that is not in the repository. Twenty-seven separate failures are hard to
hold in your head; three groups are not.

## How it was made

The role data comes from the catalog code itself, run from the repository root:

```bash
PYTHONPATH=src:. python - <<'EOF'
import pathlib, re
import skills
from functions import skillset as ss

catalog = skills.builtin()
cases = {p.stem: len(re.findall(r"^\[\[case\]\]", p.read_text(), re.M)) for p in pathlib.Path("evals/cases").glob("*.toml")}
baselines = {p.stem for p in pathlib.Path("evals/baselines").glob("*.json")}
default = ss.builtin()[ss.DEFAULT]
spawnable = set(skills.spawnable_names())

print(len(catalog), "roles;", len(ss.CORE_ROLES), "in CORE_ROLES (plus the lead, which is the entry point)")
print("not in default but spawnable:", len(spawnable - ss.CORE_ROLES))
print("without eval cases:", sorted(set(catalog) - set(cases)))
print("with a baseline:", sorted(baselines))
print("default allows researcher / critic:", default.allows_role("researcher"), default.allows_role("critic"))
EOF
```

At `f00b65d` it prints 28 roles, 2 in `CORE_ROLES`, 21 spawnable outside `default`, `bing_search` without cases, baselines for
`sql`, `summarizer` and `word_counter`, and `False False` for researcher and critic. The documentation claims were found with
`git grep`, the CI result with `gh run view` on the run for the commit, and the monitor failure by running one test:

```bash
PYTHONPATH=src:. python -m pytest tests/test_monitor.py -k a_task_sent_from_the_page_runs_on_a_real_agent
# fails with: assert 403 == 201. The route answers 403 at src/client/clientapi.py:474:
# "the session's skillset 'default' does not allow the <role> agent"
```

## What to do with it

Compare it with your picture. Four questions the page ends with:

1. Is `default` meant to be exactly these three roles right now? If yes, write that sentence down first, and make the first test
   one that pins it. Then each step adds a role *and* its eval cases to that set.
2. The monitor and the demos use `dummy`, `word_counter` and others. Should they run under `full` explicitly, or under a small
   test skillset that lists them?
3. Which spawnable role outside `default` is the next step, and what must be true, in cases you already have, before it joins?
4. Where should the picture live so it cannot drift? This page was generated; the same generation could run in CI and fail
   when the README and the code disagree.

## Limits

It is a static read plus a few test runs. The real model was not run. Counts come from the catalog code and the files, and the
quoted line numbers are at `f00b65d`; they move as the code does, so treat the page as a snapshot and not as documentation.
Where a failure group is inferred and not traced, the page says so. Nothing here is a verdict.

## Not in this change

No generator script and no CI check. They would be the next step if the example turns out to be useful, and they are one more
thing to review, so they are left until it is wanted.
