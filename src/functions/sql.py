"""Tables described in a skill file, and the tools generated from those descriptions (the `sql` agent type).

A `sql` skill describes its tables in a `## Tables` section of its body, which the model reads as part of its instructions
and this module reads as the definition:

    ## Tables

    ### contacts
    People we know. One row per person.        <- the table's description (any number of lines)
    Allow: find, add, update                   <- operations the agent may do: find, add, update, delete (default: find)

    - name (text, required): full name         <- a column: name (type[, flags]): description
    - email (text): email address                 type is text, integer or number; flags are required and key
    - age (integer)

Every table has a key that `update` and `delete` select a row by: the column flagged `key` (text or integer), or else an
`id` integer column that the database numbers. The tables are created in the SQLite file if they are missing.

The model never writes SQL. For each table and each operation it is allowed, `make_tools` builds one tool with a typed
schema (`contacts_find`, `contacts_add`, `contacts_update`, `contacts_delete`). Table and column names come only from the
description (checked against NAME, then quoted); every value is a bound parameter; the tools run through `functions.tools`,
which validates the input against the schema first, so an unknown field, a wrong type or a missing required field never
reaches the database. An operation that is not allowed has no tool, so it cannot be named."""
import re, sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from functions import vault
from functions.env import works_dir
from functions.tools import Tool

NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")             # table and column names
FILE = re.compile(r"\w[\w.-]{0,63}")                   # the database file name: no folders
TYPES = {"text": ("TEXT", "string"), "integer": ("INTEGER", "integer"), "number": ("REAL", "number")}
FLAGS = ("required", "key")
OPS = ("find", "add", "update", "delete")
RESERVED = ("limit", "search", "rowid")                 # fields of the find tool and SQLite's row number: not column names
LIMIT, MAX_LIMIT = 20, 100                              # rows `find` returns by default, and at most
IMPLICIT = "row number, given by the database"
BULLET = re.compile(r"-\s+(\w+)\s*\(([^)]*)\)\s*(?::\s*(.*))?")


@dataclass(frozen=True)
class Column:
    name: str
    type: str                       # text | integer | number
    description: str = ""
    required: bool = False
    key: bool = False
    implicit: bool = False          # the `id` column added when the description declares no key


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]     # every column, the key first when it is the implicit id
    allow: tuple[str, ...]

    @property
    def key(self) -> Column:
        return next(c for c in self.columns if c.key)

    @property
    def fields(self) -> tuple[Column, ...]:
        """The columns other than the key."""
        return tuple(c for c in self.columns if not c.key)


# ---------------------------------------------------------------- the description

def database_path(name: str) -> Path:
    """Where a skill's database file is: in the work area, under a plain file name (never a path)."""
    if not FILE.fullmatch(name):
        raise ValueError(f"database {name!r} must be a file name: letters, digits, dots, dashes, underscores")
    return works_dir() / name


CONNECTION = re.compile(r"sqlite:///(.+)")


def connection_path(url: str, name: str) -> Path:
    """The SQLite file a connection string names: `sqlite:///<file>` (a relative file is in the work area, an absolute one is
    where it says). Other kinds of database are not supported yet. The error names the credential, never the value."""
    m = CONNECTION.fullmatch(url.strip())
    if not m:
        raise ValueError(f"the credential {name} must be a connection string of the form sqlite:///<file> "
                         "(only SQLite is supported for now)")
    path = Path(m.group(1))
    return path if path.is_absolute() else works_dir() / path


def database_file(skill) -> Path:
    """Where a sql skill's database is: its `database` file in the work area, or the file its `connection` credential names."""
    if not skill.connection:
        return database_path(skill.database)
    with vault.scope([skill.connection]):
        return connection_path(vault.get(skill.connection), skill.connection)


def parse_tables(text: str) -> tuple[Table, ...]:
    """The tables described under `## Tables` in a skill's body (none if it has no such section). Raises ValueError saying
    which table or column is wrong."""
    m = re.search(r"^##[ \t]+Tables[ \t]*$", text, re.M | re.I)
    if not m:
        return ()
    section = text[m.end():]
    if end := re.search(r"^##[ \t]", section, re.M):
        section = section[:end.start()]
    tables = tuple(_table(block) for block in re.split(r"^###[ \t]+", section, flags=re.M)[1:])
    names = [t.name for t in tables]
    if len(set(names)) != len(names):
        raise ValueError("a table is described twice")
    return tables


def _table(block: str) -> Table:
    lines = block.strip().splitlines()
    name = lines[0].strip()
    if not NAME.fullmatch(name):
        raise ValueError(f"table name {name!r} must be lower case letters, digits and underscores, starting with a letter")
    description, columns, allow = [], [], None
    for line in map(str.strip, lines[1:]):
        if not line:
            continue
        if bullet := BULLET.fullmatch(line):
            columns.append(_column(name, bullet))
        elif a := re.fullmatch(r"allow\s*:\s*(.*)", line, re.I):
            allow = tuple(x.strip().lower() for x in a.group(1).split(",") if x.strip())
        elif columns:
            raise ValueError(f"table {name}: cannot read {line!r}; a column is written '- name (type, flags): description'")
        else:
            description.append(line)
    if not columns:
        raise ValueError(f"table {name} has no columns")
    names = [c.name for c in columns]
    if len(set(names)) != len(names):
        raise ValueError(f"table {name}: a column is described twice")
    keys = [c for c in columns if c.key]
    if len(keys) > 1:
        raise ValueError(f"table {name}: only one column can be the key")
    if keys and keys[0].type == "number":
        raise ValueError(f"table {name}: the key column {keys[0].name} must be text or integer")
    if not keys:
        if "id" in names:
            raise ValueError(f"table {name}: `id` is the number the database gives each row; flag your column "
                             "`key` or call it something else")
        columns.insert(0, Column("id", "integer", IMPLICIT, key=True, implicit=True))
    allow = allow or ("find",)
    if bad := [a for a in allow if a not in OPS]:
        raise ValueError(f"table {name}: cannot allow {', '.join(bad)}; the operations are {', '.join(OPS)}")
    if len(columns) < 2:
        raise ValueError(f"table {name} needs a column besides its key")
    return Table(name, " ".join(description), tuple(columns), tuple(dict.fromkeys(allow)))


def _column(table: str, m: re.Match) -> Column:
    name, (kind, *flags) = m.group(1), [p.strip().lower() for p in m.group(2).split(",")]
    if not NAME.fullmatch(name) or name in RESERVED:
        raise ValueError(f"table {table}: column name {name!r} must be lower case letters, digits and underscores "
                         f"(and not {', '.join(RESERVED)})")
    if kind not in TYPES:
        raise ValueError(f"table {table}, column {name}: the type must be one of {', '.join(TYPES)}, not {kind!r}")
    if bad := [f for f in flags if f not in FLAGS]:
        raise ValueError(f"table {table}, column {name}: unknown flag {bad[0]!r}; the flags are {', '.join(FLAGS)}")
    return Column(name, kind, (m.group(3) or "").strip(), "required" in flags, "key" in flags)


# ---------------------------------------------------------------- the database

def _q(name: str) -> str:
    return '"' + name + '"'              # names were checked against NAME, so there is nothing to escape


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def connect(path: Path, tables: tuple[Table, ...]) -> sqlite3.Connection:
    """Open the database, creating any table that is missing, and check that each table has the described columns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        for t in tables:
            defs = []
            for c in t.columns:
                d = f"{_q(c.name)} {TYPES[c.type][0]}"
                if c.key: d += " PRIMARY KEY" + (" NOT NULL" if c.type == "text" else "")
                elif c.required: d += " NOT NULL"
                defs.append(d)
            db.execute(f"CREATE TABLE IF NOT EXISTS {_q(t.name)} ({', '.join(defs)})")
            have = {r["name"] for r in db.execute(f"PRAGMA table_info({_q(t.name)})")}
            if missing := [c.name for c in t.columns if c.name not in have]:
                raise ValueError(f"table {t.name} in {path.name} has no column {', '.join(missing)}: the description "
                                 "and the database disagree")
    except Exception:
        db.close()
        raise
    return db


def _row(db, t: Table, where: str, params) -> dict | None:
    r = db.execute(f"SELECT * FROM {_q(t.name)} WHERE {where}", params).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- the tools

def _prop(c: Column) -> dict:
    return {"type": TYPES[c.type][1], "description": c.description or c.name}


def _schema(props: dict, required=()) -> dict:
    return {"type": "object", "properties": props, "required": list(required)}


def make_tools(path: Path, tables: tuple[Table, ...]) -> dict[str, Tool]:
    """The tools for these tables, by name: one per table and operation that the description allows."""
    tools = {}
    for t in tables:
        for op in t.allow:
            tool = _BUILD[op](path, tables, t)
            tools[tool.name] = tool
    return tools


def _find(path, tables, t: Table) -> Tool:
    def find(**args):
        limit = args.pop("limit", LIMIT)
        if limit < 1:
            raise ValueError("limit must be at least 1")
        search = args.pop("search", None)
        where, params = [f"{_q(k)} = ?" for k in args], list(args.values())
        if search is not None:
            texts = [c for c in t.columns if c.type == "text"]
            if not texts:
                raise ValueError(f"the {t.name} table has no text column to search; match a column value instead")
            where.append("(" + " OR ".join(f"{_q(c.name)} LIKE ? ESCAPE '\\'" for c in texts) + ")")
            params += [_like(search)] * len(texts)
        sql = f"SELECT * FROM {_q(t.name)}" + (" WHERE " + " AND ".join(where) if where else "")
        with closing(connect(path, tables)) as db:
            return [dict(r) for r in db.execute(f"{sql} ORDER BY {_q(t.key.name)} LIMIT ?", params + [min(limit, MAX_LIMIT)])]
    props = {c.name: _prop(c) for c in t.columns}
    props["search"] = {"type": "string", "description": "text to look for in any text column (case-insensitive)"}
    props["limit"] = {"type": "integer", "description": f"most rows to return (default {LIMIT}, at most {MAX_LIMIT})"}
    return Tool(f"{t.name}_find", f"Find rows in the {t.name} table. {t.description} Give column values to match exactly "
                f"and/or `search` for text. Returns a JSON list of rows, ordered by {t.key.name}.".replace("  ", " "),
                _schema(props), find)


def _add(path, tables, t: Table) -> Tool:
    def add(**args):
        names = list(args)
        sql = (f"INSERT INTO {_q(t.name)} ({', '.join(map(_q, names))}) VALUES ({', '.join('?' * len(names))})"
               if names else f"INSERT INTO {_q(t.name)} DEFAULT VALUES")
        with closing(connect(path, tables)) as db, db:
            try: cur = db.execute(sql, list(args.values()))
            except sqlite3.IntegrityError as e: raise ValueError(f"not added: {e}") from None
            return _row(db, t, "rowid = ?", (cur.lastrowid,))
    given = [c for c in t.columns if not c.implicit]                    # the database numbers the implicit id itself
    required = [c.name for c in given if c.required or (c.key and c.type == "text")]
    return Tool(f"{t.name}_add", f"Add a row to the {t.name} table. {t.description} Returns the new row.".replace("  ", " "),
                _schema({c.name: _prop(c) for c in given}, required), add)


def _update(path, tables, t: Table) -> Tool:
    key = t.key.name
    def update(**args):
        value = args.pop(key)
        if not args:
            raise ValueError(f"give at least one column to change besides {key}")
        sets = ", ".join(f"{_q(k)} = ?" for k in args)
        with closing(connect(path, tables)) as db, db:
            try: changed = db.execute(f"UPDATE {_q(t.name)} SET {sets} WHERE {_q(key)} = ?", [*args.values(), value]).rowcount
            except sqlite3.IntegrityError as e: raise ValueError(f"not changed: {e}") from None
            if not changed:
                raise ValueError(f"there is no {t.name} row with {key} {value!r}")
            return _row(db, t, f"{_q(key)} = ?", (value,))
    props = {t.key.name: {**_prop(t.key), "description": f"which row to change: its {key}"}}
    props.update({c.name: _prop(c) for c in t.fields})
    return Tool(f"{t.name}_update", f"Change columns of one row of the {t.name} table, chosen by its {key}. Only the columns "
                f"you give are changed. Returns the changed row.", _schema(props, [key]), update)


def _delete(path, tables, t: Table) -> Tool:
    key = t.key.name
    def delete(**args):
        with closing(connect(path, tables)) as db, db:
            if not db.execute(f"DELETE FROM {_q(t.name)} WHERE {_q(key)} = ?", [args[key]]).rowcount:
                raise ValueError(f"there is no {t.name} row with {key} {args[key]!r}")
            return {"deleted": args[key]}
    props = {key: {**_prop(t.key), "description": f"which row to delete: its {key}"}}
    return Tool(f"{t.name}_delete", f"Delete one row of the {t.name} table, chosen by its {key}. This cannot be undone.",
                _schema(props, [key]), delete)


_BUILD = {"find": _find, "add": _add, "update": _update, "delete": _delete}
