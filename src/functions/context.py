"""The running context of a task: what the monitor asks the context agent to summarize, and the offline stand-in for it.

After each milestone of a task (it was sent, the agent asked a question, the human answered, the run ended) the monitor
sends the context agent a short text made by `payload()`: the goal, the context written so far, the log lines since the
last summary and what just happened. The agent answers with the new context, which goes into the session as a `context`
step. Because the previous context is part of the input, the summary is a running one and the input stays small.
Offline (no API key) the agent has no model, so `offline_summary()` writes a plain one from the same text.

The same history goes the other way too: when a task is sent, `brief()` turns the session's earlier tasks and results and
the newest summary into text that travels in the message metadata, so the agent knows what "it" and "the list" refer to."""
import re

CONTEXT = "context"                      # the role of the agent that writes it
MAX_FIELD = 600                          # characters of the goal / of the event put into the payload
MAX_LINES = 12                           # log lines since the last summary put into the payload
MAX_TASK = 500                           # characters of an earlier task / of its result in a brief
MAX_RESULT = 3000
MAX_BRIEF = 8000                         # characters of a whole brief (the oldest exchanges go first)
EXCHANGES = 5                            # earlier tasks of the session that go into a brief, unless the sender asks for another number
MAX_HISTORY = 20                         # the most a sender may ask for (the brief is cut at MAX_BRIEF characters anyway)


def one_line(text: str, limit: int = MAX_FIELD) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def clip(text: str, limit: int) -> str:
    """The start of the text, with its line breaks kept (a list or CSV from an earlier result must stay readable)."""
    text = str(text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def brief(pairs: list[tuple[str, str]], summary: str | None) -> str:
    """What an agent is told about the conversation so far, next to its new task: the running summary and the last
    exchanges (what the human asked and what came back), so a request like "give me it as CSV" can be understood.
    The newest exchanges are kept when it has to be cut; "" when there is nothing earlier."""
    blocks = [f"Human: {clip(task, MAX_TASK)}\nResult: {clip(result, MAX_RESULT)}" for task, result in pairs]
    head = f"Summary so far: {clip(summary, 2000)}\n\n" if summary else ""
    while len(blocks) > 1 and len(head) + sum(map(len, blocks)) > MAX_BRIEF:
        blocks.pop(0)                                                       # drop the oldest exchange first
    return (head + ("Recent exchanges, oldest first:\n\n" + "\n\n".join(blocks) if blocks else "")).strip()


def payload(goal: str, role: str, previous: str | None, new_lines: list[str], event: str) -> str:
    """The input of the context agent: labelled lines (see skills/context.md), the goal and the event on one line each."""
    out = [f"Goal: {one_line(goal)}", f"Agent: {role}", f"Context so far: {one_line(previous, 2000) if previous else '(none yet)'}"]
    if new_lines:
        out += ["Since then:", *[f"- {one_line(line, 200)}" for line in new_lines[-MAX_LINES:]]]
    out.append(f"Now: {one_line(event)}")
    return "\n".join(out)


def offline_summary(text: str) -> str:
    """What the stand-in writes: the goal and the latest event, read back out of the payload."""
    goal = re.search(r"^Goal: (.*)$", text, re.M)
    now = re.search(r"^Now: (.*)$", text, re.M)
    return f"Goal: {goal.group(1) if goal else one_line(text, 200)}. Latest: {now.group(1) if now else 'no news'}"
