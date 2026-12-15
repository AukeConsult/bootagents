"""Generic sub-agent. Started on demand by the lead:  python -m bootagents.worker <role> <port>
It may pause with INPUT_REQUIRED to ask a question, then resume when the answer arrives (same task id)."""
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from functions.runnable import Runnable
from functions.serve import serve
from functions import llm

class Worker(Runnable, AgentExecutor):
    def __init__(self, role, port): self.role, self.port, self.jobs = role, port, {}

    @classmethod
    def from_argv(cls, argv): return cls(argv[0], int(argv[1]))

    def run(self):
        serve(f"sub-{self.role}", f"Sub-agent: {self.role}", self.port, self, "work", f"Does {self.role} work")

    async def execute(self, context, event_queue):
        tid, text = context.task_id, context.get_user_input()
        if tid not in self.jobs:                                       # first message: a new task
            self.jobs[tid] = dict(task=text, qa=[], last_q=None)
            await event_queue.enqueue_event(new_task_from_user_message(context.message))
        else:                                                          # resumed: text is the user's answer
            self.jobs[tid]["qa"].append((self.jobs[tid]["last_q"], text))
        job = self.jobs[tid]
        up = TaskUpdater(event_queue, tid, context.task_id and context.context_id)
        kind, out = await llm.work(self.role, job["task"], job["qa"])
        if kind == "ask":
            job["last_q"] = out
            await up.requires_input(new_text_message(out))             # pause; the task stays open
            return
        await up.add_artifact([new_text_part(out)], name=f"{self.role} report")
        await up.complete()
    async def cancel(self, context, event_queue): pass

main = Worker.main

if __name__ == "__main__":
    main()
