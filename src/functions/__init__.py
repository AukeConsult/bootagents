"""Shared core libraries: LLM helpers, A2A server/client helpers, agent registry."""
from functions import env

env.load()      # first of all: llm, registry and the handlers read the environment when they are imported
