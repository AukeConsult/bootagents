"""The sql agent type: a general SQL interface (functions.sql). The model turns an instruction into calls of five typed tools;
it can never run SQL of its own, a table is only created when it is missing, and a key stops a row being entered twice."""
import asyncio, json, sqlite3
import pytest
from a2a.types import TaskState
import skills
from bootagents.sql_worker import SQLWorker
from functions import llm, sql, tools
from functions.core.llm_agent import LLMAgent
from functions.core.sql_agent import SQLAgent
from test_agent import job_for, run_agent, script, text, tool_results, work

PEOPLE = [{"name": "email", "type": "text", "required": True}, {"name": "name", "type": "text"},
          {"name": "age", "type": "integer"}, {"name": "score", "type": "number"}]


@pytest.fixture
def db(tmp_path):
    return sql.SQLite(tmp_path / "t.db")


@pytest.fixture
def people(db):
    db.ensure_table("people", PEOPLE, key=["email"])
    return db


def tc(tool, /, **args):
    """A model turn that calls a tool."""
    return llm._call_turn(tool, args)


def use(tool_set, tool, **args):
    """Run a tool the way an agent does (schema check, thread, timeout) and return what the model would be given."""
    return json.loads(asyncio.run(tools.run(tool_set[tool], args)))


def raw(db, query, *params):
    with sqlite3.connect(db.path) as c:
        return c.execute(query, params).fetchall()


# ---------------------------------------------------------------- ensure_table: check first, create only when missing

def test_a_missing_table_is_created_with_its_key(db):
    r = db.ensure_table("people", PEOPLE, key=["email"])
    assert r["created"] is True and r["added"] == [] and r["mismatches"] == []
    assert [(c["name"], c["type"], c["key"]) for c in r["columns"]] == [
        ("email", "text", True), ("name", "text", False), ("age", "integer", False), ("score", "number", False)]
    assert raw(db, "SELECT sql FROM sqlite_master WHERE name = 'people'")[0][0].count("PRIMARY KEY") == 1


def test_a_table_without_a_key_gets_a_row_number(db):
    r = db.ensure_table("notes", [{"name": "text", "type": "text"}])
    assert [(c["name"], c["key"]) for c in r["columns"]] == [("id", True), ("text", False)]


def test_a_table_that_exists_is_kept_as_it_is(people):
    people.insert("people", [{"email": "a@x.com", "name": "Ann"}])
    r = people.ensure_table("people", PEOPLE, key=["email"])
    assert r["created"] is False and r["added"] == [] and r["mismatches"] == []
    assert raw(people, "SELECT email, name FROM people") == [("a@x.com", "Ann")]                  # the rows are still there


def test_missing_columns_are_added_and_a_different_type_or_key_is_only_reported(people):
    people.insert("people", [{"email": "a@x.com"}])
    r = people.ensure_table("people", [{"name": "email", "type": "text"}, {"name": "phone", "type": "text"},
                                       {"name": "age", "type": "text"}], key=["phone"])
    assert r["created"] is False and r["added"] == ["phone"]
    assert any("age is integer in the table, not text" in m for m in r["mismatches"])
    assert any("the table's key is email, not phone" in m for m in r["mismatches"])
    assert [c["name"] for c in people.describe()[0]["columns"]] == ["email", "name", "age", "score", "phone"]
    assert raw(people, "SELECT email, phone FROM people") == [("a@x.com", None)]


@pytest.mark.parametrize("table, columns, key, message", [
    ("People", PEOPLE, None, "table name 'People'"),
    ("drop table", PEOPLE, None, "table name"),
    ("t", [], None, "columns must be a non-empty list"),
    ("t", [{"name": "a", "type": "date"}], None, "not {'name': 'a', 'type': 'date'}"),
    ("t", [{"name": "a b", "type": "text"}], None, "column name 'a b'"),
    ("t", [{"name": "rowid", "type": "text"}], None, "column name 'rowid'"),
    ("t", [{"name": "a", "type": "text"}, {"name": "a", "type": "text"}], None, "given twice"),
    ("t", [{"name": "a", "type": "text"}], ["b"], "key column b is not one of the columns"),
    ("t", [{"name": "id", "type": "text"}], None, "id must be an integer"),
])
def test_a_table_that_is_not_described_properly_is_refused(db, table, columns, key, message):
    with pytest.raises(ValueError, match=message):
        db.ensure_table(table, columns, key)
    assert db.describe() == []


def test_describe_lists_tables_and_row_counts(people):
    people.insert("people", [{"email": "a@x.com"}, {"email": "b@x.com"}])
    (t,) = people.describe()
    assert t["table"] == "people" and t["rows"] == 2 and t["columns"][0] == {"name": "email", "type": "text", "required": False, "key": True}


# ---------------------------------------------------------------- insert: a key is checked first

def test_rows_are_inserted_and_returned(people):
    r = people.insert("people", [{"email": "a@x.com", "name": "Ann", "age": 30}, {"email": "b@x.com", "score": 1.5}])
    assert (r["inserted"], r["skipped"], r["updated"], r["key"]) == (2, 0, 0, ["email"])
    assert r["results"][0]["now"] == {"email": "a@x.com", "name": "Ann", "age": 30, "score": None}


def test_a_row_whose_key_exists_is_skipped_by_default(people):
    people.insert("people", [{"email": "a@x.com", "name": "Ann"}])
    r = people.insert("people", [{"email": "a@x.com", "name": "Other"}, {"email": "b@x.com"}])
    assert (r["inserted"], r["skipped"]) == (1, 1) and r["results"][0]["status"] == "skipped"
    assert r["results"][0]["existing"]["name"] == "Ann"
    assert raw(people, "SELECT email, name FROM people ORDER BY email") == [("a@x.com", "Ann"), ("b@x.com", None)]


def test_a_row_whose_key_exists_can_be_updated_or_refused(people):
    people.insert("people", [{"email": "a@x.com", "name": "Ann", "age": 30}])
    r = people.insert("people", [{"email": "a@x.com", "name": "Anna"}], on_exists="update")
    assert (r["inserted"], r["updated"]) == (0, 1) and r["results"][0]["was"]["name"] == "Ann" and r["results"][0]["now"]["name"] == "Anna"
    assert raw(people, "SELECT name, age FROM people") == [("Anna", 30)]                          # only the given columns changed
    assert people.insert("people", [{"email": "a@x.com", "name": "Anna"}], on_exists="update")["skipped"] == 1   # nothing to change
    with pytest.raises(ValueError, match="already exists in people"):
        people.insert("people", [{"email": "a@x.com"}], on_exists="error")


def test_a_key_named_in_the_call_is_checked_even_when_the_table_declares_none(db):
    db.ensure_table("contacts", [{"name": "name", "type": "text"}, {"name": "email", "type": "text"}])
    db.insert("contacts", [{"name": "Ann", "email": "a@x.com"}])
    r = db.insert("contacts", [{"name": "Ann again", "email": "a@x.com"}, {"name": "Bob", "email": "b@x.com"}], key=["email"])
    assert (r["inserted"], r["skipped"]) == (1, 1)
    r = db.insert("contacts", [{"name": "Ann", "email": "a@x.com"}])                              # no key: just added
    assert r["inserted"] == 1 and raw(db, "SELECT count(*) FROM contacts") == [(3,)]


def test_a_key_value_is_needed_to_look_a_row_up(people):
    with pytest.raises(ValueError, match="row 1: the key column email needs a value"):
        people.insert("people", [{"name": "No email"}])


def test_a_batch_that_fails_is_rolled_back_whole(people):
    with pytest.raises(ValueError, match="row 2: age is integer, but 'old' was given"):
        people.insert("people", [{"email": "a@x.com"}, {"email": "b@x.com", "age": "old"}])
    assert raw(people, "SELECT count(*) FROM people") == [(0,)]
    with pytest.raises(ValueError, match="row 2: the key column email needs a value"):
        people.insert("people", [{"email": "a@x.com"}, {"name": "no email"}])
    assert raw(people, "SELECT count(*) FROM people") == [(0,)]


def test_the_values_are_checked_against_the_column_types(people):
    for bad in ({"email": "a@x.com", "age": 1.5}, {"email": "a@x.com", "age": True}, {"email": "a@x.com", "score": "high"}, {"email": 5}):
        with pytest.raises(ValueError, match="was given"):
            people.insert("people", [bad])
    with pytest.raises(ValueError, match="no column 'phone' in people"):
        people.insert("people", [{"email": "a@x.com", "phone": "1"}])
    with pytest.raises(ValueError, match="row 1 must be an object"):
        people.insert("people", [{}])
    with pytest.raises(ValueError, match="at most 100 per call"):
        people.insert("people", [{"email": f"{i}@x.com"} for i in range(101)])
    with pytest.raises(ValueError, match="on_exists must be one of"):
        people.insert("people", [{"email": "a@x.com"}], on_exists="replace")
    assert raw(people, "SELECT count(*) FROM people") == [(0,)]


def test_a_table_must_exist_before_rows_go_into_it(db):
    with pytest.raises(ValueError, match="the table people does not exist .*create it first with sql_ensure_table"):
        db.insert("people", [{"email": "a@x.com"}])
    with pytest.raises(ValueError, match="does not exist"):
        db.update("people", {"name": "x"}, [{"column": "email", "value": "a"}])
    with pytest.raises(ValueError, match="does not exist"):
        db.select("people")
    assert db.describe() == []                                                                    # nothing was created on the way


def test_values_are_data_never_sql(people):
    nasty = "x'); DROP TABLE people; --"
    people.insert("people", [{"email": nasty, "name": nasty}])
    assert raw(people, "SELECT name FROM people") == [(nasty,)]
    assert people.select("people", where=[{"column": "name", "value": nasty}])["total"] == 1
    people.update("people", {"name": "'; DELETE FROM people; --"}, [{"column": "email", "value": nasty}])
    assert raw(people, "SELECT count(*) FROM people") == [(1,)]


# ---------------------------------------------------------------- select

@pytest.fixture
def filled(people):
    people.insert("people", [{"email": "ann@x.com", "name": "Ann Lee", "age": 30, "score": 2.5},
                             {"email": "bob@y.org", "name": "Bob", "age": 41}, {"email": "cy@x.com", "name": "Cy", "age": 25}])
    return people


def emails(r): return [x["email"] for x in r["rows"]]


def test_rows_are_read_by_conditions(filled):
    assert emails(filled.select("people")) == ["ann@x.com", "bob@y.org", "cy@x.com"]
    assert emails(filled.select("people", where=[{"column": "age", "op": ">", "value": 28}])) == ["ann@x.com", "bob@y.org"]
    assert emails(filled.select("people", where=[{"column": "email", "op": "contains", "value": "@x.com"}, {"column": "age", "op": "<=", "value": 25}])) == ["cy@x.com"]
    assert emails(filled.select("people", where=[{"column": "score", "op": "is_null"}])) == ["bob@y.org", "cy@x.com"]
    assert emails(filled.select("people", where=[{"column": "score", "op": "not_null"}])) == ["ann@x.com"]
    assert emails(filled.select("people", where=[{"column": "name", "value": "Bob"}])) == ["bob@y.org"]
    assert emails(filled.select("people", where=[{"column": "name", "op": "!=", "value": "Bob"}])) == ["ann@x.com", "cy@x.com"]


def test_rows_are_found_by_a_text_search_and_sorted_and_limited(filled):
    assert emails(filled.select("people", search="LEE")) == ["ann@x.com"]
    assert filled.select("people", search="100%")["total"] == 0                                    # % and _ are not wildcards
    r = filled.select("people", order_by="age", descending=True, limit=2)
    assert emails(r) == ["bob@y.org", "ann@x.com"] and (r["total"], r["truncated"]) == (3, True)
    assert filled.select("people", columns=["name"], limit=1)["rows"] == [{"name": "Ann Lee"}]


@pytest.mark.parametrize("args, message", [
    ({"where": [{"column": "nope", "value": 1}]}, "there is no column 'nope'"),
    ({"where": [{"column": "age", "op": "like", "value": 1}]}, "op must be one of"),
    ({"where": [{"column": "age", "value": "x"}]}, "age is integer"),
    ({"where": [{"column": "age"}]}, "needs a value"),
    ({"where": [{"column": "age", "value": 1, "sql": "1=1"}]}, "condition 1 is"),
    ({"where": ["age > 1"]}, "condition 1 is"),
    ({"order_by": "age; DROP TABLE people"}, "cannot order by"),
    ({"columns": ["nope"]}, "there is no column 'nope'"),
    ({"limit": 0}, "limit must be"),
])
def test_a_select_that_is_not_understood_is_refused(filled, args, message):
    with pytest.raises(ValueError, match=message):
        filled.select("people", **args)


def test_a_select_returns_at_most_the_limit(people):
    people.insert("people", [{"email": f"{i:03}@x.com"} for i in range(100)])
    people.insert("people", [{"email": f"{i:03}@y.com"} for i in range(30)])
    assert len(people.select("people")["rows"]) == sql.LIMIT
    r = people.select("people", limit=1000)
    assert len(r["rows"]) == sql.MAX_LIMIT and r["total"] == 130 and r["truncated"]


# ---------------------------------------------------------------- update

def test_rows_are_updated_where_the_conditions_say(filled):
    r = filled.update("people", {"age": 31, "score": 3}, [{"column": "email", "value": "ann@x.com"}])
    assert r["changed"] == 1 and r["rows"][0]["age"] == 31 and r["rows"][0]["score"] == 3
    assert filled.update("people", {"age": 0}, [{"column": "name", "value": "nobody"}]) == {"table": "people", "changed": 0, "rows": []}
    assert filled.update("people", {"age": 1}, [{"column": "email", "op": "contains", "value": "@x.com"}])["changed"] == 2
    assert raw(filled, "SELECT age FROM people WHERE email = 'bob@y.org'") == [(41,)]


@pytest.mark.parametrize("values, where, message", [
    ({}, [{"column": "age", "value": 1}], "values must be an object"),
    ({"age": 1}, [], "needs at least one condition"),
    ({"age": 1}, None, "needs at least one condition"),
    ({"nope": 1}, [{"column": "age", "value": 1}], "no column 'nope'"),
    ({"age": "x"}, [{"column": "age", "value": 1}], "age is integer"),
    ({"age": 1}, [{"column": "nope", "value": 1}], "no column 'nope'"),
])
def test_an_update_without_a_clear_target_is_refused(filled, values, where, message):
    with pytest.raises(ValueError, match=message):
        filled.update("people", values, where)
    assert raw(filled, "SELECT sum(age) FROM people") == [(96,)]


def test_an_update_cannot_break_the_key_and_changes_nothing_then(filled):
    with pytest.raises(ValueError, match="not changed"):
        filled.update("people", {"email": "bob@y.org"}, [{"column": "email", "value": "ann@x.com"}])
    assert emails(filled.select("people")) == ["ann@x.com", "bob@y.org", "cy@x.com"]


def test_an_update_of_too_many_rows_is_refused(people):
    people.insert("people", [{"email": f"{i:03}@x.com", "age": 1} for i in range(100)])
    people.insert("people", [{"email": "z@x.com", "age": 1}])
    with pytest.raises(ValueError, match="match 101 rows"):
        people.update("people", {"age": 2}, [{"column": "age", "value": 1}])
    assert raw(people, "SELECT sum(age) FROM people") == [(101,)]


# ---------------------------------------------------------------- the tools

def test_the_tools_are_the_five_operations_and_nothing_else(db):
    t = sql.make_tools(db)
    assert tuple(t) == sql.TOOL_NAMES and set(sql.WRITE_TOOLS) <= set(t)
    assert not [n for n in t if "delete" in n or "drop" in n or "query" in n or "execute" in n]


def test_the_tools_check_their_input_before_the_database_is_touched(db):
    t = sql.make_tools(db)
    with pytest.raises(ValueError, match="missing field 'columns'"):
        use(t, "sql_ensure_table", table="x")
    with pytest.raises(ValueError, match="unknown field 'query'"):
        use(t, "sql_select", table="x", query="select 1")
    with pytest.raises(ValueError, match="field 'rows' must be array"):
        use(t, "sql_insert", table="x", rows="a")
    with pytest.raises(ValueError, match="does not exist"):
        use(t, "sql_select", table="x")


def test_the_tools_work_end_to_end(db):
    t = sql.make_tools(db)
    first = use(t, "sql_describe")
    assert (first["exists"], first["tables"]) == (False, []) and "does not exist yet" in first["note"] and first["database"] == db.label
    assert not db.path.exists()                                                       # looking never makes the file
    made = use(t, "sql_ensure_table", table="people", columns=PEOPLE, key=["email"])
    assert made["created"] is True and use(t, "sql_ensure_table", table="people", columns=PEOPLE, key=["email"])["created"] is False
    assert use(t, "sql_insert", table="people", rows=[{"email": "a@x.com"}, {"email": "a@x.com"}], key=["email"])["skipped"] == 1
    assert use(t, "sql_update", table="people", values={"name": "Ann"}, where=[{"column": "email", "value": "a@x.com"}])["changed"] == 1
    assert use(t, "sql_select", table="people", search="ann")["rows"] == [{"email": "a@x.com", "name": "Ann", "age": None, "score": None}]


# ---------------------------------------------------------------- the database itself

def test_the_database_is_checked_first_and_made_only_by_creating_a_table(db):
    t = sql.make_tools(db)
    assert db.exists() is False and use(t, "sql_describe")["exists"] is False
    for name, args in (("sql_select", {}), ("sql_insert", {"rows": [{"email": "a@x.com"}]}),
                       ("sql_update", {"values": {"name": "A"}, "where": [{"column": "email", "value": "a"}]})):
        with pytest.raises(ValueError, match="does not exist"):
            use(t, name, table="people", **args)
    assert not db.path.exists()                                                      # none of that left an empty database behind
    use(t, "sql_ensure_table", table="people", columns=PEOPLE, key=["email"])
    after = use(t, "sql_describe")
    assert db.path.is_file() and after["exists"] is True and "note" not in after and [x["table"] for x in after["tables"]] == ["people"]


# ---------------------------------------------------------------- a role limited to some tables

def test_a_role_that_names_its_tables_can_use_only_those(db):
    db.ensure_table("secrets", [{"name": "v", "type": "text"}])
    t = sql.make_tools(db, ("people", "codes"))
    assert use(t, "sql_ensure_table", table="people", columns=PEOPLE, key=["email"])["created"] is True
    assert use(t, "sql_ensure_table", table="codes", columns=[{"name": "code", "type": "text"}])["created"] is True      # may make its own tables
    assert [x["table"] for x in use(t, "sql_describe")["tables"]] == ["codes", "people"]                                           # and sees only those
    for name, args in (("sql_select", {}), ("sql_insert", {"rows": [{"v": "x"}]}), ("sql_update", {"values": {"v": "x"}, "where": [{"column": "v", "value": "a"}]}),
                       ("sql_ensure_table", {"columns": [{"name": "v", "type": "text"}]})):
        with pytest.raises(ValueError, match="works only on the table.*people, codes.*'secrets'"):
            use(t, name, table="secrets", **args)
    assert raw(db, "SELECT count(*) FROM secrets") == [(0,)]
    assert all("works only on the table(s): people, codes" in x.description for x in t.values())
    assert [x["table"] for x in use(sql.make_tools(db), "sql_describe")["tables"]] == ["codes", "people", "secrets"]                # without `table`: any


def test_the_table_field_of_a_skill_is_checked():
    s = skills.parse(SKILL.format(extra="database: p.db\ntable: people, codes\n"))
    assert s.table == ("people", "codes") and skills.parse(SKILL.format(extra="database: p.db\n")).table == ()
    assert skills.describe(s)["table"] == ["people", "codes"] and "works only on the table(s) `people`, `codes`" in "\n".join(skills._role_section(s))
    with pytest.raises(ValueError, match="table name 'People'"):
        skills.parse(SKILL.format(extra="database: p.db\ntable: People\n"))
    with pytest.raises(ValueError, match="once, at most 10"):
        skills.parse(SKILL.format(extra="database: p.db\ntable: a, a\n"))
    with pytest.raises(ValueError, match="only a sql skill has a database, a connection or a table"):
        skills.parse(SKILL.format(extra="database: p.db\ntable: a\n").replace("kind: sql", "kind: llm"))


def test_a_sql_agent_whose_skill_names_a_table_is_refused_the_others(works, monkeypatch):
    skills.save_user({"name": "people_only", "runnable": "bootagents.sql_worker:SQLWorker", "kind": "sql", "database": "t.db", "table": "people",
                      "description": "d", "use_when": "u", "avoid_when": "a", "asks_user": "never", "input": "i", "output": "o"}, "Keep people.")
    try:
        script(monkeypatch, tc("sql_ensure_table", table="people", columns=PEOPLE, key=["email"]), tc("sql_ensure_table", table="other", columns=PEOPLE), text("done"))
        job = job_for("people_only", "x")
        agent = SQLAgent("people_only", 9400)
        agent.max_steps = 10
        assert work(agent, job).text == "done"
        first, second = tool_results(job)
        assert json.loads(first["content"])["created"] is True and second.get("is_error") and "works only on the table(s) people" in second["content"]
    finally:
        skills.delete_user("people_only")


# ---------------------------------------------------------------- where the database is

def test_a_database_is_a_plain_file_name_in_the_work_area(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "w"))
    assert sql.database_path("testdb.db") == tmp_path / "w" / "testdb.db"
    for bad in ("../x.db", "a/b.db", "", "/etc/x"):
        with pytest.raises(ValueError, match="must be a file name"):
            sql.database_path(bad)


# ---------------------------------------------------------------- the skill

SKILL = ("---\nname: x\nrunnable: bootagents.sql_worker:SQLWorker\ninput: i\noutput: o\ndescription: d\nuse_when: u\n"
         "avoid_when: a\nasks_user: never\nkind: sql\n{extra}---\nYou keep people.\n")


def test_the_standard_sql_role_uses_the_test_database():
    s = skills.get("sql")
    assert (s.kind, s.database, s.spawnable) == ("sql", "testdb.db", True)
    assert not hasattr(s, "tables") and "delete" not in s.description.lower().replace("cannot delete", "")
    assert sorted(n for n, k in skills.load().items() if k.kind == "sql") == ["sql"]               # the other sql roles are gone


def test_a_sql_skill_names_only_its_database():
    s = skills.parse(SKILL.format(extra="database: people.db\n"))
    assert (s.kind, s.database) == ("sql", "people.db")                                         # no ## Tables section needed
    with pytest.raises(ValueError, match="must be a file name"):
        skills.parse(SKILL.format(extra=""))
    with pytest.raises(ValueError, match="must be a file name"):
        skills.parse(SKILL.format(extra="database: ../people.db\n"))
    with pytest.raises(ValueError, match="not both"):
        skills.parse(SKILL.format(extra="database: p.db\nconnection: db_url\n"))
    with pytest.raises(ValueError, match="only a sql skill has a database"):
        skills.parse(SKILL.format(extra="database: p.db\n").replace("kind: sql", "kind: llm"))


def test_the_planning_document_lists_the_database_and_the_tools():
    doc = skills.catalog_markdown()
    assert "| sql |" in doc and "- **Database:** `testdb.db` (SQLite)" in doc
    assert "- **Tools:** `sql_describe`, `sql_ensure_table`, `sql_select`, `sql_export`, `sql_insert`, `sql_update`" in doc


# ---------------------------------------------------------------- the agent

@pytest.fixture
def works(monkeypatch, tmp_path):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path))
    return tmp_path / "testdb.db"


def test_the_worker_factory_builds_a_sql_agent():
    assert type(SQLWorker.from_argv(["sql", "9400"])) is SQLAgent and issubclass(SQLAgent, LLMAgent)


def test_the_model_is_offered_the_five_tools_and_nothing_else_to_reach_the_database(works, monkeypatch):
    seen = script(monkeypatch, text("ok"))
    work(SQLAgent("sql", 9400), job_for("sql", "what do we have?"))
    assert [t["name"] for t in seen[0][1]] == ["ask_user", *sql.TOOL_NAMES, "attach_file"]


def test_the_model_creates_inserts_reads_and_updates_through_the_tools(works, monkeypatch):
    script(monkeypatch, tc("sql_describe"),
           tc("sql_ensure_table", table="contacts", columns=[{"name": "email", "type": "text"}, {"name": "phone", "type": "text"}], key=["email"]),
           tc("sql_insert", table="contacts", rows=[{"email": "ann@example.com"}], key=["email"]),
           tc("sql_insert", table="contacts", rows=[{"email": "ann@example.com"}], key=["email"]),
           tc("sql_update", table="contacts", values={"phone": "555"}, where=[{"column": "email", "value": "ann@example.com"}]),
           tc("sql_select", table="contacts"), text("done"))
    job = job_for("sql", "save ann, key email")
    agent = SQLAgent("sql", 9400)
    agent.max_steps = 10
    assert work(agent, job).text == "done"
    out = [json.loads(b["content"]) for b in tool_results(job)]
    assert out[0]["tables"] == [] and out[0]["exists"] is False and out[1]["created"] is True
    assert (out[2]["inserted"], out[3]["inserted"], out[3]["skipped"]) == (1, 0, 1)
    assert out[4]["changed"] == 1 and out[5]["rows"] == [{"email": "ann@example.com", "phone": "555"}]
    assert sqlite3.connect(works).execute("SELECT email, phone FROM contacts").fetchall() == [("ann@example.com", "555")]


def test_a_tool_that_does_not_exist_cannot_be_called_and_bad_input_is_an_error_the_model_can_recover_from(works, monkeypatch):
    script(monkeypatch, tc("sql_delete", table="t"), tc("sql_query", sql="DROP TABLE t"), tc("sql_insert", table="nope", rows=[{"a": 1}]),
           tc("sql_select", table="t", where="1=1"), text("recovered"))
    job = job_for("sql", "x")
    assert work(SQLAgent("sql", 9400), job).text == "recovered"
    bad = tool_results(job)
    assert [b.get("is_error") for b in bad] == [True, True, True, True]
    assert "unknown tool 'sql_delete'" in bad[0]["content"] and "unknown tool 'sql_query'" in bad[1]["content"]
    assert "the table nope does not exist" in bad[2]["content"] and "field 'where' must be array" in bad[3]["content"]
    assert not works.exists() or sqlite3.connect(works).execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)


# ---------------------------------------------------------------- real processes

def test_a_sql_agent_process_creates_inserts_and_reads(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    ensure = '[use: sql_ensure_table {"table": "contacts", "columns": [{"name": "email", "type": "text"}, {"name": "name", "type": "text"}], "key": ["email"]}]'
    r, lines = run_agent("sql", "Make the table " + ensure, tmp_path, monkeypatch, runnable=SQLWorker)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED and "sql_ensure_table returned" in "\n".join(r["artifacts"])
    assert any(l.startswith("[sql] tool sql_ensure_table") for l in lines)
    r, _ = run_agent("sql", 'Add Ann [use: sql_insert {"table": "contacts", "rows": [{"email": "ann@example.com", "name": "Ann Lee"}], "key": ["email"]}]',
                     tmp_path, monkeypatch, runnable=SQLWorker)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED
    r, _ = run_agent("sql", 'Find her [use: sql_select {"table": "contacts", "search": "ANN"}]', tmp_path, monkeypatch, runnable=SQLWorker)
    assert r["state"] == TaskState.TASK_STATE_COMPLETED and "ann@example.com" in "\n".join(r["artifacts"])
    db = sqlite3.connect(tmp_path / "works" / "testdb.db")
    assert db.execute("SELECT name, email FROM contacts").fetchall() == [("Ann Lee", "ann@example.com")]
    db.close()
