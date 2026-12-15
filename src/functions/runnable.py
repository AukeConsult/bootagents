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
        Works from inside a process that was itself started with `python -m <module>` (where the class's module is
        reported as __main__) by looking up the real module name."""
        module = cls.__module__
        if module == "__main__":
            spec = getattr(sys.modules["__main__"], "__spec__", None)
            if spec is None:
                raise RuntimeError(f"cannot start {cls.__name__}: run it with `python -m <module>`, not as a script")
            module = spec.name
        return subprocess.Popen([sys.executable, "-m", module, *map(str, args)])
