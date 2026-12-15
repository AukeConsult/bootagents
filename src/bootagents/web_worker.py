"""The agent process for web roles (kind: web), in its own executable:
    python -m bootagents.web_worker <role> <port> [--depth N] [--budget N] [--parent-port P]
It is Worker for the one kind it hosts. The reading and searching code (and, later, a browser, which is a very large
dependency) is in the `bootagents-web` PyInstaller build only, so the main exe stays small: a role whose skill names this
runnable is started from that build (see Runnable.executable and bootagents.spec). From source it is just a module."""
from bootagents.worker import Worker
from functions import ports


class WebWorker(Worker):
    kinds = ("web",)
    default_port = ports.preferred("web")           # 9600, or BOOTAGENTS_WEB_PORT: when started by hand with a role and no port
    executable = "bootagents-web"


main = WebWorker.main

if __name__ == "__main__":
    main()
