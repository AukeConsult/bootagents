"""A dummy top-level plain agent (port 9400): a PlainAgent with no LLM that runs under the 'dummy' skill, which echoes
its task back (handlers.dummy:dummy_echo). It shows the shape of a standalone plain agent: copy it, point the skill's
`handler` at your own function in src/handlers, and rename.
    python -m bootagents.dummy [role] [port]"""
from functions import ports
from functions.core.plain_agent import PlainAgent


class Dummy(PlainAgent):
    default_role, default_port = "dummy", ports.preferred("dummy")         # 9400, or BOOTAGENTS_DUMMY_PORT


main = Dummy.main

if __name__ == "__main__":
    main()
