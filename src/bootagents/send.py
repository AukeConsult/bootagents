"""Send one task to a running agent and print its result: you are the human, from the console.

    bootagents-send <port|url> "task text"      the agent must already be running (bootagents-dummy, -lead, -worker ...)
    "task text" | bootagents-send 9400          the task can also come from stdin

The agent's log lines go to stderr (hide them with -q), so stdout holds only the result and can be piped. If the agent
asks a question, it is printed to stderr and the answer is read from stdin. Exit code: 0 completed, 1 the task failed,
2 no agent answering."""
import argparse, asyncio, httpx, sys, time
from a2a.types import TaskState
from functions.core.runnable import Runnable
from functions.serve import send_task


def err(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


class Send(Runnable):
    def __init__(self, url: str, task: str, quiet: bool = False):
        super().__init__()
        self.url, self.task, self.quiet = url, task, quiet

    @classmethod
    def from_argv(cls, argv):
        p = argparse.ArgumentParser(prog="bootagents-send", description="Send one task to a running agent.")
        p.add_argument("target", help="the agent's port (for example 9400) or its URL")
        p.add_argument("task", nargs="*", help="the task text; leave out (or give -) to read it from stdin")
        p.add_argument("-q", "--quiet", action="store_true", help="do not show the agent's log lines")
        a = p.parse_args(argv)
        if "://" in a.target: url = a.target.rstrip("/")
        elif a.target.isdigit(): url = f"http://127.0.0.1:{a.target}"
        else: p.error(f"target must be a port number or a URL, not {a.target!r}")
        task = " ".join(a.task) if a.task and a.task != ["-"] else sys.stdin.read()
        task = task.lstrip("﻿").strip()                  # PowerShell puts a byte-order mark in front of piped text
        if not task: p.error("no task given")
        return cls(url, task, a.quiet)

    def run(self):
        for stream in (sys.stdout, sys.stderr): stream.reconfigure(errors="replace")   # odd characters must not crash it
        sys.exit(asyncio.run(self.session()))

    async def session(self) -> int:
        try:
            httpx.get(f"{self.url}/.well-known/agent-card.json", timeout=5.0).raise_for_status()
        except Exception:
            err(f"no agent answering at {self.url}; start one first, for example: bootagents-dummy")
            return 2
        t0 = time.time()
        def on_status(state, text):
            if text and not self.quiet: err(f"[+{time.time() - t0:4.1f}s] {text}")
        async def ask(question):
            err(f"\n  ? {question}")
            try: return (await asyncio.to_thread(input, "  your answer> ")).strip() or "no preference"
            except EOFError: return "no preference"
        r = await send_task(self.url, self.task, on_status=on_status, ask=ask)
        if r["state"] == TaskState.TASK_STATE_COMPLETED:
            print("\n".join(r["artifacts"]) or r["text"], flush=True)
            return 0
        err(f"FAILED: {r['text'] or r['state']}")
        return 1


main = Send.main

if __name__ == "__main__":
    main()
