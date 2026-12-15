"""Tests for the task contract and spawn limits (functions.task)."""
from a2a.helpers import new_text_message
from functions import task
from functions.task import Task, split_budget


def test_root_task_can_spawn():
    assert Task("t1", "do it", "lead").can_spawn


def test_agent_at_max_depth_cannot_spawn():
    assert not Task("t1", "x", "worker", depth=task.MAX_DEPTH).can_spawn


def test_agent_without_budget_cannot_spawn():
    assert not Task("t1", "x", "worker", depth=1, budget=0).can_spawn


def test_split_budget_caps_children_and_divides_the_rest():
    assert split_budget(12, 2) == (2, 5)
    assert split_budget(12, 9) == (task.MAX_CHILDREN, 2)       # capped at MAX_CHILDREN, (12-4)//4 each
    assert split_budget(2, 4) == (2, 0)                        # budget is the other cap; children get none to hand on
    assert split_budget(0, 3) == (0, 0)


def test_whole_tree_stays_within_the_agent_budget():
    n, each = split_budget(task.MAX_AGENTS, 4)
    grand, _ = split_budget(each, 4)
    assert n + n * grand <= task.MAX_AGENTS


def test_spawn_cost_counts_the_children_and_what_they_could_start():
    assert task.spawn_cost(2, 5, child_depth=1) == 2 * (1 + 4)          # each child may start up to MAX_CHILDREN
    assert task.spawn_cost(2, 1, child_depth=1) == 2 * (1 + 1)
    assert task.spawn_cost(3, 5, child_depth=task.MAX_DEPTH) == 3        # children at max depth cannot start any


def test_repeated_spawn_rounds_stay_within_the_budget():
    left = task.MAX_AGENTS
    spent = 0
    for _ in range(5):
        n, each = split_budget(left, 4)
        cost = task.spawn_cost(n, each, child_depth=1)
        left -= cost; spent += cost
    assert spent <= task.MAX_AGENTS and left >= 0


def test_format_log_indents_by_depth():
    assert task.format_log("lead", 0, "hi") == "[lead] hi"
    assert task.format_log("critic", 2, "hi") == "    [critic] hi"


def test_parent_id_round_trips_through_message_metadata():
    msg = task.with_parent(new_text_message("do it"), "parent-123")
    assert task.parent_id_of(msg) == "parent-123"


def test_parent_id_is_none_without_metadata():
    assert task.parent_id_of(new_text_message("do it")) is None
