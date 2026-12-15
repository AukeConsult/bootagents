"""Tests for functions.document: the document that tasks and their results are added to."""
from functions.document import Document, quote


def test_a_task_is_added_when_sent_and_its_result_after_it():
    doc = Document()
    task = doc.add_input("lead", "Compare A and B")
    assert [(e.n, e.kind, e.text) for e in doc.entries] == [(1, "input", "Compare A and B")]
    doc.add_result(task, "A wins")
    assert [(e.n, e.kind, e.role, e.text) for e in doc.entries] == [
        (1, "input", "lead", "Compare A and B"), (1, "result", "lead", "A wins")]


def test_a_failure_is_added_as_a_failed_entry():
    doc = Document()
    doc.add_result(doc.add_input("dummy", "x"), "dummy failed: boom", ok=False)
    assert doc.entries[-1].kind == "failed" and doc.entries[-1].heading() == "Task 1 failed (dummy)"


def test_results_of_overlapping_tasks_stay_matched_to_their_task_by_number():
    doc = Document()
    first, second = doc.add_input("lead", "slow one"), doc.add_input("dummy", "quick one")
    doc.add_result(second, "quick result")
    doc.add_result(first, "slow result")
    assert [(e.n, e.kind) for e in doc.entries] == [(1, "input"), (2, "input"), (2, "result"), (1, "result")]
    assert [e.heading() for e in doc.entries][2:] == ["Result of task 2 (dummy)", "Result of task 1 (lead)"]


def test_clearing_starts_a_fresh_document_and_ignores_results_of_earlier_tasks():
    doc = Document()
    old = doc.add_input("lead", "before the clear")
    doc.clear()
    assert doc.entries == [] and doc.count == 0
    doc.add_result(old, "late result")                                     # its run was still going when the page cleared
    assert doc.entries == []
    fresh = doc.add_input("lead", "after")
    doc.add_result(fresh, "fine")
    assert [(e.n, e.kind) for e in doc.entries] == [(1, "input"), (1, "result")]       # numbering starts again


def test_snapshot_is_plain_data_with_headings():
    doc = Document()
    doc.add_result(doc.add_input("lead", "q"), "a")
    assert doc.snapshot() == [dict(n=1, kind="input", role="lead", text="q", heading="Task 1 → lead"),
                              dict(n=1, kind="result", role="lead", text="a", heading="Result of task 1 (lead)")]


def test_markdown_lists_the_entries_in_order():
    doc = Document()
    doc.add_result(doc.add_input("lead", "Compare A and B"), "A wins")
    assert doc.markdown() == ("# Document\n\n## Task 1 → lead\n\n> Compare A and B\n\n"
                              "## Result of task 1 (lead)\n\n> A wins\n")


def test_markdown_quotes_text_so_an_agent_cannot_break_the_structure():
    doc = Document()
    doc.add_result(doc.add_input("lead", "q"), "# A heading\n\n```\ncode\n```\n## another")
    md = doc.markdown()
    assert "\n# A heading" not in md and "\n## another" not in md           # only quoted lines, never real headings
    assert md.count("\n## ") == 2                                            # just the document's own two headings
    assert "> # A heading\n>\n> ```" in md


def test_an_empty_text_is_still_shown():
    assert quote("  \n") == "> (empty)"
    assert quote("a\n\nb") == "> a\n>\n> b"
