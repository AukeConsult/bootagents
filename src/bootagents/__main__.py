"""One entry point for every runnable: `bootagents <command> [args...]`, also `python -m bootagents <command>`.

    bootagents server                       the web page + lead + context agent (what bootagents-server does)
    bootagents demo "request"               the same as bootagents-demo; likewise lead, worker, dummy, context, send, monitor
    bootagents web <role> <port>            a web agent (the bootagents-web build); sql: a sql agent (the bootagents-sql build)
    bootagents -m client.monitor            run any module the way `python -m` would

This is what the PyInstaller exes run (see bootagents.spec: bootagents, bootagents-web and bootagents-sql, each with its
own set of modules, all with this entry point). A frozen exe has no `python -m`, so `Runnable.popen`, which
starts a child as `<sys.executable> -m <module> <args>`, starts the exe itself with `-m`, and this module then runs the
module as `__main__`, the same as Python would."""
import runpy, sys

COMMANDS = {name: f"bootagents.{name}" for name in ("server", "lead", "worker", "dummy", "context")}
COMMANDS |= {name: f"client.{name}" for name in ("demo", "monitor", "send")}      # the human's side (src/client)
COMMANDS |= {"web": "bootagents.web_worker", "sql": "bootagents.sql_worker"}      # these two run in their own builds
USAGE = f"usage: bootagents {{{'|'.join(COMMANDS)}}} [args...]\n       bootagents -m <module> [args...]"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 2 and argv[0] == "-m":
        module, rest = argv[1], argv[2:]
    elif argv and argv[0] in COMMANDS:
        module, rest = COMMANDS[argv[0]], argv[1:]
    else:
        print(USAGE, file=sys.stderr)
        return 0 if argv[:1] in (["-h"], ["--help"]) else 2
    sys.argv = [module, *rest]                      # the module reads its arguments from sys.argv, as under python -m
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
