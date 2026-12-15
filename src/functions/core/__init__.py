"""The core base classes, one module each:
  runnable      Runnable: anything that runs as its own process
  agent         Agent(Runnable): the A2A lifecycle, plus Job, Done, Pause, Result
  plain_agent   PlainAgent(Agent): runs a Python function, no LLM
  llm_agent     LLMAgent(Agent): an LLM conversation with tools
  loop_agent    LoopAgent(LLMAgent): an LLM loop that can start sub-agents
Everything else in `functions` is a helper they use (llm, tools, serve, task, registry). Import from the modules
directly, e.g. `from functions.core.runnable import Runnable`."""
