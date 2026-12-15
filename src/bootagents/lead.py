"""Lead agent (port 9300). An LLM decides which sub-agents to spin up; each is a NEW Python process reachable
over A2A. If a sub-agent needs the human, the lead pauses its own task with INPUT_REQUIRED, relays the question
to the user, forwards the answer back to that sub-agent, and carries on."""
import asyncio, socket, httpx
from a2a.server.agent_execution import AgentExecutor
from a2a.server.tasks import TaskUpdater
from a2a.helpers import new_task_from_user_message, new_text_message, new_text_part
from a2a.types import SendMessageRequest, TaskState
from functions.runnable import Runnable
from functions.serve import serve, connect, consume
from functions import llm
from bootagents.worker import Worker

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

async def wait_for_card(port, tries=100):
    async with httpx.AsyncClient() as h:
        for _ in range(tries):
            try: await h.get(f"http://127.0.0.1:{port}/.well-known/agent-card.json"); return
            except Exception: await asyncio.sleep(0.1)
    raise RuntimeError(f"sub-agent on :{port} never came up")

class Session:
    """Everything that must survive between execute() calls while we wait for the human."""
    def __init__(self, request, subtasks):
        self.request, self.subtasks = request, subtasks
        self.procs, self.bg = [], []
        self.events = asyncio.Queue()          # ("ask"|"done"|"fail", role, text) from sub-agent coroutines
        self.waiting = []                      # questions not yet shown to the user
        self.asking = None                     # role whose question the user is currently answering
        self.answers = {}                      # role -> Future resolved with the user's reply
        self.results = {}

async def run_sub(sess, s, port):
    """Talk to one sub-agent; if it asks a question, park until the user's answer arrives, then resume it."""
    role = s["role"]
    try:
        client = await connect(f"http://127.0.0.1:{port}")
        msg = new_text_message(s["task"], role=1)
        while True:
            r = await consume(client.send_message(SendMessageRequest(message=msg)))
            if r["state"] == TaskState.TASK_STATE_INPUT_REQUIRED:
                fut = asyncio.get_running_loop().create_future(); sess.answers[role] = fut
                await sess.events.put(("ask", role, r["text"]))
                answer = await fut
                msg = new_text_message(answer, role=1, task_id=r["task_id"], context_id=r["context_id"])
                continue
            await sess.events.put(("done", role, "\n".join(r["artifacts"]) or r["text"])); break
        await client.close()
    except Exception as e:
        await sess.events.put(("fail", role, repr(e)))

class Lead(Runnable, AgentExecutor):
    def __init__(self): self.sessions = {}

    def run(self):
        serve("Lead", "LLM-driven lead that spawns sub-agents and relays their questions", 9300, self, "lead", "Plans, spawns, asks, merges")

    async def execute(self, context, event_queue):
        tid = context.task_id
        up = TaskUpdater(event_queue, tid, context.context_id)
        say = lambda t: up.update_status(TaskState.TASK_STATE_WORKING, message=new_text_message(t))
        sess = self.sessions.get(tid)
        try:
            if sess is None:                                                 # --- first call: plan + spawn
                await event_queue.enqueue_event(new_task_from_user_message(context.message))
                request = context.get_user_input()
                subtasks = await llm.plan(request)
                sess = self.sessions[tid] = Session(request, subtasks)
                await say(f"Plan: spawning {len(subtasks)} sub-agent(s): " + ", ".join(s["role"] for s in subtasks))
                ports = [free_port() for _ in subtasks]
                for s, p in zip(subtasks, ports):
                    sess.procs.append(Worker.popen(s["role"], p))
                await asyncio.gather(*[wait_for_card(p) for p in ports])
                sess.bg = [asyncio.create_task(run_sub(sess, s, p)) for s, p in zip(subtasks, ports)]
                await say("All sub-agents are up; dispatching work")
            else:                                                            # --- resumed: user answered
                role, sess.asking = sess.asking, None
                sess.answers[role].set_result(context.get_user_input())
                await say(f"Answer forwarded to {role}")

            while len(sess.results) < len(sess.subtasks):
                if sess.asking is None and sess.waiting:                     # relay next question to the human
                    role, q = sess.waiting.pop(0); sess.asking = role
                    await up.requires_input(new_text_message(f"[{role}] asks: {q}"))
                    return                                                   # yield; framework re-calls us on reply
                kind, role, text = await sess.events.get()
                if kind == "ask": sess.waiting.append((role, text))
                elif kind == "fail": raise RuntimeError(f"{role} failed: {text}")
                else:
                    sess.results[role] = text; await say(f"{role} finished")

            await say("Merging results")
            final = await llm.synthesize(sess.request, sess.results)
            await up.add_artifact([new_text_part(final)], name="answer")
            await up.complete()
            self.cleanup(tid)
        except Exception as e:
            await up.failed(new_text_message(f"lead failed: {e!r}")); self.cleanup(tid); raise

    def cleanup(self, tid):
        sess = self.sessions.pop(tid, None)
        if sess:
            for t in sess.bg: t.cancel()
            for p in sess.procs: p.terminate()
            for p in sess.procs: p.wait(timeout=10)
    async def cancel(self, context, event_queue): self.cleanup(context.task_id)

main = Lead.main

if __name__ == "__main__":
    main()
