"""One entry point for every runnable: `bootagents <command> [args...]`, also `python -m bootagents <command>`.

    bootagents server                       the web page + lead + context agent (what bootagents-server does)
    bootagents demo "request"               the same as bootagents-demo; likewise lead, worker, dummy, context, send, monitor
    bootagents -m bootagents.monitor        run any module the way `python -m` would

This is what the PyInstaller exe runs (see bootagents.spec). A frozen exe has no `python -m`, so `Runnable.popen`, which
starts a child as `<sys.executable> -m <module> <args>`, starts the exe itself with `-m`, and this module then runs the
module as `__main__`, the same as Python would."""
import runpy, sys

COMMANDS = ("server", "demo", "monitor", "lead", "worker", "dummy", "context", "send")
USAGE = f"usage: bootagents {{{'|'.join(COMMANDS)}}} [args...]\n       bootagents -m <module> [args...]"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 2 and argv[0] == "-m":
        module, rest = argv[1], argv[2:]
    elif argv and argv[0] in COMMANDS:
        module, rest = f"bootagents.{argv[0]}", argv[1:]
    else:
        print(USAGE, file=sys.stderr)
        return 0 if argv[:1] in (["-h"], ["--help"]) else 2
    sys.argv = [module, *rest]                      # the module reads its arguments from sys.argv, as under python -m
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
