"""The context agent (port 9500): a standing LLM agent that runs under the 'context' skill and writes the running summary of
a task. The monitor page sends it the goal, the context so far and what just happened after each step of a task (see
functions.context), and adds the answer to the session as a `context` step. `bootagents-server` starts it.
    python -m bootagents.context [role] [port]
It is a LLMAgent that cannot ask the human a question or attach a file: a summary is written from what it is given."""
from bootagents.worker import Worker
from functions import ports
from functions.core.llm_agent import LLMAgent


class ContextAgent(LLMAgent):
    can_ask = False
    can_attach = False


class Context(Worker):
    default_role, default_port = "context", ports.preferred("context")   # 9500, or BOOTAGENTS_CONTEXT_PORT

    @classmethod
    def agent_class(cls, kind: str):
        return ContextAgent


main = Context.main

if __name__ == "__main__":
    main()
