"""The standard agent. Every agent process follows the same lifecycle (Agent), whatever its type:

  1. INTAKE   It is handed a task by its caller (another agent, or the human): a task id, and instructions, which are
              its role's skill plus the task text. The caller's task id, if any, arrives in the message metadata.
  2. RUN      It works on the task and sends log lines back to its caller as status updates. It may ask the human a
              question (the task pauses with INPUT_REQUIRED and resumes with the answer).
  3. SPAWN    Loop agents may delegate: start sub-agents (new processes, bounded by functions.task limits), forward
              their logs and questions upward, and wait for all their results.
  4. FINISH   It sends one result back to its caller, then stops any sub-agents it started.

The three types differ only in how they RUN (the work() method):

  PlainAgent  no LLM: runs one Python function from the tools registry on the task text (read or update a database,
              process the input, ...) and returns what it returns.
  LLMAgent    an LLM conversation with tools: the model may call the tools its skill lists (and ask the human), the
              agent runs them and feeds back the results, until the model answers.
  LoopAgent   an LLMAgent that can also call spawn_subagents. The children's results come back as the tool result and
              the loop continues, so it may delegate again or answer.

The process basics (context flags, log buffer, starting and stopping child processes, the parent watch) come from
Runnable. LoopAgent subclasses only say which runnable to start for sub-agents (child_runnable)."""
import asyncio, json, traceback
from abc import abstractmethod
from dataclasses import dataclass
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from a2a.types import SendMessageRequest, TaskState
import skills
from functions import llm, tools
from functions.runnable import Runnable, free_port, wait_for_http
from functions.serve import serve, connect, consume
from functions.task import MAX_AGENTS, MAX_CHILDREN, MAX_DEPTH, Task, parent_id_of, split_budget, spawn_cost, with_parent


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
        # delegation (loop agents)
        self.left = task.budget                # sub-agents this job may still start (itself and below)
        self.spawn_id = None                   # the tool call whose sub-agents are running
        self.subtasks, self.results = [], {}   # that round's sub-agents, and their results by role
        self.procs, self.bg = [], []
        self.events = asyncio.Queue()          # ("log"|"ask"|"done"|"fail", role, text) from the sub-agent coroutines
        self.waiting = []                      # sub-agent questions not yet relayed upward
        self.answers = {}                      # role -> Future resolved with the answer for that sub-agent


class Agent(Runnable, AgentExecutor):
    default_role: str | None = None            # subclasses may let the role and port be omitted on the command line
    default_port: int | None = None

    def __init__(self, role, port, depth=0, budget=MAX_AGENTS, parent_port=None):
        super().__init__()
        self.role, self.port, self.depth, self.budget, self.parent_port = role, port, depth, budget, parent_port
        self.jobs: dict[str, Job] = {}

    @property
    def label(self) -> str:
        return self.role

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
        serve(self.role, s.description, self.port, self, "work", s.description,
              meta=dict(role=self.role, kind=s.kind, depth=self.depth, parent_port=self.parent_port))

    # ---- logging: lines are kept by Runnable.log/record and sent to the caller as status updates
    async def send(self, up, line: str):
        await up.update_status(TaskState.TASK_STATE_WORKING, message=new_text_message(line))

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
                task = Task(tid, context.get_user_input(), self.role, self.depth, self.budget, parent_id_of(context.message))
                job = self.jobs[tid] = Job(task)
                origin = f" from {task.parent_id[:8]}" if task.parent_id else ""
                await self.say(up, f"started task {tid[:8]}{origin}: {task.text[:60]}")
            else:                                                        # resumed: the human answered
                self.deliver_answer(job, context.get_user_input())
            await self.drive(job, up)
        except Exception as e:                       # report the failure through the task state, so the caller sees it
            traceback.print_exc()
            self.cleanup(tid)
            await up.failed(new_text_message(f"{self.role} failed: {e!r}"))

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
            await up.requires_input(new_text_message(outcome.text))     # pause; the task stays open
            return                                                       # the framework re-calls execute() on the reply
        await self.finish(job, up, outcome.text)                         # 4. FINISH

    async def finish(self, job: Job, up, text: str):
        await self.say(up, "finished")
        await up.add_artifact([new_text_part(text)], name=f"{self.role} result")
        await up.complete()
        self.cleanup(job.task.id)

    def cleanup(self, tid: str):
        job = self.jobs.pop(tid, None)
        if job:
            for t in job.bg: t.cancel()
            self.stop(job.procs)

    async def cancel(self, context, event_queue): self.cleanup(context.task_id)


class PlainAgent(Agent):
    """Type 1: no LLM. Runs the Python function named by the skill's handler on the task text."""
    async def work(self, job, up):
        s = skills.get(self.role)
        t = tools.resolve_handler(s.handler)
        await self.say(up, f"running {s.handler}")
        return Done(await tools.run(t, tools.args_from_task(t, job.task.text)))


class LLMAgent(Agent):
    """Type 2: an LLM conversation with the tools its skill lists. The model calls tools (and may ask the human); the
    agent runs them and feeds the results back, until the model answers. max_steps caps the number of model turns."""
    max_steps = 6

    def extra_tools(self, job: Job) -> list[dict]:
        return []                                                        # LoopAgent adds spawn_subagents

    def tool_specs(self, job: Job) -> list[dict]:
        specs = [llm.ASK_TOOL] if job.asks < 2 else []
        return specs + tools.specs(skills.get(self.role).tools) + self.extra_tools(job)

    async def work(self, job, up):
        while True:
            if job.queue:                                                # run the tool calls of the last model turn
                call = job.queue[0]
                out = await self.run_call(job, up, call)
                if isinstance(out, Pause): return out
                job.queue.pop(0)
                block = {"type": "tool_result", "tool_use_id": call.id, "content": out.text}
                if out.error: block["is_error"] = True
                job.tool_results.append(block)
                continue
            if job.tool_results:                                         # hand the results back to the model
                job.messages.append({"role": "user", "content": job.tool_results}); job.tool_results = []
            if job.steps >= self.max_steps:
                raise RuntimeError(f"{self.role} used all {self.max_steps} steps without finishing")
            job.steps += 1
            turn = await llm.chat(self.role, job.messages, self.tool_specs(job))
            job.messages.append({"role": "assistant", "content": turn.blocks})
            if not turn.calls: return Done(turn.text)
            job.queue = list(turn.calls)

    async def run_call(self, job: Job, up, call: llm.Call) -> "Result | Pause":
        if call.name == llm.ASK:
            if job.pending_answer is not None:                           # resumed: the human answered
                answer, job.pending_answer = job.pending_answer, None
                job.asks += 1
                return Result(answer)
            return Pause(call.input.get("question", "?"), ("self", None))
        if call.name in skills.get(self.role).tools:
            await self.say(up, f"tool {call.name} {json.dumps(call.input)[:60]}")
            try: return Result(await tools.run(tools.get(call.name), call.input))
            except Exception as e: return Result(f"{type(e).__name__}: {e}", error=True)   # let the model recover
        return Result(f"unknown tool '{call.name}'", error=True)


class LoopAgent(LLMAgent):
    """Type 3: an LLMAgent that can also start sub-agents (the spawn_subagents tool). Each spawn call runs a round:
    start the children, forward their logs and questions upward, wait for all results, return them to the model."""
    max_steps = 8

    @abstractmethod
    def child_runnable(self) -> type[Runnable]:
        """The runnable started for each sub-agent (takes: role port --depth --budget --parent-port)."""

    def extra_tools(self, job):
        return [llm.spawn_tool()] if self.depth < MAX_DEPTH and job.left >= 1 else []

    async def run_call(self, job, up, call):
        if call.name != llm.SPAWN:
            return await super().run_call(job, up, call)
        if job.spawn_id != call.id:                                      # a new round
            subtasks = llm.unique_roles(call.input.get("subagents", [])[:MAX_CHILDREN])
            if not subtasks or self.depth >= MAX_DEPTH or job.left < 1:
                return Result("cannot start sub-agents: depth or budget exhausted", error=True)
            await self.start_round(job, up, call.id, subtasks)
        while len(job.results) < len(job.subtasks):
            if job.asking is None and job.waiting:                       # relay the next sub-agent question upward
                role, q = job.waiting.pop(0)
                return Pause(f"[{role}] asks: {q}", ("child", role))
            kind, role, text = await job.events.get()
            if kind == "log": await self.send(up, self.record(text))     # a sub-agent's log line, forwarded verbatim
            elif kind == "ask": job.waiting.append((role, text))
            elif kind == "fail": raise RuntimeError(f"{role} failed: {text}")
            else: job.results[role] = text
        report = "\n\n".join(f"## {role}\n{text}" for role, text in job.results.items())
        self.end_round(job)
        return Result(report)

    async def start_round(self, job: Job, up, call_id: str, subtasks: list[dict]):
        n, child_budget = split_budget(job.left, len(subtasks))
        job.left -= spawn_cost(n, child_budget, self.depth + 1)
        job.spawn_id, job.subtasks, job.results = call_id, subtasks[:n], {}
        await self.say(up, f"spawning {n} sub-agent(s): " + ", ".join(s["role"] for s in job.subtasks))
        ports = [free_port() for _ in job.subtasks]
        cls = self.child_runnable()
        for s, p in zip(job.subtasks, ports):
            job.procs.append(self.spawn_child(cls, s["role"], port=p, budget=child_budget))
        await asyncio.gather(*[wait_for_card(p, proc) for p, proc in zip(ports, job.procs)])
        job.bg = [asyncio.create_task(self.run_child(job, s, p)) for s, p in zip(job.subtasks, ports)]

    def end_round(self, job: Job):
        for t in job.bg: t.cancel()
        self.stop(job.procs)
        job.procs, job.bg, job.subtasks, job.results, job.spawn_id = [], [], [], {}, None

    async def run_child(self, job: Job, s: dict, port: int):
        """Talk to one sub-agent: forward its logs, park its questions until the answer arrives, collect its result."""
        role = s["role"]
        def on_status(state, text):
            if text and state == TaskState.TASK_STATE_WORKING: job.events.put_nowait(("log", role, text))
        try:
            client = await connect(f"http://127.0.0.1:{port}")
            msg = with_parent(new_text_message(s["task"], role=1), job.task.id)
            while True:
                r = await consume(client.send_message(SendMessageRequest(message=msg)), on_status=on_status)
                if r["state"] == TaskState.TASK_STATE_INPUT_REQUIRED:
                    fut = asyncio.get_running_loop().create_future(); job.answers[role] = fut
                    await job.events.put(("ask", role, r["text"]))
                    answer = await fut
                    msg = new_text_message(answer, role=1, task_id=r["task_id"], context_id=r["context_id"])
                    continue
                if r["state"] != TaskState.TASK_STATE_COMPLETED:
                    await job.events.put(("fail", role, r["text"] or f"ended in state {r['state']}")); break
                await job.events.put(("done", role, "\n".join(r["artifacts"]) or r["text"])); break
            await client.close()
        except Exception as e:
            await job.events.put(("fail", role, repr(e)))
