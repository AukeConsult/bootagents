"""Type 5, SQLAgent: an LLM agent that is a general SQL interface: it reads, inserts and updates rows of its database from
instructions in words.

The skill (`kind: sql`, `database: <file>` or `connection: <credential>`) only names the database. The agent offers the model five
typed tools over it (`sql_describe`, `sql_ensure_table`, `sql_select`, `sql_insert`, `sql_update`; see functions.sql) next to any
`tools:` the skill lists. The model turns the instruction, or a SQL statement it was given, into calls of those tools; it never
writes SQL itself: names are checked, values are bound parameters, a table is only created when it is missing, and a row is only
inserted again when the instruction names no key. A skillset that denies `sql_insert` and `sql_update` makes the role read only.
The conversation, steps cap, questions to the human and errors are LLMAgent's."""
import functools
import skills
from functions import agents, sql
from functions.core.llm_agent import LLMAgent


class SQLAgent(LLMAgent):
    """Base class of every sql agent (see the module docstring)."""
    about = agents.about("sql")

    @functools.cached_property
    def sql_tools(self) -> dict:
        s = skills.get(self.role)
        return sql.make_tools(sql.SQLite(sql.database_file(s)), s.table or None)     # the file, or the one the connection credential names

    def extra_tools(self, job):
        return [t.spec() for t in self.sql_tools.values()]

    async def run_call(self, job, up, call):
        if call.name in self.sql_tools:
            return await self.run_tool(up, self.sql_tools[call.name], call)
        return await super().run_call(job, up, call)
