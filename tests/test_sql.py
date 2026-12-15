"""The sql agent type: tables described in a skill file (functions.sql) become typed, parameterised tools, and SQLAgent
offers them to the model. The model can never run SQL of its own."""
import asyncio, json, sqlite3
from pathlib import Path
import pytest
from a2a.types import TaskState
import skills
from bootagents.sql_worker import SQLWorker
from functions import llm, sql, tools
from functions.core.llm_agent import LLMAgent
from functions.core.sql_agent import SQLAgent
from test_agent import job_for, run_agent, script, text, tool_results, work

PEOPLE = """## Tables

### people
Our people, one row each.
Allow: find, add, update, delete

- name (text, required): full name
- email (text): address
- age (integer): years
- score (number): rating
"""

CODES = """## Tables

### codes
Allow: find, add, update, delete
- code (text, key): the code itself
- label (text, required): what it means
"""


def make(tmp_path, spec=PEOPLE, db="t.db"):
    path = tmp_path / db
    return path, sql.make_tools(path, sql.parse_tables(spec))


def tc(tool, /, **args):
    """A model turn that calls a tool."""
    return llm._call_turn(tool, args)


def use(tool, **args):
    """Run a tool the way an agent does (schema check, thread, timeout) and return what the model would be given."""
    return asyncio.run(tools.run(tool, args))


def rows(tool, **args): return json.loads(use(tool, **args))


# ---------------------------------------------------------------- the description

def test_a_table_is_described_by_its_section():
    (t,) = sql.parse_tables("intro\n\n" + PEOPLE + "\n## Notes\n\n### ignored\n- x (text)\n")
    assert (t.name, t.description, t.allow) == ("people", "Our people, one row each.", ("find", "add", "update", "delete"))
    assert [(c.name, c.type, c.required, c.key) for c in t.columns] == [
        ("id", "integer", False, True), ("name", "text", True, False), ("email", "text", False, False),
        ("age", "integer", False, False), ("score", "number", False, False)]
    assert t.key.implicit and t.fields == t.columns[1:]
    assert t.columns[1].description == "full name"


def test_reading_is_the_default_and_a_declared_key_replaces_the_id():
    (people,) = sql.parse_tables(PEOPLE.replace("Allow: find, add, update, delete\n", ""))
    assert people.allow == ("find",)
    (codes,) = sql.parse_tables(CODES)
    assert (codes.key.name, codes.key.type, codes.key.implicit) == ("code", "text", False) and codes.fields[0].name == "label"


def test_no_tables_section_means_no_tables_and_several_tables_are_read():
    assert sql.parse_tables("Just instructions.\n\n## Other\n- a (text)\n") == ()
    a, b = sql.parse_tables(PEOPLE + "\n" + CODES.replace("## Tables\n", ""))
    assert (a.name, b.name) == ("people", "codes")


@pytest.mark.parametrize("spec, message", [
    ("### People\n- a (text)\n", "table name 'People'"),
    ("### t\n", "table t has no columns"),
    ("### t\n- a (text)\n- a (integer)\n", "a column is described twice"),
    ("### t\n- a (blob)\n", "the type must be one of text, integer, number, not 'blob'"),
    ("### t\n- a (text, unique)\n", "unknown flag 'unique'"),
    ("### t\n- limit (text)\n", "column name 'limit'"),
    ("### t\n- rowid (text)\n", "column name 'rowid'"),
    ("### t\n- Name (text)\n", "column name 'Name'"),
    ("### t\n- a (text, key)\n- b (text, key)\n", "only one column can be the key"),
    ("### t\n- a (number, key)\n- b (text)\n", "must be text or integer"),
    ("### t\n- id (integer)\n- b (text)\n", "`id` is the number the database gives"),
    ("### t\n- a (text, key)\n", "needs a column besides its key"),
    ("### t\nAllow: find, drop\n- a (text)\n", "cannot allow drop"),
    ("### t\n- a (text)\nsome stray words\n", "cannot read 'some stray words'"),
    ("### t\n- a (text)\n### t\n- a (text)\n", "a table is described twice"),
])
def test_a_bad_description_says_what_is_wrong(spec, message):
    with pytest.raises(ValueError, match=message):
        sql.parse_tables("## Tables\n\n" + spec)


def test_the_database_is_a_file_name_in_the_work_area(monkeypatch, tmp_path):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path))
    assert sql.database_path("contacts.db").parent == tmp_path
    for bad in ("", "../x.db", "a/b.db", "a\\b.db", "/etc/passwd", ".hidden", "x" * 80):
        with pytest.raises(ValueError, match="must be a file name"):
            sql.database_path(bad)


# ---------------------------------------------------------------- the tools

def test_one_tool_per_table_and_allowed_operation(tmp_path):
    _, all_ops = make(tmp_path)
    assert list(all_ops) == ["people_find", "people_add", "people_update", "people_delete"]
    _, read_only = make(tmp_path, PEOPLE.replace("Allow: find, add, update, delete\n", ""))
    assert list(read_only) == ["people_find"]                           # an operation that is not allowed has no tool


def test_tool_schemas_are_typed_from_the_description(tmp_path):
    _, t = make(tmp_path)
    find, add, update, delete = (t[n].schema for n in ("people_find", "people_add", "people_update", "people_delete"))
    assert add["properties"]["age"]["type"] == "integer" and add["properties"]["score"]["type"] == "number"
    assert add["properties"]["name"]["description"] == "full name"
    assert add["required"] == ["name"] and "id" not in add["properties"]    # the database numbers the id
    assert update["required"] == ["id"] and "id" in update["properties"] and "name" in update["properties"]
    assert delete["properties"].keys() == {"id"} and delete["required"] == ["id"]
    assert {"id", "name", "search", "limit"} <= find["properties"].keys() and find["required"] == []
    assert t["people_add"].spec() == {"name": "people_add", "description": t["people_add"].description,
                                      "input_schema": add}


def test_add_find_update_and_delete_a_row(tmp_path):
    path, t = make(tmp_path)
    row = json.loads(use(t["people_add"], name="Ann Lee", email="ann@example.com", age=41, score=4.5))
    assert row == {"id": 1, "name": "Ann Lee", "email": "ann@example.com", "age": 41, "score": 4.5}
    use(t["people_add"], name="Bo Chen")
    assert [r["name"] for r in rows(t["people_find"])] == ["Ann Lee", "Bo Chen"]
    assert rows(t["people_find"], age=41)[0]["id"] == 1 and rows(t["people_find"], name="Bo Chen")[0]["email"] is None
    changed = json.loads(use(t["people_update"], id=2, email="bo@example.com"))
    assert changed == {"id": 2, "name": "Bo Chen", "email": "bo@example.com", "age": None, "score": None}
    assert json.loads(use(t["people_delete"], id=1)) == {"deleted": 1}
    assert [r["name"] for r in rows(t["people_find"])] == ["Bo Chen"]
    assert sqlite3.connect(path).execute("SELECT name FROM people").fetchall() == [("Bo Chen",)]


def test_find_searches_text_without_wildcards_and_limits_the_rows(tmp_path):
    _, t = make(tmp_path)
    for name in ("Ann 100% Lee", "Ann Lee", "bob_x", "Bobby"):
        use(t["people_add"], name=name)
    assert [r["name"] for r in rows(t["people_find"], search="ann")] == ["Ann 100% Lee", "Ann Lee"]    # case-insensitive
    assert [r["name"] for r in rows(t["people_find"], search="100%")] == ["Ann 100% Lee"]              # % is not a wildcard
    assert [r["name"] for r in rows(t["people_find"], search="b_x")] == ["bob_x"]                      # nor is _
    assert [r["name"] for r in rows(t["people_find"], search="Ann", name="Ann Lee")] == ["Ann Lee"]    # filters combine
    assert len(rows(t["people_find"], limit=2)) == 2
    with pytest.raises(ValueError, match="at least 1"):
        use(t["people_find"], limit=0)
    for i in range(sql.MAX_LIMIT + 5):
        use(t["people_add"], name=f"n{i}")
    assert len(rows(t["people_find"], limit=10_000)) == sql.MAX_LIMIT                    # never more than the maximum
    assert len(rows(t["people_find"])) == sql.LIMIT                                      # the default


def test_input_that_does_not_fit_the_schema_never_reaches_the_database(tmp_path):
    path, t = make(tmp_path)
    for args, message in [({}, "missing field 'name'"), ({"name": "A", "nope": 1}, "unknown field 'nope'"),
                          ({"name": 5}, "field 'name' must be string"), ({"name": "A", "age": "41"}, "field 'age' must be integer"),
                          ({"name": "A", "age": True}, "field 'age' must be integer")]:
        with pytest.raises(ValueError, match=message):
            use(t["people_add"], **args)
    with pytest.raises(ValueError, match="unknown field 'where'"):                       # no way to pass a condition or SQL
        use(t["people_find"], where="1=1")
    assert rows(t["people_find"]) == []


def test_sql_in_a_value_is_just_text(tmp_path):
    path, t = make(tmp_path)
    nasty = "x'); DROP TABLE people; --"
    use(t["people_add"], name=nasty, email="' OR '1'='1")
    assert rows(t["people_find"], name=nasty)[0]["email"] == "' OR '1'='1"
    assert rows(t["people_find"], name="' OR 1=1 --") == []
    assert [r["name"] for r in rows(t["people_find"], search="DROP TABLE")] == [nasty]
    use(t["people_update"], id=1, name="y'; DELETE FROM people; --")
    assert sqlite3.connect(path).execute("SELECT count(*) FROM people").fetchone() == (1,)    # the table is still there


def test_keywords_are_fine_as_names_because_names_are_quoted(tmp_path):
    spec = "## Tables\n\n### select\nAllow: find, add, update, delete\n- group (text, required): g\n- order (integer): o\n"
    _, t = make(tmp_path, spec)
    assert json.loads(use(t["select_add"], group="a", order=2)) == {"id": 1, "group": "a", "order": 2}
    assert rows(t["select_find"], order=2)[0]["group"] == "a"
    assert json.loads(use(t["select_update"], id=1, order=3))["order"] == 3


def test_update_and_delete_say_when_there_is_no_such_row_and_when_nothing_would_change(tmp_path):
    _, t = make(tmp_path)
    use(t["people_add"], name="Ann")
    with pytest.raises(ValueError, match="no people row with id 9"):
        use(t["people_update"], id=9, name="x")
    with pytest.raises(ValueError, match="no people row with id 9"):
        use(t["people_delete"], id=9)
    with pytest.raises(ValueError, match="at least one column to change besides id"):
        use(t["people_update"], id=1)


def test_a_declared_text_key_is_given_on_add_and_must_be_unique(tmp_path):
    _, t = make(tmp_path, CODES)
    assert t["codes_add"].schema["required"] == ["code", "label"]
    use(t["codes_add"], code="A1", label="alpha")
    with pytest.raises(ValueError, match="not added: UNIQUE constraint failed"):
        use(t["codes_add"], code="A1", label="again")
    assert json.loads(use(t["codes_update"], code="A1", label="first"))["label"] == "first"
    assert rows(t["codes_find"], code="A1") == [{"code": "A1", "label": "first"}]
    assert json.loads(use(t["codes_delete"], code="A1")) == {"deleted": "A1"}


def test_an_existing_table_is_used_and_a_table_that_disagrees_is_refused(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, age INTEGER, score REAL)")
    db.execute("INSERT INTO people (name) VALUES ('Old Friend')"); db.commit(); db.close()
    t = sql.make_tools(path, sql.parse_tables(PEOPLE))
    assert rows(t["people_find"])[0]["name"] == "Old Friend"
    db = sqlite3.connect(tmp_path / "short.db")
    db.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT)"); db.commit(); db.close()
    t = sql.make_tools(tmp_path / "short.db", sql.parse_tables(PEOPLE))
    with pytest.raises(ValueError, match="has no column email, age, score: the description and the database disagree"):
        use(t["people_find"])


# ---------------------------------------------------------------- the skill

def skill(extra="", body=PEOPLE):
    return (f"---\nname: x\nrunnable: bootagents.sql_worker:SQLWorker\ninput: i\noutput: o\ndescription: d\nuse_when: u\n"
            f"avoid_when: a\nasks_user: never\nkind: sql\n{extra}---\nYou keep people.\n\n{body}")


def test_a_sql_skill_names_its_database_and_describes_its_tables():
    s = skills.parse(skill("database: people.db\n"))
    assert (s.kind, s.database, [t.name for t in s.tables]) == ("sql", "people.db", ["people"])
    assert "## Tables" in s.instructions                       # the model reads the descriptions as its instructions
    c = skills.get("contact_book")
    assert (c.kind, c.database, c.tables[0].allow) == ("sql", "contacts.db", ("find", "add", "update"))


def test_a_sql_skill_is_checked_when_it_is_read():
    with pytest.raises(ValueError, match="must be a file name"):
        skills.parse(skill())                                                   # no database
    with pytest.raises(ValueError, match="must be a file name"):
        skills.parse(skill("database: ../people.db\n"))
    with pytest.raises(ValueError, match="describes its tables under a '## Tables' heading"):
        skills.parse(skill("database: p.db\n", body="no tables here"))
    with pytest.raises(ValueError, match="table people, column age: the type must be"):
        skills.parse(skill("database: p.db\n", body=PEOPLE.replace("age (integer)", "age (date)")))
    with pytest.raises(ValueError, match="only a sql skill has a database"):
        skills.parse(skill("database: p.db\n").replace("kind: sql", "kind: llm"))


def test_the_planning_document_lists_the_database_and_the_operations_of_each_table():
    doc = skills.catalog_markdown()
    assert "| sql |" in doc and "- **Database:** `contacts.db` (SQLite)" in doc
    assert "- **Table `contacts`:** may find, add, update; columns `id` (integer, key), `name` (text, required)" in doc


# ---------------------------------------------------------------- the agent

@pytest.fixture
def contacts(monkeypatch, tmp_path):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path))
    return tmp_path / "contacts.db"


def test_the_worker_factory_builds_a_sql_agent():
    assert type(SQLWorker.from_argv(["contact_book", "9400"])) is SQLAgent and issubclass(SQLAgent, LLMAgent)


def test_the_model_is_offered_the_generated_tools_and_nothing_else_to_reach_the_database(contacts, monkeypatch):
    seen = script(monkeypatch, text("ok"))
    work(SQLAgent("contact_book", 9400), job_for("contact_book", "who do we know?"))
    offered = [t["name"] for t in seen[0][1]]
    assert offered == ["ask_user", "contacts_find", "contacts_add", "contacts_update"]      # no delete: not allowed


def test_the_model_reads_and_writes_through_the_tools(contacts, monkeypatch):
    script(monkeypatch, tc("contacts_add", name="Ann Lee", email="ann@example.com"),
           tc("contacts_find", search="ann"), tc("contacts_update", id=1, phone="555-0100"), text("done"))
    agent, job = SQLAgent("contact_book", 9400), job_for("contact_book", "add Ann")
    out = work(agent, job)
    assert out.text == "done"
    assert [json.loads(b["content"]) for b in tool_results(job)] == [
        {"id": 1, "name": "Ann Lee", "email": "ann@example.com", "phone": None, "notes": None},
        [{"id": 1, "name": "Ann Lee", "email": "ann@example.com", "phone": None, "notes": None}],
        {"id": 1, "name": "Ann Lee", "email": "ann@example.com", "phone": "555-0100", "notes": None}]
    assert sqlite3.connect(contacts).execute("SELECT name, phone FROM contacts").fetchall() == [("Ann Lee", "555-0100")]


def test_a_tool_the_skill_does_not_allow_cannot_be_called_and_bad_input_is_an_error_the_model_can_recover_from(contacts, monkeypatch):
    script(monkeypatch, tc("contacts_delete", id=1), tc("contacts_add", email="no name"),
           tc("contacts_find", where="1=1"), tc("contacts_add", name="Ann"), text("recovered"))
    job = job_for("contact_book", "x")
    assert work(SQLAgent("contact_book", 9400), job).text == "recovered"
    bad = tool_results(job)
    assert [b.get("is_error") for b in bad] == [True, True, True, None]
    assert "unknown tool 'contacts_delete'" in bad[0]["content"]
    assert "missing field 'name'" in bad[1]["content"] and "unknown field 'where'" in bad[2]["content"]
    assert sqlite3.connect(contacts).execute("SELECT count(*) FROM contacts").fetchone() == (1,)


# ---------------------------------------------------------------- real processes

def test_a_sql_agent_process_reads_and_writes_the_database(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    r, lines = run_agent("contact_book", 'Add Ann [use: contacts_add {"name": "Ann Lee", "email": "ann@example.com"}]',
                         tmp_path, monkeypatch, runnable=SQLWorker)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED and "contacts_add returned" in "\n".join(r["artifacts"])
    assert any(l.startswith("[contact_book] tool contacts_add") for l in lines)
    r, _ = run_agent("contact_book", 'Find her [use: contacts_find {"search": "ANN"}]', tmp_path, monkeypatch, runnable=SQLWorker)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED and "ann@example.com" in "\n".join(r["artifacts"])
    db = sqlite3.connect(tmp_path / "works" / "contacts.db")
    assert db.execute("SELECT name, email FROM contacts").fetchall() == [("Ann Lee", "ann@example.com")]
    db.close()
