"""Tests for functions.session: the JSON session of steps, saved by name in a work area."""
import json
import os

import pytest

from functions import session as session_module
from functions.session import MAX_LINES, Session, clean_name, quote, sessions_dir, works_dir


def kinds(doc, task_id=None):
    return [(s["type"], s["task_id"]) for s in doc.steps if task_id in (None, s["task_id"])]


# ---------------------------------------------------------------- steps

def test_a_task_adds_its_input_and_an_empty_log_when_sent_and_its_result_when_it_ends():
    doc = Session()
    doc.start("t1", "lead", "Compare A and B")
    assert kinds(doc) == [("input", "t1"), ("log", "t1")]
    assert doc.steps[0]["text"] == "Compare A and B" and doc.steps[0]["role"] == "lead" and doc.steps[1]["lines"] == []
    doc.log("t1", "[lead] started"); doc.log("t1", "[lead] working")
    doc.finish("t1", "A wins", secs=1.5, agent_task_id="agent-7")
    assert kinds(doc) == [("input", "t1"), ("log", "t1"), ("result", "t1")]
    assert [l["text"] for l in doc.steps[1]["lines"]] == ["[lead] started", "[lead] working"]
    result = doc.steps[2]
    assert (result["ok"], result["text"], result["secs"], result["role"], result["agent_task_id"]) == (True, "A wins", 1.5, "lead", "agent-7")


def test_a_question_and_its_answer_are_lines_in_the_log_with_their_kind():
    doc = Session()
    doc.start("t1", "critic", "pick one")
    doc.log("t1", "[critic] started"); doc.log("t1", "which one?", "question"); doc.log("t1", "the first", "answer")
    assert [(l["kind"], l["text"]) for l in doc.steps[1]["lines"]] == [
        ("log", "[critic] started"), ("question", "which one?"), ("answer", "the first")]
    assert all(isinstance(l["at"], float) for l in doc.steps[1]["lines"])


def test_a_question_the_agent_already_logged_is_marked_not_repeated():
    doc = Session()
    doc.start("t", "critic", "pick")
    doc.log("t", "[critic] started"); doc.log("t", "which one?")                # the agent's status line carries the question
    doc.log("t", "which one?", "question"); doc.log("t", "the first", "answer")
    assert [(l["kind"], l["text"]) for l in doc.steps[1]["lines"]] == [
        ("log", "[critic] started"), ("question", "which one?"), ("answer", "the first")]
    doc.log("t", "the first", "answer")                                          # a second, genuinely new line is still added
    assert [l["kind"] for l in doc.steps[1]["lines"]] == ["log", "question", "answer", "answer"]


def test_a_failure_is_a_result_step_that_is_not_ok():
    doc = Session()
    doc.start("t1", "dummy", "x")
    doc.finish("t1", "dummy failed: boom", ok=False)
    assert doc.steps[-1]["type"] == "result" and doc.steps[-1]["ok"] is False and doc.steps[-1]["text"] == "dummy failed: boom"


def test_overlapping_tasks_are_mixed_in_time_order_and_told_apart_by_task_id():
    doc = Session()
    doc.start("a", "lead", "slow"); doc.start("b", "dummy", "quick")
    doc.log("a", "a1"); doc.log("b", "b1")
    doc.finish("b", "quick result"); doc.log("a", "a2"); doc.finish("a", "slow result")
    assert kinds(doc) == [("input", "a"), ("log", "a"), ("input", "b"), ("log", "b"), ("result", "b"), ("result", "a")]
    assert [l["text"] for l in doc.find("a", "log")["lines"]] == ["a1", "a2"]
    assert [l["text"] for l in doc.find("b", "log")["lines"]] == ["b1"]
    assert doc.find("a", "result")["text"] == "slow result"


def test_a_task_has_one_result_and_a_late_log_line_is_not_added_after_it():
    doc = Session()
    doc.start("t", "lead", "x"); doc.finish("t", "first"); doc.finish("t", "second"); doc.log("t", "too late")
    assert doc.find("t", "result")["text"] == "first" and doc.find("t", "log")["lines"] == []


def test_events_for_a_task_that_is_not_in_the_session_are_ignored():
    doc = Session()
    doc.log("ghost", "x"); doc.finish("ghost", "y")
    assert doc.steps == []


def test_empty_log_lines_are_skipped_and_the_log_is_capped():
    doc = Session()
    doc.start("t", "lead", "x")
    doc.log("t", "")
    for i in range(MAX_LINES + 20): doc.log("t", f"line {i}")
    lines = doc.find("t", "log")["lines"]
    assert len(lines) == MAX_LINES and lines[0]["text"] == "line 20" and lines[-1]["text"] == f"line {MAX_LINES + 19}"


def test_the_session_is_plain_json():
    doc = Session(name="d")
    doc.start("t", "lead", "q"); doc.log("t", "l"); doc.finish("t", "a")
    assert json.loads(json.dumps(doc.to_json())) == doc.to_json()
    assert list(doc.to_json()) == ["name", "settings", "steps"] and [s["type"] for s in doc.to_json()["steps"]] == ["input", "log", "result"]


# ---------------------------------------------------------------- context steps

def test_a_context_step_records_where_the_task_stands_after_a_step():
    doc = Session()
    doc.start("t", "critic", "pick one")
    doc.context("t", "Goal: pick one. Latest: sent.", "input")
    doc.log("t", "[critic] started")
    doc.context("t", "  Goal: pick one. Latest: asked.  ", "question")
    ctx = [s for s in doc.steps if s["type"] == "context"]
    assert [(c["task_id"], c["role"], c["after"], c["text"]) for c in ctx] == [
        ("t", "context", "input", "Goal: pick one. Latest: sent."), ("t", "context", "question", "Goal: pick one. Latest: asked.")]
    assert all(isinstance(c["at"], float) for c in ctx)
    assert doc.latest_context("t") == "Goal: pick one. Latest: asked." and doc.latest_context("other") is None


def test_a_context_step_may_arrive_after_the_result_and_is_still_part_of_the_task():
    doc = Session()
    doc.start("t", "lead", "x"); doc.finish("t", "done")
    doc.context("t", "the end", "result")
    assert [s["type"] for s in doc.steps] == ["input", "log", "result", "context"] and doc.steps[-1]["task_id"] == "t"


def test_a_context_for_a_task_that_is_not_in_the_session_or_without_text_is_ignored():
    doc = Session()
    doc.context("ghost", "x", "input")
    doc.start("t", "lead", "x")
    doc.context("t", "   ", "input")
    assert [s["type"] for s in doc.steps] == ["input", "log"]


def test_context_steps_are_saved_with_the_session(tmp_path):
    doc = Session(tmp_path, "d")
    doc.start("t", "lead", "q"); doc.context("t", "summary", "input")
    assert json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))["steps"][-1] == doc.steps[-1]


def test_markdown_lists_each_context_after_the_task_and_quotes_it():
    doc = Session(name="d")
    doc.start("t", "lead", "q"); doc.context("t", "first\n# not a heading", "input"); doc.finish("t", "a")
    doc.context("t", "second", "result")
    md = doc.markdown()
    assert "### Context after input\n\n> first\n> # not a heading\n\n### Context after result\n\n> second\n" in md
    assert md.index("### Result") < md.index("### Context after input")
    assert "\n# not a heading" not in md


# ---------------------------------------------------------------- what came before

def done(doc, task_id, text, result, ok=True):
    doc.start(task_id, "lead", text); doc.finish(task_id, result, ok=ok)


def test_earlier_gives_the_finished_tasks_oldest_first_and_the_newest_context():
    doc = Session()
    done(doc, "a", "list cities", "Oslo, Bergen"); doc.context("a", "first summary", "result")
    done(doc, "b", "which is biggest", "Oslo"); doc.context("b", "second summary", "result")
    assert doc.earlier() == ([("list cities", "Oslo, Bergen"), ("which is biggest", "Oslo")], "second summary")
    assert doc.earlier("b") == ([("list cities", "Oslo, Bergen")], "first summary")          # without the task asking
    assert Session().earlier() == ([], None)


def test_earlier_leaves_out_failed_tasks_tasks_still_running_and_keeps_only_the_last_few():
    doc = Session()
    done(doc, "a", "broken", "boom", ok=False)
    doc.start("b", "lead", "still running")
    for i in range(7): done(doc, f"t{i}", f"task {i}", f"result {i}")
    pairs, summary = doc.earlier(limit=3)
    assert pairs == [("task 4", "result 4"), ("task 5", "result 5"), ("task 6", "result 6")] and summary is None


def test_a_new_session_has_nothing_earlier():
    doc = Session()
    done(doc, "a", "x", "y"); doc.new("fresh")
    assert doc.earlier() == ([], None)


# ---------------------------------------------------------------- names

def test_a_new_session_gets_a_name_from_the_time():
    assert Session().name.startswith("session-20")


@pytest.mark.parametrize("name", ["notes", "Design review 2", "plan_v1.2", "dokument for årsmøtet", "a"])
def test_good_names_are_accepted(name):
    assert clean_name(f"  {name}  ") == name


@pytest.mark.parametrize("name", ["", "   ", "../escape", "a/b", "a\\b", "C:evil", ".hidden", "ends.", "name:x", "a*b", "con", "NUL.txt",
                                  "x" * 81, "line\nbreak"])
def test_bad_names_are_refused(name):
    with pytest.raises(ValueError):
        clean_name(name)


def test_a_bad_name_cannot_be_given_to_a_session(tmp_path):
    with pytest.raises(ValueError): Session(tmp_path, "../escape")
    doc = Session(tmp_path, "ok")
    with pytest.raises(ValueError): doc.rename("../escape")
    with pytest.raises(ValueError): doc.new("a/b")
    assert doc.name == "ok"


# ---------------------------------------------------------------- the work area

def test_the_work_area_comes_from_the_environment_or_defaults_to_works_in_the_project(monkeypatch, tmp_path):
    monkeypatch.setenv(session_module.WORKS_VAR, str(tmp_path / "area"))
    assert works_dir() == tmp_path / "area"
    monkeypatch.setenv(session_module.WORKS_VAR, "my_works")
    assert works_dir() == session_module.env.ROOT / "my_works"                       # relative: from the project root
    monkeypatch.setenv(session_module.WORKS_VAR, "  ")
    assert works_dir() == session_module.env.ROOT / "works"
    monkeypatch.delenv(session_module.WORKS_VAR)
    assert works_dir() == session_module.env.ROOT / "works"


def test_sessions_are_saved_in_the_sessions_folder_of_the_work_area(monkeypatch, tmp_path):
    monkeypatch.setenv(session_module.WORKS_VAR, str(tmp_path / "area"))
    assert sessions_dir() == tmp_path / "area" / "sessions"
    s = Session(store=sessions_dir(), name="first")
    s.start("t1", "lead", "x")
    assert (tmp_path / "area" / "sessions" / "first.json").is_file() and not (tmp_path / "area" / "first.json").exists()


def test_nothing_is_written_until_the_first_task_and_then_the_file_follows_every_change(tmp_path):
    area = tmp_path / "works"                                                          # does not exist yet
    doc = Session(area, "plan")
    assert not area.exists()
    doc.start("t", "lead", "q")
    saved = area / "plan.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == doc.to_json()
    doc.log("t", "a line")
    assert json.loads(saved.read_text(encoding="utf-8"))["steps"][1]["lines"][0]["text"] == "a line"
    doc.finish("t", "the answer")
    assert json.loads(saved.read_text(encoding="utf-8"))["steps"][-1]["text"] == "the answer"
    assert [p.name for p in area.iterdir()] == ["plan.json"]                           # no temp file left behind


def test_the_file_keeps_text_outside_ascii(tmp_path):
    doc = Session(tmp_path, "norsk")
    doc.start("t", "lead", "hei jeg heter Åse → 日本")
    assert "Åse" in (tmp_path / "norsk.json").read_text(encoding="utf-8")


def test_without_a_store_the_session_is_kept_in_memory_only(tmp_path):
    doc = Session(None, "mem")
    doc.start("t", "lead", "q"); doc.finish("t", "a")
    assert doc.path() is None and doc.snapshot()["file"] is None and list(tmp_path.iterdir()) == []


def test_a_new_session_leaves_the_saved_one_and_ignores_results_of_tasks_sent_before(tmp_path):
    doc = Session(tmp_path, "first")
    doc.start("old", "lead", "before")
    doc.new("second")
    assert doc.name == "second" and doc.steps == [] and (tmp_path / "first.json").exists()
    assert json.loads((tmp_path / "second.json").read_text())["steps"] == []             # saved at once, empty, so its skillset survives a restart
    doc.log("old", "late line"); doc.finish("old", "late result")                      # its run was still going
    assert doc.steps == [] and json.loads((tmp_path / "second.json").read_text())["steps"] == []
    assert [s["task_id"] for s in json.loads((tmp_path / "first.json").read_text())["steps"]] == ["old", "old"]
    doc.start("new", "lead", "after")
    assert [s["type"] for s in json.loads((tmp_path / "second.json").read_text())["steps"]] == ["input", "log"]


def test_a_new_session_without_a_name_gets_one_from_the_time_and_never_replaces_a_saved_one(tmp_path):
    doc = Session(tmp_path)
    doc.start("t", "lead", "q")
    first = doc.name
    doc.new()
    assert doc.name != first
    doc.start("t2", "lead", "q2")
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_a_name_that_is_already_saved_is_refused(tmp_path):
    (tmp_path / "taken.json").write_text("{}")
    doc = Session(tmp_path, "mine")
    with pytest.raises(FileExistsError): doc.new("taken")
    with pytest.raises(FileExistsError): doc.rename("taken")
    assert doc.name == "mine" and (tmp_path / "taken.json").read_text() == "{}"        # untouched


def test_renaming_moves_the_saved_file_and_later_changes_go_to_the_new_name(tmp_path):
    doc = Session(tmp_path, "draft")
    doc.start("t", "lead", "q")
    doc.rename("final")
    assert doc.name == "final" and not (tmp_path / "draft.json").exists() and (tmp_path / "final.json").exists()
    doc.finish("t", "a")
    assert json.loads((tmp_path / "final.json").read_text())["name"] == "final"
    assert json.loads((tmp_path / "final.json").read_text())["steps"][-1]["text"] == "a"
    doc.rename("final")                                                                # same name: nothing to do
    assert doc.name == "final"


def test_renaming_before_anything_is_saved_just_changes_the_name(tmp_path):
    doc = Session(tmp_path, "draft")
    doc.rename("chosen")
    doc.start("t", "lead", "q")
    assert [p.name for p in tmp_path.iterdir()] == ["chosen.json"]


def test_a_failing_save_is_reported_but_does_not_stop_the_run(tmp_path):
    blocker = tmp_path / "not-a-folder"; blocker.write_text("x")
    doc = Session(blocker / "works", "d")                                             # a folder cannot be made inside a file
    doc.start("t", "lead", "q"); doc.log("t", "still logged")
    assert "could not save" in doc.error and doc.find("t", "log")["lines"][0]["text"] == "still logged"


def test_the_snapshot_says_where_the_session_is_saved(tmp_path):
    doc = Session(tmp_path, "s")
    assert doc.snapshot() == {"name": "s", "settings": doc.settings, "steps": [], "file": None, "error": None}
    assert doc.settings["service_id"] is None
    doc.start("t", "lead", "q")
    snap = doc.snapshot()
    assert snap["file"] == str(tmp_path / "s.json") and snap["steps"] == doc.steps


# ---------------------------------------------------------------- Markdown

def test_markdown_groups_each_task_as_input_log_and_result_in_order():
    doc = Session(name="Plan")
    doc.start("t1", "critic", "pick one"); doc.start("t2", "dummy", "hello")
    doc.log("t1", "[critic] started"); doc.log("t1", "which one?", "question"); doc.log("t1", "the first", "answer")
    doc.finish("t2", "echo"); doc.finish("t1", "chose the first")
    assert doc.markdown() == (
        "# Plan\n\n"
        "## Task t1 → critic\n\n### Input\n\n> pick one\n\n"
        "### Log\n\n> [critic] started\n> question: which one?\n> answer: the first\n\n"
        "### Result\n\n> chose the first\n\n"
        "## Task t2 → dummy\n\n### Input\n\n> hello\n\n### Result\n\n> echo\n")


def test_markdown_marks_a_failure_and_skips_an_empty_log():
    doc = Session(name="d")
    doc.start("t", "dummy", "x"); doc.finish("t", "boom", ok=False)
    assert "### Failed\n\n> boom" in doc.markdown() and "### Log" not in doc.markdown()


def test_markdown_quotes_text_so_an_agent_cannot_break_the_structure():
    doc = Session(name="d")
    doc.start("t", "lead", "q"); doc.log("t", "# a heading\n```"); doc.finish("t", "# A heading\n\n```\ncode\n```\n## another")
    md = doc.markdown()
    assert "\n# A heading" not in md and "\n## another" not in md and "\n# a heading" not in md
    assert md.count("\n## ") == 1                                                      # only the session's own task heading
    assert "> # A heading\n>\n> ```" in md


def test_an_empty_text_is_still_shown():
    assert quote("  \n") == "> (empty)" and quote("a\n\nb") == "> a\n>\n> b"


def test_earlier_with_a_limit_of_zero_gives_no_tasks_but_still_the_summary():
    doc = Session()
    for i in range(3): done(doc, f"t{i}", f"task {i}", f"result {i}")
    assert doc.earlier(limit=0)[0] == [] and len(doc.earlier(limit=2)[0]) == 2          # (not "all", which pairs[-0:] would give)
