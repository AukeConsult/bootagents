"""Ports without a port authority: an agent never has a number chosen for it, it takes one from the operating system and says
what it got.

  preferred(name)       the port a standing agent prefers: its standard one, or BOOTAGENTS_<NAME>_PORT (.env / environment)
  bind(preferred)       open this process's listening socket on 127.0.0.1. The preferred port is tried first (the fixed ports
                        of the page, lead, ...); if it is taken, or none was asked for (0), the OS picks any free port. The
                        socket is exclusive and is handed to the web server already listening, so nothing can take the port
                        between "chosen" and "served", which is the race a pre-picked free port has.
  announce / wait_announced
                        how a parent learns its child's real port: the parent starts the child with `--announce <file>`, the
                        child writes its port there as soon as it is bound (atomically), and the parent waits for the file
                        while watching that the child is still alive.
  pid_alive             whether a process exists; a registry entry whose process is gone is stale and can be dropped at once.

Nothing here is shared state: no lock, no port table, no server. Agents find each other through the registry (each agent
writes its own entry, functions.registry), and every conflict is settled by the OS at bind time."""
import asyncio, ctypes, os, socket, sys, tempfile, time, uuid
from pathlib import Path

HOST = "127.0.0.1"
STANDARD = {"monitor": 9000, "lead": 9300, "dummy": 9400, "context": 9500,      # the ports the standing agents prefer, and
            "web": 9600, "sql": 9700}                                           # the ones run by hand from the web and sql executables


def preferred(name: str) -> int:
    """The port the standing agent `name` (monitor, lead, dummy, context, web, sql) would like: BOOTAGENTS_<NAME>_PORT from the
    environment or .env, else its standard port. A value that is not a port number (1 to 65535) is ignored. It is still only
    a preference: if the port is taken the agent listens on a free one (see bind)."""
    value = os.environ.get(f"BOOTAGENTS_{name.upper()}_PORT", "").strip()
    return int(value) if value.isdigit() and 1 <= int(value) <= 65535 else STANDARD[name]
NOTES = Path(tempfile.gettempdir()) / "bootagents-announce"       # where children write the port they got (one file each)


def bind(preferred: int = 0, host: str = HOST) -> socket.socket:
    """A listening socket on `host`. Tries the preferred port first and falls back to a port chosen by the OS; the caller
    sees which one it got in sock.getsockname()[1]. The socket is exclusive: where the platform allows sharing a port
    between sockets (Windows without SO_EXCLUSIVEADDRUSE) a second bind would otherwise "succeed" and steal traffic."""
    for port in ([preferred, 0] if preferred else [0]):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32": sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else: sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            sock.listen(128)
            return sock
        except OSError:
            sock.close()
            if port == 0: raise                                    # not even the OS can give us a port: nothing to fall back to
    raise AssertionError("unreachable")


def new_announce() -> str:
    """A fresh, unused path for a child to announce its port in."""
    NOTES.mkdir(parents=True, exist_ok=True)
    return str(NOTES / f"{os.getpid()}-{uuid.uuid4().hex}.port")


def announce(path: str, port: int) -> None:
    """Tell the parent which port this process got. Written to a temporary name and renamed, so the parent never reads half of it."""
    tmp = Path(path + ".tmp")
    tmp.write_text(str(port))
    os.replace(tmp, path)


async def wait_announced(path: str, proc=None, timeout: float = 30.0) -> int:
    """The port a child announced in `path`. Fails at once if the child's process (proc) has exited without announcing
    (on Windows a connection to a closed port takes ~2 s to fail, so waiting on the port itself would be slow), and after
    `timeout` seconds. The file is removed once read."""
    deadline = time.monotonic() + timeout
    note = Path(path)
    while True:
        try:
            port = int(note.read_text())
        except (FileNotFoundError, ValueError, PermissionError):
            pass            # not there yet, or half there; PermissionError: Windows refuses to open a file in the instant
                            # the child renames it into place (or a virus scanner has it), and the next try works
        else:
            try: note.unlink(missing_ok=True)
            except OSError: pass                                  # same moment, same reason; a left-over note is harmless
            return port
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"an agent will not come up: its process exited with code {proc.returncode} before it had a port")
        if time.monotonic() > deadline:
            raise RuntimeError(f"an agent never announced a port within {timeout:.0f}s")
        await asyncio.sleep(0.05)


def take_option(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    """Pull `flag value` (or `flag=value`) out of an argument list: (value or None, the other arguments)."""
    rest, value, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a == flag and i + 1 < len(argv): value, i = argv[i + 1], i + 2; continue
        if a.startswith(flag + "="): value, i = a.split("=", 1)[1], i + 1; continue
        rest.append(a); i += 1
    return value, rest


def pid_alive(pid) -> bool:
    """Whether a process with this id exists. Never signals it (on Windows os.kill would terminate it)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)             # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel.GetLastError() == 5                       # access denied: it exists, we may not look at it
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
