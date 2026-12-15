"""The standard agent process. Started on demand by its caller:
    python -m bootagents.worker <role> <port> [--depth N] [--budget N] [--parent-port P]
It reads the role's `kind` from the skill catalog (src/skills) and runs as that type of agent:
plain (a Python function, no LLM), llm (an LLM conversation with tools) or loop (an LLM loop that can start sub-agents).
The lifecycle and the three types live in functions.agent."""
import skills
from functions.agent import LLMAgent, LoopAgent, PlainAgent
from functions.runnable import Runnable


class Worker(Runnable):
    """Entry point for every agent process; builds the agent that matches the role's kind."""
    default_role: str | None = None
    default_port: int | None = None

    @classmethod
    def agent_class(cls, kind: str):
        return {"plain": PlainAgent, "llm": LLMAgent, "loop": WorkerLoop}[kind]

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


class WorkerLoop(LoopAgent):
    def child_runnable(self): return Worker       # sub-agents are started as more Workers


main = Worker.main

if __name__ == "__main__":
    main()
