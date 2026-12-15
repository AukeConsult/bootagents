"""The root agent (port 9300): a Worker that runs under the 'lead' skill, so it plans, delegates and merges.
Everything else about its behaviour is the standard agent lifecycle in functions.core (Agent and the three agent types)."""
from bootagents.worker import Worker
from functions import ports

class Lead(Worker):
    default_role, default_port = "lead", ports.preferred("lead")           # 9300, or BOOTAGENTS_LEAD_PORT

main = Lead.main

if __name__ == "__main__":
    main()
