"""Type 5, SQLAgent: an LLM agent that reads and writes a SQL database through the tables its skill describes.

The skill (`kind: sql`, `database: <file>`) describes its tables in a `## Tables` section of its body (see functions.sql).
From that this agent builds one tool per table and allowed operation (`contacts_find`, `contacts_add`, `contacts_update`,
`contacts_delete`) and offers them to the model next to any `tools:` the skill lists. The model never writes SQL: it fills in
the typed fields of a tool, every value is a bound parameter and an operation the skill does not allow has no tool. The
conversation, steps cap, questions to the human and errors are LLMAgent's."""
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
        return sql.make_tools(sql.database_file(s), s.tables)         # the file, or the one the connection credential names

    def extra_tools(self, job):
        return [t.spec() for t in self.sql_tools.values()]

    async def run_call(self, job, up, call):
        if call.name in self.sql_tools:
            return await self.run_tool(up, self.sql_tools[call.name], call)
        return await super().run_call(job, up, call)
