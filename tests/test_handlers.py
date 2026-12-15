"""Tests for the example handlers: a SQLite notes database (read and update) and a pure-Python function."""
import sqlite3
import pytest
from handlers import dummy, notes, text


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_DB", str(tmp_path / "notes.db"))
    return tmp_path / "notes.db"


def test_note_add_stores_a_row_and_returns_it(db):
    note = notes.note_add("buy milk")
    assert note["id"] == 1 and note["text"] == "buy milk" and note["created"]
    assert sqlite3.connect(db).execute("SELECT text FROM notes").fetchall() == [("buy milk",)]


def test_note_update_changes_the_text_and_returns_the_updated_row():
    notes.note_add("old")
    assert notes.note_update(1, "new")["text"] == "new"
    assert [n["text"] for n in notes.note_list()] == ["new"]


def test_note_update_fails_for_a_missing_note():
    with pytest.raises(ValueError, match="no note with id 7"):
        notes.note_update(7, "x")


def test_note_search_is_case_insensitive_and_returns_matches_in_order():
    for t in ("Buy MILK", "call mum", "milk the cow"): notes.note_add(t)
    assert [n["text"] for n in notes.note_search("milk")] == ["Buy MILK", "milk the cow"]
    assert notes.note_search("nothing") == []


def test_note_search_treats_wildcards_literally():
    notes.note_add("100% done"); notes.note_add("done")
    assert [n["text"] for n in notes.note_search("%")] == ["100% done"]
    assert notes.note_search("_one") == []


def test_note_list_returns_everything_oldest_first():
    for t in ("a", "b", "c"): notes.note_add(t)
    assert [n["id"] for n in notes.note_list()] == [1, 2, 3]


def test_search_cannot_be_used_to_inject_sql():
    notes.note_add("keep me")
    notes.note_search("'; DROP TABLE notes; --")
    assert len(notes.note_list()) == 1


def test_dummy_echo_returns_the_input_and_its_length():
    assert dummy.dummy_echo("abc") == {"echo": "abc", "length": 3}


def test_word_stats_processes_its_input():
    assert text.word_stats("The quick brown fox. It jumps!") == {"words": 6, "sentences": 2, "longest_word": "quick"}
    assert text.word_stats("") == {"words": 0, "sentences": 0, "longest_word": ""}
