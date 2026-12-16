"""Type 1, PlainAgent: no LLM. A standard Python function wrapped in the agent lifecycle."""
import skills
from functions import agents, properties, tools, trace
from functions.core.agent import Agent, Done


class PlainAgent(Agent):
    """Base class of every plain agent. Runs the Python function named by the skill's `handler` (a function registered
    in functions.tools, normally in src/handlers) on the task text and returns what it returns: read or update a
    database, process the input, call a service. A JSON task supplies the function's arguments; plain text goes into its
    single required string field."""
    about = agents.about("plain")
    declares = properties.Plain                 # what it needs and accepts, with the defaults

    async def work(self, job, up):
        s = skills.get(self.role)
        t = tools.resolve_handler(s.handler)
        await self.say(up, f"running {s.handler}")
        args = tools.args_from_task(t, job.task.text)
        out = await tools.run(t, args)
        trace.write(self.role, job.task.id, "tool", name=t.name, input=args, output=out, error=False)
        return Done(out)
