"""The standard agent process. Started on demand by its caller:
    python -m bootagents.worker <role> <port> [--depth N] [--budget N] [--parent-port P]
It reads the role's `kind` from the skill catalog (src/skills) and runs as that type of agent:
plain (a Python function, no LLM), llm (an LLM conversation with tools) or loop (an LLM loop that can start sub-agents).
The lifecycle (Agent) and the three base classes (PlainAgent, LLMAgent, LoopAgent) live in functions.core."""
import skills
from functions.core.llm_agent import LLMAgent
from functions.core.loop_agent import LoopAgent
from functions.core.plain_agent import PlainAgent
from functions.core.runnable import Runnable


class Worker(Runnable):
    """Entry point for every agent process; builds the agent that matches the role's kind."""
    default_role: str | None = None
    default_port: int | None = None

    @classmethod
    def agent_class(cls, kind: str):
        return {"plain": PlainAgent, "llm": LLMAgent, "loop": LoopAgent}[kind]

    @classmethod
    def from_argv(cls, argv):
        p = cls.context_parser()
        p.add_argument("role", nargs="?", default=cls.default_role)
        p.add_argument("port", nargs="?", type=int, default=cls.default_port)
        a = p.parse_args(argv)
        if a.role is None or a.port is None: p.error("role and port are required")
        return cls.agent_class(skills.get(a.role).kind)(a.role, a.port, a.depth, a.budget, a.parent_port)

    def run(self):        # never called: from_argv returns the agent itself, not a Worker
        raise NotImplementedError


main = Worker.main

if __name__ == "__main__":
    main()
