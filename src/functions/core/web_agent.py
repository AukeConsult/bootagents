"""Type 6, WebAgent: an LLM agent that reads web pages and, if its skill names a search provider, searches the web.

The skill (`kind: web`) says which `sites` it may read (domains, or `*` for any public site), optionally which `search`
provider it may use (needs that provider's key among its credentials) and how many web `max_requests` one task may make. From
that this agent builds the tools of functions.web (`web_fetch`, `web_tables`, and `web_search`) and offers them to the model
next to any `tools:` the skill lists. Every request goes through the locked-down fetcher there: allowed sites, public addresses
only, robots.txt, paced, size-limited. The agent only reads; what it returns is untrusted text from the internet. The
conversation, step cap, questions to the human and errors are LLMAgent's."""
import functools
import skills
from functions import agents, web
from functions.core.llm_agent import LLMAgent
from functions.core.agent import Result


class WebAgent(LLMAgent):
    """Base class of every web agent (see the module docstring)."""
    about = agents.about("web")
    max_steps = 10                      # a few searches and reads, then the answer

    @functools.cached_property
    def web_tools(self) -> dict:
        s = skills.get(self.role)
        return web.make_tools(web.Fetcher(s.sites), s.search or None)

    def extra_tools(self, job):
        return [t.spec() for t in self.web_tools.values()]

    async def run_call(self, job, up, call):
        if call.name not in self.web_tools:
            return await super().run_call(job, up, call)
        limit = skills.get(self.role).max_requests
        job.requests += 1
        if job.requests > limit:
            return Result(f"request limit reached: at most {limit} web requests per task. Answer with what you have.", error=True)
        return await self.run_tool(up, self.web_tools[call.name], call)
