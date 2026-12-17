"""You are the human. Sends one request to the lead; whenever a sub-agent needs input you are asked, and your reply
goes back to that sub-agent.  bootagents-demo "request"   (answers are read from the terminal)"""
import asyncio, time
from a2a.types import TaskState
from functions.core.runnable import Runnable, wait_for_http
from functions.serve import send_task
from functions import llm, ports, results, tokens
from bootagents.lead import Lead
from bootagents.monitor import Monitor

DEFAULT_REQUEST = "Compare SQLite, Postgres and DuckDB for a small analytics app, and suggest which to pick."
T0 = time.time()
def log(m): print(f"[+{time.time()-T0:4.1f}s] {m}", flush=True)

async def ask_human(q):
    print(f"\n  ? {q}", flush=True)
    try: return (await asyncio.to_thread(input, "  your answer> ")).strip() or "no preference"
    except EOFError: return "no preference"

class Demo(Runnable):
    def __init__(self, request=DEFAULT_REQUEST):
        super().__init__()
        self.request = request

    @classmethod
    def from_argv(cls, argv): return cls(argv[0]) if argv else cls()

    def run(self): asyncio.run(self.session())

    async def session(self):
        notes = [ports.new_announce(), ports.new_announce()]
        procs = [Monitor.popen(announce=notes[0]), Lead.popen(announce=notes[1])]
        try:
            page, lead = await asyncio.gather(*[ports.wait_announced(n, p) for n, p in zip(notes, procs)])   # the real ports
            await wait_for_http(f"http://127.0.0.1:{lead}/.well-known/agent-card.json", procs[1])
            print(f"mode: {'LIVE Claude' if llm.configured() else 'OFFLINE stand-in'} | monitor: http://127.0.0.1:{page}\nrequest: {self.request}\n", flush=True)
            r = await send_task(f"http://127.0.0.1:{lead}", self.request, on_status=lambda st, t: t and log(t),
                                ask=ask_human)
            if r["state"] == TaskState.TASK_STATE_COMPLETED:
                print("\n=== FINAL ANSWER ===\n" + "\n".join(r["artifacts"]))
                if r.get("attachments"): print(f"\nattachments (not saved by the demo): {results.describe(r['attachments'])}")
                if tokens.describe(r.get("tokens")): print(f"\ntokens: {tokens.describe(r['tokens'])}")
            else:
                print(f"\n=== FAILED ===\n{r['text']}")
        finally:
            for p in procs: p.terminate()

main = Demo.main

if __name__ == "__main__":
    main()
