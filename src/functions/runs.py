"""Tasks started from a web page: the human's side of a task, kept in memory by the process serving the page.

Runs.start() hands a task to a running agent (functions.serve.send_task) in the background. The page polls list() to show
each run's log lines, and when the agent asks the human a question the run waits in the state "asking" until answer()
is called with the reply. Runs are not persisted: they live as long as the serving process, and only the last MAX_RUNS
are kept."""
import asyncio, time, uuid
from dataclasses import dataclass, field
from a2a.types import TaskState
from functions.document import Document, Entry
from functions.serve import send_task

MAX_RUNS = 20            # runs kept; the oldest finished ones are dropped first
MAX_LOG_LINES = 300      # log lines kept per run


@dataclass
class Run:
    id: str
    url: str                                  # the agent the task was sent to
    role: str                                 # its role, for display
    text: str                                 # the task
    state: str = "running"                    # running | asking | completed | failed
    logs: list = field(default_factory=list)
    question: str | None = None               # what the agent asked, while state is "asking"
    result: str = ""                          # the result (completed) or the reason (failed)
    started: float = field(default_factory=time.time)
    ended: float | None = None
    reply: asyncio.Future | None = None       # resolved with the human's answer
    task: asyncio.Task | None = None          # the background coroutine, kept so it is not garbage collected
    entry: Entry | None = None                # the task's entry in the document, which its result is added after

    @property
    def finished(self) -> bool:
        return self.state in ("completed", "failed")

    def snapshot(self) -> dict:
        return dict(id=self.id, n=self.entry.n if self.entry else None, role=self.role, text=self.text, state=self.state,
                    logs=self.logs[-MAX_LOG_LINES:], question=self.question, result=self.result,
                    secs=round((self.ended or time.time()) - self.started, 1))


class Runs:
    def __init__(self, document: Document | None = None):
        self.runs: dict[str, Run] = {}        # oldest first
        self.document = document or Document()   # each task is added when sent, and its result when it finishes

    def start(self, url: str, role: str, text: str) -> Run:
        """Send `text` to the agent at `url` in the background; must be called from a running event loop."""
        self.drop_old()
        run = Run(id=uuid.uuid4().hex[:12], url=url, role=role, text=text)
        run.entry = self.document.add_input(role, text)
        self.runs[run.id] = run
        run.task = asyncio.create_task(self.drive(run))
        return run

    def get(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)

    def list(self) -> list[dict]:
        """Every run as a plain dict, newest first."""
        return [r.snapshot() for r in reversed(self.runs.values())]

    def answer(self, run_id: str, text: str) -> None:
        """Give the agent the human's reply. Raises LookupError for an unknown run, ValueError if it is not asking."""
        run = self.runs.get(run_id)
        if run is None: raise LookupError(run_id)
        if run.state != "asking" or run.reply is None or run.reply.done():
            raise ValueError("this run is not waiting for an answer")
        run.reply.set_result(text)

    def drop_old(self) -> None:
        for run_id in [i for i, r in self.runs.items() if r.finished][:max(0, len(self.runs) - MAX_RUNS + 1)]:
            del self.runs[run_id]

    async def drive(self, run: Run) -> None:
        def on_status(state, text):
            if text:
                run.logs.append(text)
                del run.logs[:-MAX_LOG_LINES]

        async def ask(question):
            run.question, run.state = question, "asking"
            run.reply = asyncio.get_running_loop().create_future()
            try: return (await run.reply) or "no preference"
            finally: run.reply, run.question, run.state = None, None, "running"

        try:
            r = await send_task(run.url, run.text, on_status=on_status, ask=ask)
            if r["state"] == TaskState.TASK_STATE_COMPLETED:
                run.state, run.result = "completed", "\n".join(r["artifacts"]) or r["text"]
            else:
                run.state, run.result = "failed", r["text"] or f"ended in state {r['state']}"
        except Exception as e:                                  # the agent is gone, unreachable, or broke the protocol
            run.state, run.result = "failed", f"{type(e).__name__}: {e}"
        finally:
            run.ended = time.time()
            self.document.add_result(run.entry, run.result, ok=run.state == "completed")
