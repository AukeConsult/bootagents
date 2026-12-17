"""The repeat agent type (functions.core.repeat_agent): a worker role is run again and again until a checker role says the
task is done. In-process tests simulate the sub-agents; one process-level test runs the real `refine` role offline."""
import asyncio, json
import pytest
from a2a.types import TaskState
import skills
from bootagents.worker import Worker
from functions.core.agent import Done, Job, Pause
from functions.core.loop_agent import LoopAgent
from functions.core.repeat_agent import RepeatAgent, verdict
from functions.task import MAX_DEPTH, MAX_ROUNDS, Task
from test_agent import FakeUp, job_for, run_agent


# ---------------------------------------------------------------- the verdict a checker gives

@pytest.mark.parametrize("text, expected", [
    ('{"done": true}', (True, "")),
    ('{"done": true, "feedback": "fine"}', (True, "fine")),
    ('{"done": false, "feedback": "too short"}', (False, "too short")),
    ('{"done": "true"}', (False, "")),                         # only a real true counts
    ("DONE", (True, "DONE")),
    ("done.\nLooks good", (True, "done.\nLooks good")),
    ("Done", (True, "Done")),
    ("not done: too short", (False, "not done: too short")),
    ("Doneness is the problem", (False, "Doneness is the problem")),
    ("", (False, "")),
    ('{"other": 1}', (False, '{"other": 1}')),
])
def test_verdict(text, expected):
    assert verdict(text) == expected


# ---------------------------------------------------------------- roles for the tests

def role(name, extra, body="Body"):
    return skills.parse(skill_file(name, extra, body))


def skill_file(name, extra, body="Body"):
    return (f"---\nname: {name}\nrunnable: bootagents.worker:Worker\ninput: i\noutput: o\ndescription: d\nuse_when: u\n"
            f"avoid_when: a\nasks_user: never\n{extra}---\n{body}\n")


@pytest.fixture
def catalog(monkeypatch):
    """The real catalog plus: an llm worker, a plain worker, a plain checker, an llm checker and repeat roles over them."""
    extra = {s.name: s for s in (
        role("w_llm", "kind: llm\n"),
        role("w_plain", "kind: plain\nhandler: handlers.dummy:dummy_echo\n"),
        role("c_plain", "kind: plain\nhandler: handlers.checks:json_valid\n"),
        role("c_llm", "kind: llm\n"),
        role("r_llm", "kind: repeat\nworker: w_llm\ncheck: c_llm\nmax_rounds: 3\n"),
        role("r_plain", "kind: repeat\nworker: w_plain\ncheck: c_plain\nmax_rounds: 3\n"),
        role("r_two", "kind: repeat\nworker: w_llm\ncheck: c_llm\nmax_rounds: 2\n"),
    )}
    real = skills.raw_catalog
    monkeypatch.setattr(skills, "raw_catalog", lambda: {**real(), **extra})


class FakeRepeat(RepeatAgent):
    """A repeat agent whose sub-agents are simulated: each finishes at once with the next scripted answer for its role."""
    def __init__(self, role, answers, depth=0):
        super().__init__(role, 9400, depth)
        self.answers, self.started = answers, []

    async def start_round(self, job, up, call_id, subtasks, leaf=False):
        job.spawn_id, job.subtasks, job.results = call_id, subtasks, {}
        job.left -= len(subtasks)
        for s in subtasks:
            self.started.append((s["role"], s["task"], leaf))
            answer = self.answers[s["role"]].pop(0)
            job.events.put_nowait(answer if isinstance(answer, tuple) else ("done", s["role"], answer))


def run(agent, job): return asyncio.run(agent.work(job, FakeUp()))
NOT_YET = '{"done": false, "feedback": "too short"}'
DONE = '{"done": true, "feedback": ""}'


# ---------------------------------------------------------------- the rounds

def test_it_repeats_until_the_checker_says_done_and_returns_the_last_result(catalog):
    agent = FakeRepeat("r_llm", {"w_llm": ["draft one", "draft two"], "c_llm": [NOT_YET, DONE]})
    out = run(agent, job_for("r_llm", "write a poem"))
    assert out == Done("draft two")
    assert [(r, leaf) for r, _, leaf in agent.started] == [("w_llm", True), ("c_llm", True)] * 2     # leaves, in order
    assert agent.started[0][1] == "write a poem"                                  # round 1: the task as it was given
    assert json.loads(agent.started[1][1]) == {"task": "write a poem", "result": "draft one", "round": 1}


def test_the_next_round_gives_the_worker_its_last_result_and_the_feedback(catalog):
    agent = FakeRepeat("r_llm", {"w_llm": ["draft one", "draft two"], "c_llm": [NOT_YET, DONE]})
    run(agent, job_for("r_llm", "write a poem"))
    second = agent.started[2][1]
    assert second.startswith("write a poem") and "attempt 2" in second
    assert "draft one" in second and "too short" in second


def test_a_plain_worker_gets_the_same_task_every_round(catalog):
    agent = FakeRepeat("r_plain", {"w_plain": ["not json", '{"a": 1}'],
                                   "c_plain": ['{"done": false, "feedback": "bad"}', DONE]})
    assert run(agent, job_for("r_plain", "go")) == Done('{"a": 1}')
    assert [t for r, t, _ in agent.started if r == "w_plain"] == ["go", "go"]


def test_a_plain_checker_is_given_only_the_fields_its_handler_declares(catalog):
    agent = FakeRepeat("r_plain", {"w_plain": ["x"], "c_plain": [DONE]})
    run(agent, job_for("r_plain", "go"))
    assert json.loads(agent.started[1][1]) == {"result": "x"}                    # json_valid declares only `result`


def test_it_fails_after_max_rounds_and_says_what_the_last_result_was(catalog):
    agent = FakeRepeat("r_two", {"w_llm": ["a", "b"], "c_llm": [NOT_YET, NOT_YET]})
    with pytest.raises(RuntimeError, match=r"not met after 2 rounds; the last result was: b"):
        run(agent, job_for("r_two"))
    assert len(agent.started) == 4                                                # two rounds, a worker and a checker each


def test_a_failed_sub_agent_fails_the_task(catalog):
    agent = FakeRepeat("r_llm", {"w_llm": [("fail", "w_llm", "boom")]})
    with pytest.raises(RuntimeError, match="w_llm failed: boom"):
        run(agent, job_for("r_llm"))


def test_it_stops_when_the_budget_or_depth_is_used_up(catalog):
    with pytest.raises(RuntimeError, match="budget exhausted"):                  # one agent: the worker, not the checker
        run(FakeRepeat("r_llm", {"w_llm": ["a"], "c_llm": [DONE]}), job_for("r_llm", budget=1))
    with pytest.raises(RuntimeError, match="depth or budget exhausted"):
        run(FakeRepeat("r_llm", {}), job_for("r_llm", depth=MAX_DEPTH))


def test_a_question_from_a_sub_agent_pauses_and_the_task_resumes_where_it_stopped(catalog):
    agent = FakeRepeat("r_llm", {"w_llm": [("ask", "w_llm", "which language?")], "c_llm": [DONE]})
    job, up = job_for("r_llm", "write"), FakeUp()
    out = asyncio.run(agent.work(job, up))
    assert out == Pause("[w_llm] asks: which language?", ("child", "w_llm")) and (job.round, job.phase) == (1, "work")
    job.asking = None                                                            # the human answered; the worker went on
    job.events.put_nowait(("done", "w_llm", "a poem"))
    assert asyncio.run(agent.work(job, up)) == Done("a poem")
    assert [r for r, _, _ in agent.started] == ["w_llm", "c_llm"]               # the worker was not started again


# ---------------------------------------------------------------- sub-agent budget

def test_a_leaf_round_costs_one_agent_each_and_hands_down_none(catalog, monkeypatch):
    agent, seen = RepeatAgent("r_llm", 9400), []
    async def nothing(*a, **k): pass
    async def any_port(proc, timeout=30): return 9401
    monkeypatch.setattr(agent, "spawn_child", lambda cls, *a, budget, port=None, credentials=(): seen.append(budget) or object())
    monkeypatch.setattr("functions.core.loop_agent.child_port", any_port)
    monkeypatch.setattr("functions.core.loop_agent.wait_for_card", nothing)
    monkeypatch.setattr(agent, "run_child", nothing)
    job = job_for("r_llm", budget=12)
    asyncio.run(agent.start_round(job, FakeUp(), "x", [{"role": "w_llm", "task": "t"}], leaf=True))
    assert seen == [0] and job.left == 11 and [s["budget"] for s in job.subtasks] == [0]
    job, agent.children = job_for("r_llm", budget=12), {}
    asyncio.run(agent.start_round(job, FakeUp(), "x", [{"role": "w_llm", "task": "t"}]))   # the loop agent's accounting
    assert job.left == 11 and [s["budget"] for s in job.subtasks] == [0]    # an llm role starts nobody: none for it either


# ---------------------------------------------------------------- the skill

def test_a_repeat_skill_names_its_worker_checker_and_rounds():
    r = skills.get("refine")
    assert (r.kind, r.worker, r.check, r.max_rounds) == ("repeat", "writer", "done_check", 3)
    assert skills.get("json_check").kind == "plain" and skills.get("done_check").kind == "llm"


def test_rounds_default_and_are_limited():
    base = "kind: repeat\nworker: a\ncheck: b\n"
    assert role("x", base).max_rounds == 3
    assert role("x", base + f"max_rounds: {MAX_ROUNDS}\n").max_rounds == MAX_ROUNDS
    for bad in ("0", str(MAX_ROUNDS + 1), "many", "-1"):
        with pytest.raises(ValueError, match="max_rounds"):
            role("x", base + f"max_rounds: {bad}\n")


def test_a_repeat_skill_needs_a_worker_and_a_checker():
    with pytest.raises(ValueError, match="worker: <role> and check: <role>"):
        role("x", "kind: repeat\nworker: a\n")
    with pytest.raises(ValueError, match="takes no tools"):
        role("x", "kind: repeat\nworker: a\ncheck: b\ntools: t\n")


def test_only_a_repeat_skill_has_worker_check_and_rounds():
    for line in ("worker: a\n", "check: b\n", "max_rounds: 2\n"):
        with pytest.raises(ValueError, match="only a repeat skill"):
            role("x", "kind: llm\n" + line)


def test_the_catalog_rejects_a_repeat_role_whose_worker_or_checker_is_missing_or_repeats(tmp_path, monkeypatch):
    def catalog_of(**roles):
        for name, extra in {"generalist": "kind: loop\n", **roles}.items():
            (tmp_path / f"{name}.md").write_text(skill_file(name, extra))
        monkeypatch.setattr(skills.resources, "files", lambda package: tmp_path)
        return skills.read_builtin()
    with pytest.raises(ValueError, match="'ghost' must be a role of the catalog"):
        catalog_of(r="kind: repeat\nworker: ghost\ncheck: generalist\n")
    (tmp_path / "r.md").unlink()
    with pytest.raises(ValueError, match="not a repeat role"):
        catalog_of(inner="kind: repeat\nworker: generalist\ncheck: generalist\n",
                   outer="kind: repeat\nworker: inner\ncheck: generalist\n")


def test_a_repeat_role_holds_the_credentials_of_its_worker_and_checker(catalog, monkeypatch):
    extra = {"w_cred": role("w_cred", "kind: llm\ncredentials: github_token\n"),
             "r_cred": role("r_cred", "kind: repeat\nworker: w_cred\ncheck: c_llm\n")}
    before = skills.raw_catalog
    monkeypatch.setattr(skills, "raw_catalog", lambda: {**before(), **extra})
    assert skills.credentials_of(skills.get("r_cred")) == ("github_token", "llm_key")
    assert skills.credentials_needed("r_cred") == ("github_token", "llm_key")


def test_the_worker_factory_builds_a_repeat_agent_for_a_repeat_role():
    agent = Worker.from_argv(["refine", "9400", "--depth", "1"])
    assert type(agent) is RepeatAgent and isinstance(agent, LoopAgent) and agent.depth == 1


def test_the_planning_document_describes_the_repeat_kind():
    doc = skills.catalog_markdown()
    assert "| repeat |" in doc and "**Repeats:** runs `writer`, then `done_check`" in doc


# ---------------------------------------------------------------- real processes

def test_refine_runs_its_worker_and_checker_as_processes_and_fails_when_the_condition_is_never_met(tmp_path, monkeypatch):
    """Offline, the llm checker never says done, so `refine` runs all its rounds and then fails with the last result."""
    r, lines = run_agent("refine", "write a haiku", tmp_path, monkeypatch, timeout=180)
    assert r["state"] == TaskState.TASK_STATE_FAILED
    assert "not met after 3 rounds" in r["text"] and "(offline stand-in) writer finished" in r["text"]
    assert [l for l in lines if l.startswith("[refine] round") and "/3" in l] == [f"[refine] round {n}/3" for n in (1, 2, 3)]
    assert sum(l.startswith("[refine] round") and "not yet" in l for l in lines) == 3     # the checker's verdict each round
    assert any(l.startswith('  [done_check] started task') and '{"task": "write a haiku"' in l for l in lines)
    assert any(l.startswith("  [writer] started task") and "attempt 2" in l for l in lines)
