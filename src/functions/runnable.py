"""Base class for everything that can be started as its own process (lead, worker, monitor, demo).

A subclass implements run(), and overrides from_argv() if it takes command-line arguments. Exposing
`main = MyRunnable.main` in its module gives a console-script / `python -m` entry point, and
`MyRunnable.popen(...)` starts it as a child process from anywhere."""
import subprocess, sys
from abc import ABC, abstractmethod


class Runnable(ABC):
    @abstractmethod
    def run(self) -> None:
        """Do the work of this process; return when it is finished."""

    @classmethod
    def from_argv(cls, argv: list[str]) -> "Runnable":
        """Build an instance from command-line arguments (default: no arguments)."""
        return cls()

    @classmethod
    def main(cls, argv: list[str] | None = None) -> None:
        """Process entry point: parse arguments, then run."""
        cls.from_argv(sys.argv[1:] if argv is None else argv).run()

    @classmethod
    def popen(cls, *args) -> subprocess.Popen:
        """Start this runnable in a new Python process: python -m <module of cls> <args...>.
        Call it on the class as imported from its package, not from inside the module run as __main__."""
        return subprocess.Popen([sys.executable, "-m", cls.__module__, *map(str, args)])
