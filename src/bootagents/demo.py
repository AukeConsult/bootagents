
"""You are the human. Sends one request to the lead; whenever a sub-agent needs input you are asked, and your reply
goes back to that sub-agent.  bootagents-demo "request"   (answers are read from the terminal)"""
import asyncio, subprocess, sys, httpx, time
from a2a.helpers import new_text_message
from a2a.types import SendMessageRequest, TaskState
from bootagents.serve import connect, consume
from bootagents import llm

DEFAULT_REQUEST = "Compare SQLite, Postgres and DuckDB for a small analytics app, and suggest which to pick."
T0 = time.time()
def log(m): print(f"[+{time.time()-T0:4.1f}s] {m}", flush=True)

async def ask_human(q):
    print(f"\n  ? {q}", flush=True)
    try: return (await asyncio.to_thread(input, "  your answer> ")).strip() or "no preference"
    except EOFError: return "no preference"

async def run(REQUEST):
    procs = [subprocess.Popen([sys.executable, "-m", f"bootagents.{m}"]) for m in ("monitor", "lead")]
    try:
        async with httpx.AsyncClient() as h:
            for _ in range(60):
                try: await h.get("http://127.0.0.1:9300/.well-known/agent-card.json"); break
                except Exception: await asyncio.sleep(0.2)
        print(f"mode: {'LIVE Claude' if llm.LIVE else 'OFFLINE stand-in'} | monitor: http://127.0.0.1:9000\nrequest: {REQUEST}\n", flush=True)
        client = await connect("http://127.0.0.1:9300")
        msg, ids = new_text_message(REQUEST, role=1), {}
        while True:
            r = await consume(client.send_message(SendMessageRequest(message=msg)),
                              on_status=lambda st, t: t and log(t))
            if r["state"] == TaskState.TASK_STATE_INPUT_REQUIRED:
                ans = await ask_human(r["text"])
                msg = new_text_message(ans, role=1, task_id=r["task_id"], context_id=r["context_id"])
                continue
            print("\n=== FINAL ANSWER ===\n" + "\n".join(r["artifacts"])); break
        await client.close()
    finally:
        for p in procs: p.terminate()

def main():
    asyncio.run(run(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_REQUEST))

if __name__ == "__main__":
    main()
