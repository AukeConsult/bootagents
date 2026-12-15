"""Start the whole thing and leave it running: the monitor page (http://127.0.0.1:9000) and the lead agent (port 9300).
Open the page, pick an agent, write a task and send it; the agent's log, questions and result show up on the page.

    bootagents-server                     (Ctrl+C stops it and everything it started)

Other top-level agents (bootagents-dummy, bootagents-worker <role> <port>) show up in the page's agent list once they run."""
import asyncio, sys, time
from functions import llm
from functions.core.runnable import Runnable, wait_for_http
from bootagents.lead import Lead
from bootagents.monitor import PORT, Monitor


class Server(Runnable):
    def run(self):
        procs = [Monitor.popen(), Lead.popen()]
        try:
            asyncio.run(self.wait_until_up(procs))
            print(f"mode: {'LIVE Claude' if llm.LIVE else 'OFFLINE stand-in'}\n"
                  f"page: http://127.0.0.1:{PORT}   (Ctrl+C to stop)", flush=True)
            while all(p.poll() is None for p in procs):
                time.sleep(0.5)
            print("a process stopped unexpectedly; shutting down", file=sys.stderr, flush=True)
        except KeyboardInterrupt:
            pass
        except RuntimeError as e:                                  # for example: port 9000 or 9300 is already in use
            print(f"could not start: {e}", file=sys.stderr, flush=True)
            sys.exit(1)
        finally:
            self.stop(procs)

    @staticmethod
    async def wait_until_up(procs):
        monitor, lead = procs
        await asyncio.gather(wait_for_http(f"http://127.0.0.1:{PORT}/api", monitor),
                             wait_for_http("http://127.0.0.1:9300/.well-known/agent-card.json", lead))


main = Server.main

if __name__ == "__main__":
    main()
