"""The standard task contract every agent works to, and the limits that keep spawning bounded.

An agent is handed a Task by its caller (another agent, or the human via the demo). The caller's own task id travels in
the A2A message metadata; everything else about the task comes from how the agent process was started."""
from dataclasses import dataclass
from google.protobuf.json_format import MessageToDict

MAX_DEPTH = 2        # the root agent is depth 0; an agent at MAX_DEPTH cannot spawn
MAX_CHILDREN = 4     # sub-agents one agent may start
MAX_AGENTS = 12      # sub-agents a whole request may start, handed down the tree as each agent's budget
MAX_ROUNDS = 10      # the most rounds a repeat role may ask for (each round starts a worker and a checker)
DEFAULT_ROUNDS = 3   # rounds a repeat role runs when its skill does not say


@dataclass(frozen=True)
class Task:
    id: str                         # this task's A2A task id
    text: str                       # the instruction from the caller
    role: str                       # which skill the agent runs under
    depth: int = 0                  # 0 for the root agent
    budget: int = MAX_AGENTS        # sub-agents this agent and its descendants may still start
    parent_id: str | None = None    # the caller's task id, if the caller is an agent
    brief: str = ""                 # what the caller says came before (earlier tasks and results); "" if nothing

    @property
    def can_spawn(self) -> bool:
        return self.depth < MAX_DEPTH and self.budget >= 1


def split_budget(budget: int, wanted: int) -> tuple[int, int]:
    """How many children an agent may start now, and the budget each of them gets for its own descendants."""
    n = max(0, min(wanted, MAX_CHILDREN, budget))
    return (n, (budget - n) // n) if n else (0, 0)


def spawn_cost(n: int, child_budget: int, child_depth: int) -> int:
    """Worst-case agents one spawn round can create: the n children, plus what each could start in turn."""
    grandchildren = min(child_budget, MAX_CHILDREN) if child_depth < MAX_DEPTH else 0
    return n * (1 + grandchildren)


def format_log(role: str, depth: int, text: str) -> str:
    """One log line. Lines are forwarded verbatim up the tree, so the indent shows who is nested under whom."""
    return "  " * depth + f"[{role}] {text}"


def with_parent(message, parent_id: str):
    """Stamp the caller's task id onto an outgoing message."""
    message.metadata.update({"parent_task": parent_id})
    return message


def parent_id_of(message) -> str | None:
    return MessageToDict(message.metadata).get("parent_task")


def with_brief(message, brief: str):
    """Stamp the earlier conversation onto an outgoing message (nothing if there is none)."""
    if brief: message.metadata.update({"brief": brief})
    return message


def brief_of(message) -> str:
    return str(MessageToDict(message.metadata).get("brief") or "")
