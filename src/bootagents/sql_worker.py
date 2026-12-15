"""The agent process for sql roles (kind: sql), in its own executable:
    python -m bootagents.sql_worker <role> <port> [--depth N] [--budget N] [--parent-port P]
It is Worker for the one kind it hosts. The code that reads and writes the databases is in the `bootagents-sql` PyInstaller
build only, so a role whose skill names this runnable is started from that build (see Runnable.executable and
bootagents.spec). From source it is just a module."""
from bootagents.worker import Worker


class SQLWorker(Worker):
    kinds = ("sql",)
    executable = "bootagents-sql"


main = SQLWorker.main

if __name__ == "__main__":
    main()
