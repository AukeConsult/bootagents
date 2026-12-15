"""The standard agent process. Started on demand by its caller:
    python -m bootagents.worker <role> <port> [--depth N] [--budget N] [--parent-port P]
The lifecycle (intake, run, spawn sub-agents, finish) lives in functions.agent.Agent; the role comes from src/skills."""
from functions.agent import Agent

class Worker(Agent):
    def child_runnable(self): return Worker       # sub-agents are started as more Workers

main = Worker.main

if __name__ == "__main__":
    main()
