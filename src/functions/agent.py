"""The standard agent. Every agent process (the lead and every sub-agent) follows the same lifecycle:

  1. INTAKE   It is handed a task by its caller (another agent, or the human): a task id, and instructions, which are
              its role's skill plus the task text. The caller's task id, if any, arrives in the message metadata.
  2. RUN      It works on the task and sends log lines back to its caller as status updates. It may ask the human a
              question (the task pauses with INPUT_REQUIRED and resumes with the answer).
  3. SPAWN    It may instead delegate: start sub-agents (new processes, bounded by functions.task limits), forward
              their logs and questions upward, and wait for all their results.
  4. FINISH   It sends one result back to its caller, then stops any sub-agents it started.

Subclasses only say which runnable to start for sub-agents (child_runnable)."""
import argparse, asyncio, collections, os, socket, threading, time, traceback
from abc import abstractmethod
import httpx
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from a2a.types import SendMessageRequest, TaskState
import skills
from functions import llm
from functions.runnable import Runnable
from functions.serve import serve, connect, consume
from functions.task import MAX_AGENTS, Task, format_log, parent_id_of, split_budget, with_parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

async def wait_for_card(port: int, proc=None, timeout: float = 30.0) -> None:
    """Wait until the agent on this port serves its card. Fails fast if its process (proc) has already exited:
    on Windows a connection to a closed local port takes ~2s to fail, so retrying alone would take minutes."""
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient() as h:
        while time.monotonic() < deadline:
            if proc is not None and proc.poll() is not None:
                raise RuntimeError(f"sub-agent on :{port} exited with code {proc.returncode} before it came up")
            try: await h.get(f"http://127.0.0.1:{port}/.well-known/agent-card.json", timeout=1.0); return
            except Exception: await asyncio.sleep(0.1)
    raise RuntimeError(f"sub-agent on :{port} never came up")

def watch_parent(port: int, interval: float = 2.0, misses: int = 3, check=None, on_dead=None) -> threading.Thread:
    """Exit this process if the parent agent stops answering, so a crashed parent leaves no orphans behind."""
    check = check or (lambda: httpx.get(f"http://127.0.0.1:{port}/status", timeout=1.5).status_code == 200)
    on_dead = on_dead or (lambda: os._exit(0))
    def loop():
        bad = 0
        while True:
            time.sleep(interval)
            try: ok = check()
            except Exception: ok = False
            bad = 0 if ok else bad + 1
            if bad >= misses: on_dead(); return
    t = threading.Thread(target=loop, daemon=True); t.start()
    return t


class Job:
    """Everything that must survive between execute() calls while the agent waits for the human."""
    def __init__(self, task: Task):
        self.task = task
        self.phase = "think"                   # "think": decide what to do; "wait": sub-agents are running
        self.qa, self.last_q = [], None        # questions this agent asked the human, with the answers
        self.subtasks, self.results = [], {}   # sub-agents started, and their results by role
        self.procs, self.bg = [], []
        self.events = asyncio.Queue()          # ("log"|"ask"|"done"|"fail", role, text) from the sub-agent coroutines
        self.waiting = []                      # sub-agent questions not yet relayed upward
        self.asking = None                     # ("self", question) or ("child", role): whose answer we are waiting for
        self.answers = {}                      # role -> Future resolved with the answer for that sub-agent


class Agent(Runnable, AgentExecutor):
    default_role: str | None = None            # subclasses may let the role and port be omitted on the command line
    default_port: int | None = None

    def __init__(self, role, port, depth=0, budget=MAX_AGENTS, parent_port=None):
        self.role, self.port, self.depth, self.budget, self.parent_port = role, port, depth, budget, parent_port
        self.jobs: dict[str, Job] = {}
        self.logs = collections.deque(maxlen=50)

    @abstractmethod
    def child_runnable(self) -> type[Runnable]:
        """The runnable started for each sub-agent (takes: role port --depth --budget --parent-port)."""

    # ---- process entry
    @classmethod
    def from_argv(cls, argv):
        p = argparse.ArgumentParser(prog=cls.__module__)
        p.add_argument("role", nargs="?", default=cls.default_role)
        p.add_argument("port", nargs="?", type=int, default=cls.default_port)
        p.add_argument("--depth", type=int, default=0)
        p.add_argument("--budget", type=int, default=MAX_AGENTS)
        p.add_argument("--parent-port", type=int)
        a = p.parse_args(argv)
        if a.role is None or a.port is None: p.error("role and port are required")
        return cls(a.role, a.port, a.depth, a.budget, a.parent_port)

    def run(self):
        if self.parent_port: watch_parent(self.parent_port)
        desc = skills.get(self.role).description
        serve(self.role, desc, self.port, self, "work", desc,
              meta=dict(role=self.role, depth=self.depth, parent_port=self.parent_port))

    # ---- logging
    async def emit(self, up, line: str):
        """Send one finished log line to the caller (and keep it for the monitor)."""
        self.logs.append(line)
        await up.update_status(TaskState.TASK_STATE_WORKING, message=new_text_message(line))

    async def say(self, job: Job, up, text: str):
        await self.emit(up, format_log(self.role, job.task.depth, text))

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
                await self.say(job, up, f"started task {tid[:8]}{origin}: {task.text[:60]}")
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
        if kind == "self": job.qa.append((job.last_q, answer))
        else: job.answers[ref].set_result(answer)

    async def drive(self, job: Job, up):
        t = job.task
        while True:
            if job.phase == "think":                                     # 2. RUN
                kind, out = await llm.step(t.role, t.text, job.qa, t.can_spawn)
                if kind == "ask":
                    job.asking, job.last_q = ("self", out), out
                    await self.say(job, up, f"needs input: {out}")
                    await up.requires_input(new_text_message(out))       # pause; the task stays open
                    return
                if kind == "answer":
                    return await self.finish(job, up, out)               # 4. FINISH (no sub-agents)
                await self.spawn(job, up, out)                           # 3. SPAWN
                job.phase = "wait"
            if len(job.results) >= len(job.subtasks): break
            if job.asking is None and job.waiting:                       # relay the next sub-agent question upward
                role, q = job.waiting.pop(0); job.asking = ("child", role)
                await up.requires_input(new_text_message(f"[{role}] asks: {q}"))
                return                                                   # yield; the framework re-calls us on the reply
            kind, role, text = await job.events.get()
            if kind == "log": await self.emit(up, text)                  # a sub-agent's log line, forwarded verbatim
            elif kind == "ask": job.waiting.append((role, text))
            elif kind == "fail": raise RuntimeError(f"{role} failed: {text}")
            else: job.results[role] = text
        await self.say(job, up, "merging results")
        await self.finish(job, up, await llm.synthesize(t.text, job.results, self.role))

    async def spawn(self, job: Job, up, subtasks: list[dict]):
        t = job.task
        n, child_budget = split_budget(t.budget, len(subtasks))
        job.subtasks = subtasks[:n]
        await self.say(job, up, f"spawning {n} sub-agent(s): " + ", ".join(s["role"] for s in job.subtasks))
        ports = [free_port() for _ in job.subtasks]
        cls = self.child_runnable()
        for s, p in zip(job.subtasks, ports):
            job.procs.append(cls.popen(s["role"], p, "--depth", t.depth + 1, "--budget", child_budget,
                                       "--parent-port", self.port))
        await asyncio.gather(*[wait_for_card(p, proc) for p, proc in zip(ports, job.procs)])
        job.bg = [asyncio.create_task(self.run_child(job, s, p)) for s, p in zip(job.subtasks, ports)]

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

    async def finish(self, job: Job, up, text: str):
        await self.say(job, up, "finished")
        await up.add_artifact([new_text_part(text)], name=f"{self.role} result")
        await up.complete()
        self.cleanup(job.task.id)

    def cleanup(self, tid: str):
        job = self.jobs.pop(tid, None)
        if job:
            for t in job.bg: t.cancel()
            for p in job.procs: p.terminate()
            for p in job.procs:
                try: p.wait(timeout=10)
                except Exception: p.kill()

    async def cancel(self, context, event_queue): self.cleanup(context.task_id)
