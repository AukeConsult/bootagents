"""Start the whole thing and leave it running: the monitor page (http://127.0.0.1:9000), the lead agent (port 9300) and the
context agent (port 9500), which writes a summary after each step of a task. Open the page, pick an agent, write a task
and send it; the agent's log, questions, context and result show up on the page. Those are the ports each prefers; one that
is taken is replaced by a free port the OS picks, and the address printed at start-up is the real one.

    bootagents-server                     (Ctrl+C stops it and everything it started)

Other top-level agents (bootagents-dummy, bootagents-worker <role> <port>) show up in the page's agent list once they run."""
import asyncio, sys, time
from functions import llm, ports
from functions.core.runnable import Runnable, wait_for_http
from bootagents.context import Context
from bootagents.lead import Lead
from bootagents.monitor import Monitor


class Server(Runnable):
    def run(self):
        notes = [ports.new_announce() for _ in range(3)]
        procs = [Monitor.popen(announce=notes[0]), Lead.popen(announce=notes[1]), Context.popen(announce=notes[2])]
        try:
            page, lead, context = asyncio.run(self.wait_until_up(procs, notes))
            print(f"mode: {'LIVE Claude' if llm.LIVE else 'OFFLINE stand-in'}\n"
                  f"page: http://127.0.0.1:{page}   (lead on {lead}, context on {context}; Ctrl+C to stop)", flush=True)
            while all(p.poll() is None for p in procs):
                time.sleep(0.5)
            print("a process stopped unexpectedly; shutting down", file=sys.stderr, flush=True)
        except KeyboardInterrupt:
            pass
        except RuntimeError as e:                                  # for example: a process exited before it was up
            print(f"could not start: {e}", file=sys.stderr, flush=True)
            sys.exit(1)
        finally:
            self.stop(procs)

    @staticmethod
    async def wait_until_up(procs, notes) -> list[int]:
        """The real ports of the page, the lead and the context agent, once all three answer."""
        page, lead, context = await asyncio.gather(*[ports.wait_announced(n, p) for n, p in zip(notes, procs)])
        monitor, lead_proc, context_proc = procs
        await asyncio.gather(wait_for_http(f"http://127.0.0.1:{page}/api/agents", monitor),
                             wait_for_http(f"http://127.0.0.1:{lead}/.well-known/agent-card.json", lead_proc),
                             wait_for_http(f"http://127.0.0.1:{context}/.well-known/agent-card.json", context_proc))
        return [page, lead, context]


main = Server.main

if __name__ == "__main__":
    main()
