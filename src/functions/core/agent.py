"""The standard agent. Every agent process follows the same lifecycle (Agent), whatever its type:

  1. INTAKE   It is handed a task by its caller (another agent, or the human): a task id, and instructions, which are
              its role's skill plus the task text. The caller's task id, if any, arrives in the message metadata.
  2. RUN      It works on the task and sends log lines back to its caller as status updates. It may ask the human a
              question (the task pauses with INPUT_REQUIRED and resumes with the answer).
  3. SPAWN    Loop and repeat agents start sub-agents (new processes, bounded by functions.task limits), forward
              their logs and questions upward, and wait for all their results.
  4. FINISH   It sends one result back to its caller, then stops any sub-agents it started.

This module holds the base class Agent and what all types share (Job, Done, Pause, Result). The six types are
base classes of their own, each in its own module, and differ only in how they RUN (the work() method):

  plain_agent.PlainAgent  no LLM: runs one Python function from the tools registry on the task text (read or update a
                          database, process the input, ...) and returns what it returns.
  llm_agent.LLMAgent      an LLM conversation with tools: the model may call the tools its skill lists (and ask the
                          human), the agent runs them and feeds back the results, until the model answers.
  loop_agent.LoopAgent    an LLMAgent that can also call spawn_subagents. The children's results come back as the tool
                          result and the loop continues, so it may delegate again or answer.
  repeat_agent.RepeatAgent  no LLM of its own: runs a worker role and then a checker role, round after round, until the
                          checker says the task is done (or max_rounds is reached, which fails the task).
  sql_agent.SQLAgent      an LLMAgent whose tools read and write the SQL tables its skill describes (generated, typed and
                          parameterised: the model never writes SQL).
  web_agent.WebAgent      an LLMAgent whose tools read web pages (and search the web, if its skill allows): read-only,
                          public sites only, through the locked-down fetcher in functions.web.

The process basics (context flags, log buffer, starting and stopping child processes, the parent watch) come from
Runnable. A loop agent starts, for each sub-agent, the runnable its role's skill names (`runnable:`).

Credentials (functions.vault): an agent holds the ones its skill, handler and tools declare, taken from secrets.env if it
is top-level or handed down by its parent. They are used only inside tool code. Everything an agent sends out (log lines,
the result, a failure, a question) is scrubbed of the values it holds."""
import asyncio, sys, traceback
from abc import abstractmethod
from dataclasses import dataclass
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from a2a.types import TaskState
import skills
from functions import llm, vault
from functions import tokens
from functions.core.runnable import Runnable, wait_for_http
from functions.serve import serve
from functions.task import MAX_AGENTS, SERVICE_KEY, Task, brief_of, parent_id_of, service_id, service_of, with_service


async def wait_for_card(port: int, proc=None, timeout: float = 30.0) -> None:
    """Wait until the agent on this port serves its A2A agent card."""
    await wait_for_http(f"http://127.0.0.1:{port}/.well-known/agent-card.json", proc, timeout)


@dataclass
class Done:
    """work() result: the agent has its final answer."""
    text: str

@dataclass
class Pause:
    """work() result: the agent needs the human. `who` says whose answer resumes it: ("self", None) or ("child", role)."""
    text: str
    who: tuple

@dataclass
class Result:
    """The outcome of one tool call, as fed back to the model."""
    text: str
    error: bool = False


class Job:
    """Everything that must survive between execute() calls while the agent waits for the human."""
    def __init__(self, task: Task):
        self.task = task
        self.asking = None                     # ("self", None) or ("child", role): whose answer we are waiting for
        self.pending_answer = None             # the human's answer to this agent's own question, until it is used
        # the LLM conversation (llm and loop agents)
        self.messages = [{"role": "user", "content": task.text}]
        self.queue = []                        # tool calls from the last model turn that still have to run
        self.tool_results = []                 # results of the calls that already ran, for the next model turn
        self.steps = self.asks = 0
        self.ledger = tokens.Ledger()          # what the model calls of this agent and of every sub-agent below it cost, by role
        # delegation (loop agents)
        self.left = task.budget                # sub-agents this job may still start (itself and below)
        self.spawn_id = None                   # the tool call whose sub-agents are running
        self.subtasks, self.results = [], {}   # that round's sub-agents, and their results by role
        self.procs, self.bg = [], []
        self.events = asyncio.Queue()          # ("log"|"ask"|"done"|"fail", role, text) from the sub-agent coroutines
        self.waiting = []                      # sub-agent questions not yet relayed upward
        self.answers = {}                      # role -> Future resolved with the answer for that sub-agent
        # repetition (repeat agents)
        self.round = 0                         # rounds started so far
        self.phase = None                      # None between rounds, "work" or "check" while that sub-agent runs
        self.last, self.feedback = "", ""      # the worker's latest result, and what the checker said was missing
        self.requests = 0                      # web requests made so far (web agents)


class Agent(Runnable, AgentExecutor):
    about: str = ""                             # what this type of agent is, in a few sentences (functions.agents.IMPLEMENTATIONS)
    default_role: str | None = None            # subclasses may let the role and port be omitted on the command line
    default_port: int | None = None

    def __init__(self, role, port, depth=0, budget=MAX_AGENTS, parent_port=None):
        super().__init__()
        self.role, self.port, self.depth, self.budget, self.parent_port = role, port, depth, budget, parent_port
        self.jobs: dict[str, Job] = {}

    @property
    def label(self) -> str:
        return self.role

    def credential_names(self) -> tuple[str, ...]:
        """What this agent holds: its role's credentials (and, for the root loop agent, those of every role it may start)."""
        return skills.credentials_needed(self.role, root=self.depth == 0)

    @abstractmethod
    async def work(self, job: Job, up) -> "Done | Pause":
        """Run (or continue) the task. Called again after a Pause once the human has answered."""

    # ---- process entry
    @classmethod
    def from_argv(cls, argv):
        p = cls.context_parser()
        p.add_argument("role", nargs="?", default=cls.default_role)
        p.add_argument("port", nargs="?", type=int, default=cls.default_port)
        a = p.parse_args(argv)
        if a.role is None or a.port is None: p.error("role and port are required")
        return cls(a.role, a.port, a.depth, a.budget, a.parent_port)

    def run(self):
        s = skills.get(self.role)
        sock = self.listen()                                                      # the port: wanted, or any the OS gives
        serve(self.role, s.description, self.port, self, "work", s.description, sock=sock,
              meta=dict(role=self.role, kind=s.kind, about=self.about, depth=self.depth, parent_port=self.parent_port,
                        live=llm.LIVE, model=llm.MODEL if llm.LIVE else None,   # the monitor page shows the mode
                        credentials=vault.held()))                              # and the names (never values) held

    # ---- logging: lines are kept by Runnable.log/record and sent to the caller as status updates
    def service_for(self, up) -> str:
        """The service id of the task `up` belongs to, so every message about it carries it."""
        job = self.jobs.get(getattr(up, "task_id", None))
        return job.task.service_id if job else service_id()

    def message(self, up, text: str):
        """A message to the caller about the task: scrubbed, with the task's service id."""
        return with_service(new_text_message(vault.scrub(text)), self.service_for(up))

    async def send(self, up, line: str):
        await up.update_status(TaskState.TASK_STATE_WORKING, message=self.message(up, line))

    async def say(self, up, text: str):
        await self.send(up, self.log(text))

    # ---- the lifecycle
    async def execute(self, context, event_queue):
        tid = context.task_id
        up = TaskUpdater(event_queue, tid, context.context_id)
        try:
            job = self.jobs.get(tid)
            if job is None:                                              # 1. INTAKE: a new task
                await event_queue.enqueue_event(new_task_from_user_message(context.message))
                task = Task(tid, context.get_user_input(), self.role, self.depth, self.budget,
                            parent_id_of(context.message), brief_of(context.message),
                            service_of(context.message) or service_id())          # the caller's, else this stack's
                job = self.jobs[tid] = Job(task)
                origin = f" from {task.parent_id[:8]}" if task.parent_id else ""
                await self.say(up, f"started task {tid[:8]}{origin}: {task.text[:60]}")
            else:                                                        # resumed: the human answered
                self.deliver_answer(job, context.get_user_input())
            await self.drive(job, up)
        except Exception as e:                       # report the failure through the task state, so the caller sees it
            print(vault.scrub(traceback.format_exc()), file=sys.stderr)
            job = self.jobs.get(tid)
            self.cleanup(tid)
            failure = with_service(new_text_message(vault.scrub(f"{self.role} failed: {e!r}")),
                                   job.task.service_id if job else service_of(context.message) or service_id())
            if job: failure.metadata.update({tokens.KEY: job.ledger.to_dict()})     # a failed task cost tokens too
            await up.failed(failure)

    def deliver_answer(self, job: Job, answer: str):
        who, job.asking = job.asking, None
        if who is None: return
        kind, ref = who
        if kind == "self": job.pending_answer = answer
        else: job.answers[ref].set_result(answer)

    async def drive(self, job: Job, up):
        outcome = await self.work(job, up)                               # 2. RUN (and 3. SPAWN, for loop agents)
        if isinstance(outcome, Pause):
            job.asking = outcome.who
            if outcome.who[0] == "self": await self.say(up, f"needs input: {outcome.text}")
            await up.requires_input(self.message(up, outcome.text))      # pause; the task stays open
            return                                                       # the framework re-calls execute() on the reply
        await self.finish(job, up, outcome.text)                         # 4. FINISH

    async def finish(self, job: Job, up, text: str):
        await self.say(up, "finished")
        await up.add_artifact([new_text_part(vault.scrub(text))], name=f"{self.role} result",
                              metadata={tokens.KEY: job.ledger.to_dict(),        # every answer says what it cost, sub-agents included
                                        **({SERVICE_KEY: job.task.service_id} if job.task.service_id else {})})
        await up.complete()
        self.cleanup(job.task.id)

    def cleanup(self, tid: str):
        job = self.jobs.pop(tid, None)
        if job:
            for t in job.bg: t.cancel()
            self.stop(job.procs)

    async def cancel(self, context, event_queue): self.cleanup(context.task_id)
