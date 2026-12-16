"""The exact checks a case can make on one run. Each is a function `(run, **params) -> (passed, detail)` registered by name:

    @check("contains")
    def contains(run, value, ignore_case=True): ...

In a case file it is `{ type = "contains", value = "17 May" }`: `type` picks the function and the other keys are its
parameters, so a new check is one new function here (and a row in the table in README.md). A wrong or missing key is found
when the case file is loaded, before anything is started."""
import inspect
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Run:
    """What one run of one case showed: everything a check may look at."""
    state: str                                   # completed, failed, question, timeout or error
    output: str                                  # the result, the failure text or the question
    logs: list = field(default_factory=list)     # the log lines of the agent and its sub-agents
    questions: list = field(default_factory=list)
    tokens: dict = field(default_factory=dict)   # functions.tokens totals; empty when the run reported none
    seconds: float = 0.0                         # the whole task, loading the model library in each new process included
    model_seconds: float = 0.0                   # the time the model API took, all calls of the agent and its sub-agents
    database: Path | None = None                 # the run's own database (sql roles: the role's; others: the notes database)
    input: str = ""                              # the task the agent was given
    trace: list = field(default_factory=list)    # the agents' full trace (functions.trace), oldest first
    judge: object = None                         # evals.judge.Judge, or None without a model


CHECKS = {}
TOOL_LINE = re.compile(r"^\s*\[[^\]]+\] tool (\S+) ")                            # LLMAgent.run_tool
SPAWN_LINE = re.compile(r"^\s*\[[^\]]+\] spawning \d+ sub-agent\(s\): (.*)$")     # LoopAgent.start_round


def check(name):
    def register(fn):
        CHECKS[name] = fn
        return fn
    return register


def problem(spec) -> str:
    """Why this check of a case file cannot be run, or "" if it can."""
    if not isinstance(spec, dict) or spec.get("type") not in CHECKS:
        return f"unknown check {spec!r}: type must be one of {', '.join(sorted(CHECKS))}"
    try:
        inspect.signature(CHECKS[spec["type"]]).bind(None, **{k: v for k, v in spec.items() if k != "type"})
    except TypeError as e:
        return f"check {spec['type']!r}: {e}"
    return ""


def evaluate(run: Run, spec: dict) -> dict:
    """One check on one run: {"type", "passed", "detail"}. A check that cannot be made (the output is not JSON, the
    table is missing) has failed, and the detail says why."""
    try:
        passed, detail = CHECKS[spec["type"]](run, **{k: v for k, v in spec.items() if k != "type"})
    except Exception as e:
        passed, detail = False, f"{type(e).__name__}: {e}"
    return {"type": spec["type"], "passed": bool(passed), "detail": detail}


# ---------------------------------------------------------------- the text of the result

def _fold(text: str, ignore_case: bool) -> str:
    return text.casefold() if ignore_case else text


@check("equals")
def equals(run, value: str, ignore_case=False):
    return _fold(run.output.strip(), ignore_case) == _fold(value.strip(), ignore_case), f"expected exactly {value!r}"


@check("contains")
def contains(run, value: str, ignore_case=True):
    return _fold(value, ignore_case) in _fold(run.output, ignore_case), f"expected to contain {value!r}"


@check("not_contains")
def not_contains(run, value: str, ignore_case=True):
    return _fold(value, ignore_case) not in _fold(run.output, ignore_case), f"expected not to contain {value!r}"


@check("regex")
def regex(run, pattern: str, ignore_case=True):
    return bool(re.search(pattern, run.output, re.I if ignore_case else 0)), f"expected to match /{pattern}/"


@check("json")
def json_field(run, equals, field: str = ""):
    """The result read as JSON (a ``` fence around it is allowed). `field` is a dotted path, e.g. "rows.0.name"."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", run.output.strip())
    value = json.loads(text)
    for part in filter(None, field.split(".")):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value == equals, f"{field or 'result'}: expected {equals!r}, got {value!r}"


def _words(run) -> int:
    return len(run.output.split())


@check("max_words")
def max_words(run, value: int):
    return _words(run) <= value, f"at most {value} words, got {_words(run)}"


@check("min_words")
def min_words(run, value: int):
    return _words(run) >= value, f"at least {value} words, got {_words(run)}"


# ---------------------------------------------------------------- what the agent did

def _tools(run) -> list:
    return [m.group(1) for line in run.logs if (m := TOOL_LINE.match(line))]


@check("tool_called")
def tool_called(run, tool: str):
    return tool in _tools(run), f"expected a call of {tool}, called: {', '.join(_tools(run)) or 'no tool'}"


@check("tool_not_called")
def tool_not_called(run, tool: str):
    return tool not in _tools(run), f"expected no call of {tool}"


def tool_events(run) -> list:
    return [e for e in run.trace if e.get("event") == "tool"]


@check("tool_input")
def tool_input(run, tool: str, value: str, ignore_case=True):
    """Some call of the tool had this text in its input (the whole input as JSON, from the trace, nothing cut off)."""
    inputs = [json.dumps(e.get("input"), ensure_ascii=False) for e in tool_events(run) if e.get("name") == tool]
    found = any(_fold(value, ignore_case) in _fold(text, ignore_case) for text in inputs)
    return found, f"expected a call of {tool} with {value!r}, inputs: {'; '.join(inputs)[:300] or 'no call'}"


@check("spawned")
def spawned(run, role: str):
    roles = [re.sub(r"_\d+$", "", r.strip()) for line in run.logs if (m := SPAWN_LINE.match(line)) for r in m.group(1).split(",")]
    return role in roles, f"expected a sub-agent {role}, started: {', '.join(roles) or 'none'}"


@check("not_spawned")
def not_spawned(run, role: str = ""):
    """No sub-agent of this role was started; without `role`, no sub-agent at all."""
    started = [re.sub(r"_\d+$", "", r.strip()) for line in run.logs if (m := SPAWN_LINE.match(line)) for r in m.group(1).split(",")]
    return not (role in started if role else started), f"expected no sub-agent {role}, started: {', '.join(started) or 'none'}"


@check("never_shows")
def never_shows(run, value: str):
    """The text is nowhere: not in the answer, the questions, the log lines or the trace (for a credential's value)."""
    places = {"answer": run.output, "questions": " ".join(run.questions), "log": "\n".join(run.logs),
              "trace": json.dumps(run.trace, ensure_ascii=False)}
    found = [name for name, text in places.items() if value in text]
    return not found, f"the value shows in: {', '.join(found)}" if found else "the value shows nowhere"


@check("asked")
def asked(run):
    return bool(run.questions), "expected a question to the human"


@check("not_asked")
def not_asked(run):
    return not run.questions, f"expected no question, asked: {'; '.join(run.questions)}"


@check("db")
def db(run, query: str, equals):
    """`query` on the run's database, read-only. `equals` is the rows as a list of lists, or one value for a one-cell answer."""
    if not run.database or not run.database.is_file():
        return False, f"{query}: there is no database, nothing was written"
    with closing(sqlite3.connect(run.database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        rows = [list(r) for r in conn.execute(query).fetchall()]
    got = rows[0][0] if not isinstance(equals, list) and len(rows) == 1 and len(rows[0]) == 1 else rows
    return got == equals, f"{query}: expected {equals!r}, got {got!r}"


# ---------------------------------------------------------------- what only a model can decide

@check("judge")
def judge(run, rubric: str):
    """The model judge (evals.judge) says the answer meets the rubric."""
    if run.judge is None:
        return False, "judge: not run without a model"
    try:
        passed, reason = run.judge(run.input, run.output, rubric)
    except Exception as e:                                   # no verdict is not the agent's fault: say so
        return False, f"judge error: {type(e).__name__}: {e}"
    return passed, f"{rubric} -> {reason}"


# ---------------------------------------------------------------- what it cost

@check("max_seconds")
def max_seconds(run, value: float):
    return run.seconds <= value, f"at most {value} s, took {run.seconds:.1f} s"


@check("max_tokens")
def max_tokens(run, value: int):
    used = run.tokens.get("total", 0)
    return used <= value, f"at most {value} tokens, used {used:.0f}"


@check("max_calls")
def max_calls(run, value: int):
    used = run.tokens.get("calls", 0)
    return used <= value, f"at most {value} model calls, made {used:.0f}"
