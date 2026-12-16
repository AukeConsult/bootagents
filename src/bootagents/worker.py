"""The standard agent process. Started on demand by its caller:
    python -m bootagents.worker <role> <port> [--depth N] [--budget N] [--parent-port P]
It reads the role's `kind` from the skill catalog (src/skills) and runs as that type of agent:
plain (a Python function, no LLM), llm (an LLM conversation with tools), loop (an LLM loop that can start sub-agents),
repeat (runs a worker role until a checker role says the task is done), or api and files (the connectors: one call to one
configured API or file store, no LLM). The other two types run in their own executables:
bootagents.sql_worker (sql: an LLM that reads and writes the SQL tables its skill describes) and bootagents.web_worker (web: an
LLM that reads web pages and searches the web); both are this class with a different `kinds`. The lifecycle (Agent) and the
base classes (PlainAgent, LLMAgent, LoopAgent, RepeatAgent, SQLAgent, WebAgent, ConnectorAgent) live in functions.core."""
import skills
from functions.core.runnable import Runnable


class Worker(Runnable):
    """Entry point for every agent process; builds the agent that matches the role's kind."""
    default_role: str | None = None
    default_port: int | None = None
    kinds: tuple[str, ...] = ("plain", "llm", "loop", "repeat", "api", "files")   # the kinds of role this runnable (this build) can run

    @classmethod
    def agent_class(cls, kind: str):
        # imported here, not at the top: the sql and web classes (and what they need) exist only in their own builds
        if kind not in cls.kinds:
            raise SystemExit(f"{cls.__module__}:{cls.__name__} runs {'/'.join(cls.kinds)} roles, not a {kind} role: "
                             f"start a {kind} role through the runnable its skill names ({skills.KIND_RUNNABLE.get(kind, 'none')})")
        if kind == "plain":
            from functions.core.plain_agent import PlainAgent as agent
        elif kind == "llm":
            from functions.core.llm_agent import LLMAgent as agent
        elif kind == "loop":
            from functions.core.loop_agent import LoopAgent as agent
        elif kind == "repeat":
            from functions.core.repeat_agent import RepeatAgent as agent
        elif kind == "sql":
            from functions.core.sql_agent import SQLAgent as agent
        elif kind == "api":
            from functions.core.api_agent import APIAgent as agent
        elif kind == "files":
            from functions.core.file_agent import FileStoreAgent as agent
        else:
            from functions.core.web_agent import WebAgent as agent
        return agent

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
