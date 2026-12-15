"""Generic sub-agent. Started on demand by the lead:  python worker.py <role> <port>
It may pause with INPUT_REQUIRED to ask a question, then resume when the answer arrives (same task id)."""
import sys
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from bootagents.serve import serve
from bootagents import llm

class Worker(AgentExecutor):
    def __init__(self, role): self.role, self.jobs = role, {}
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

def main():
    role, port = sys.argv[1], int(sys.argv[2])
    serve(f"sub-{role}", f"Sub-agent: {role}", port, Worker(role), "work", f"Does {role} work")

if __name__ == "__main__":
    main()
