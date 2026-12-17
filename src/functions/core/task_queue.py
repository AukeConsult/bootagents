"""The line of requests for one running task.

A task serves one request at a time. A message that names a running task is either the answer to the question the task has
open (it goes straight through) or a new request, which waits here until the preceding one has its result. The line is a
first-in, first-out lock, so a request that gives up while it waits (its caller went away) never stops the ones behind it.

Nothing waits for ever: a request is refused after `BOOTAGENTS_QUEUE_SECONDS` (default 600), when more than MAX_WAITING
already wait, and when the line is closed because the task ended, failed or was cancelled. (functions.core.agent.Agent owns
the lines; functions.serve asks for a turn before the a2a library sees the message.)"""
import asyncio
import os

MAX_WAITING = 10
WAIT_VAR = "BOOTAGENTS_QUEUE_SECONDS"
WAIT_SECONDS = 600.0


class Refused(Exception):
    """A request that will not be run. The message says why and holds no value."""


def wait_seconds() -> float:
    """The longest a request may wait for its turn (BOOTAGENTS_QUEUE_SECONDS; anything that is not a number is the default)."""
    try: seconds = float(os.environ.get(WAIT_VAR, "").strip() or WAIT_SECONDS)
    except ValueError: return WAIT_SECONDS
    return seconds if seconds > 0 else WAIT_SECONDS


class TaskQueue:
    def __init__(self):
        self.lock = asyncio.Lock()           # held by the request the task is working on (asyncio.Lock is first in, first out)
        self.waiting = 0                     # requests in line behind it
        self.question: str | None = None     # the id of the question the task has open
        self.closed: str | None = None       # why nothing more runs on this task

    async def turn(self) -> None:
        """Wait until the task is free and take it. Refused if the line is full or closed, or the wait is too long."""
        if self.closed: raise Refused(self.closed)
        if self.lock.locked() and self.waiting >= MAX_WAITING:
            raise Refused(f"{MAX_WAITING} requests already wait for this task: send it later, or as a new task")
        self.waiting += 1
        try:
            await asyncio.wait_for(self.lock.acquire(), wait_seconds())
        except TimeoutError:
            open_question = f" It waits for an answer to its question {self.question}." if self.question else ""
            raise Refused(f"the task was still busy after {wait_seconds():.0f} s.{open_question}") from None
        finally:
            self.waiting -= 1
        if self.closed:                      # it ended while this request waited: pass the news down the line
            self.release()
            raise Refused(self.closed)

    def release(self) -> None:
        """The request that holds the task has its result: the next one in line may run."""
        if self.lock.locked(): self.lock.release()

    def close(self, reason: str) -> None:
        """No more requests run on this task. Those waiting are woken one after the other and refused."""
        if self.closed is None: self.closed = reason
        self.question = None
        self.release()
