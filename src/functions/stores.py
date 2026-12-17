"""The file stores a `files` role can read (functions.core.file_agent). `FileStore` is what every store offers; `FolderStore`
is a folder on this machine, a network share or a synced folder. Reading only.

The folder is the role's `endpoint`, which is always `@name`: it comes from .env, so no skill and no skillset can point at a
folder the person never listed. Inside it:
  - a path is relative and every part is checked, and what it really is (through links and junctions) must be inside the folder
  - the program's own folder, its work area and .env are never a root, nor inside one
  - only the files the role names (`files`) are given, and never hidden ones or ones that look like keys. A pattern without "/"
    is a file name in any folder (budget.csv, *.md); one with "/" is a path from the root (reports/*.csv), where "*" stays in
    its folder and "**" is any number of folders
  - a file over `max_bytes` is not read; a long text is given in pieces; a file that is not text is attached to the task's
    result whole (functions.results), and only its name, type and size are answered"""
import fnmatch
import os
from abc import ABC, abstractmethod
from pathlib import Path

from functions import connectors, env, properties, results
from functions.connectors import ConnectorError

STORES = ("folder",)
OPERATIONS = ("list", "find", "read")
DENIED = (".*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "id_rsa*", "id_ed25519*", "apikeys*", "secrets*")
MAX_ENTRIES = 200                     # of a listing or a search
MAX_SEEN = 5_000                      # files and folders one search looks at
PARAMS = {"list": [("path", False)], "find": [("pattern", True), ("path", False)],
          "read": [("path", False), ("start", False), ("max_chars", False)]}
TEXT = {"list": "the files and folders in a folder", "find": "files by name, such as *budget*, in the folder and below it",
        "read": "the text of one file, in pieces from `start`; without a path, the text of the files the role is set to "
                "(a file that is not text is attached to the result)"}
MAX_READ = 20                         # files one `read` without a path gives the text of


def parse_files(value) -> tuple[str, ...]:
    """The file patterns of a role: names, or paths from the store's root, with wildcards. ValueError for anything that could
    point outside the store."""
    given = value.split(",") if isinstance(value, str) else value
    items = tuple(str(p).strip().replace("\\", "/") for p in given if str(p).strip())
    if not items or len(items) > 50 or any(
            len(p) > 200 or ":" in p or any(ord(c) < 32 for c in p) or any(s in ("", ".", "..") for s in p.split("/")) for p in items):
        raise ValueError("files is a list of file names or paths inside the folder, with wildcards, such as budget.csv, *.md "
                         "or reports/**/*.csv")
    return items


def _matches(parts: list, pattern: list) -> bool:
    """Whether a path (lowercase segments) is one a pattern with "/" names; "**" stands for any number of folders."""
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return _matches(parts, pattern[1:]) or (bool(parts) and _matches(parts[1:], pattern))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pattern[0]) and _matches(parts[1:], pattern[1:])


def _reaches(folder: list, pattern: list) -> bool:
    """Whether a file below the folder could be one the pattern names."""
    if not folder:
        return bool(pattern)
    if not pattern:
        return False
    return pattern[0] == "**" or (fnmatch.fnmatchcase(folder[0], pattern[0]) and _reaches(folder[1:], pattern[1:]))


def _segments(pattern: str) -> list:
    """A pattern as segments, lowercase; a bare name is that name in any folder."""
    parts = pattern.lower().split("/")
    if len(parts) == 1:
        return ["**", *parts]
    return [p for i, p in enumerate(parts) if not (p == "**" and i and parts[i - 1] == "**")]


def parse_operations(value) -> tuple[str, ...]:
    """Which of list, find and read a role offers (all of them when it names none)."""
    items = tuple(p.strip() for p in (value.split(",") if isinstance(value, str) else value) if str(p).strip()) or OPERATIONS
    if bad := [p for p in items if p not in OPERATIONS]:
        raise ValueError(f"a files role's operations are {', '.join(OPERATIONS)}, not {bad[0][:40]!r}")
    return tuple(dict.fromkeys(items))


def hint(name: str) -> str:
    return f"{connectors.signature(name, PARAMS[name])}: {TEXT[name]}"


def denied(name: str) -> bool:
    return any(fnmatch.fnmatch(name.lower(), pattern) for pattern in DENIED)


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def root_problem(value: str) -> str:
    """Why `value` cannot be the folder of a store, or "". The text does not repeat the path."""
    if not value or not Path(value).is_absolute():
        return "the folder must be a full path"
    try: root = Path(value).resolve()
    except (OSError, ValueError): return "the folder cannot be looked up"
    own = [env.ROOT, env.works_dir()]
    if found := env.find():
        own.append(Path(found))
    for protected in (Path(p).resolve() for p in own):
        if _inside(root, protected) or _inside(protected, root):
            return "the folder holds, or is inside, the program's own files (its folder, works/ or .env)"
    if not root.is_dir():
        return "the folder does not exist"
    return ""


class FileStore(ABC):
    """What a store offers. Paths are relative to the store's root, with `/`."""

    @abstractmethod
    def list(self, path: str = "") -> dict: ...

    @abstractmethod
    def find(self, pattern: str, path: str = "") -> dict: ...

    @abstractmethod
    def read(self, path: str = "", start: int = 0, max_chars: int = connectors.RESULT_CHARS) -> dict: ...


class FolderStore(FileStore):
    def __init__(self, root: str, files=None, max_bytes: int = properties.DEFAULT_BYTES, within=()):
        """`files`: the patterns of the role. `within`: those of the roles it narrows; a file must be named by every group."""
        if why := root_problem(root):
            raise ConnectorError(why)
        self.root = Path(root).resolve()
        self.files = parse_files(files or properties.DEFAULT_FILES)
        self.groups = [[_segments(p) for p in parse_files(group)] for group in (self.files, *within)]
        self.max_bytes = max_bytes

    def wanted(self, rel: str) -> bool:
        """Whether the file at this path (from the root) is one the role gives."""
        parts = rel.lower().split("/")
        return not any(denied(p) for p in parts) and all(any(_matches(parts, p) for p in group) for group in self.groups)

    def reaches(self, rel: str) -> bool:
        """Whether a folder could hold such a file."""
        parts = rel.lower().split("/")
        return all(any(_reaches(parts, p) for p in group) for group in self.groups)

    def at(self, path) -> Path:
        """The real place of a path inside the store; ConnectorError if it is not inside, or is one that is never given."""
        if not isinstance(path, str) or len(path) > 1000:
            raise ConnectorError("a path is a text")
        parts = [p for p in path.replace("\\", "/").split("/") if p]
        if path.startswith(("/", "\\")) or any(p in (".", "..") or ":" in p or p[-1] in ". " or any(ord(c) < 32 for c in p) for p in parts):
            raise ConnectorError(f"{path[:80]!r} is not a path inside the store: give one such as reports/2026.csv")
        try: real = self.root.joinpath(*parts).resolve()
        except (OSError, ValueError): raise ConnectorError("that path cannot be looked up") from None
        if not _inside(real, self.root) or any(denied(p) for p in real.relative_to(self.root).parts):
            raise ConnectorError(f"{path[:80]!r} is not available in this store")
        return real

    def name_of(self, real: Path) -> str:
        return real.relative_to(self.root).as_posix()

    def entry(self, path: Path) -> dict | None:
        """One listed file or folder, or None for one the store does not give (hidden, another type, a link leading out)."""
        try:
            real = path.resolve()
            if not _inside(real, self.root) or denied(path.name) or any(denied(p) for p in real.relative_to(self.root).parts):
                return None
            if real.is_dir():
                return {"name": path.name, "type": "folder"} if real == self.root or self.reaches(self.name_of(real)) else None
            if not (real.is_file() and self.wanted(self.name_of(real))):
                return None
            return {"name": path.name, "type": "file", "size": real.stat().st_size}
        except (OSError, ValueError):
            return None

    def list(self, path: str = "") -> dict:
        folder = self.at(path)
        if not folder.is_dir():
            raise ConnectorError(f"there is no folder {path[:80]!r}")
        try: inside = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError: raise ConnectorError("the folder cannot be read") from None
        entries = [e for e in (self.entry(p) for p in inside) if e]
        out = {"path": self.name_of(folder) if folder != self.root else "", "entries": entries[:MAX_ENTRIES]}
        if len(entries) > MAX_ENTRIES: out["note"] = f"{len(entries)} entries: only the first {MAX_ENTRIES} are shown"
        return out

    def find(self, pattern: str, path: str = "") -> dict:
        if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > 100:
            raise ConnectorError("pattern is part of a file name, or a pattern such as *budget*.csv")
        wanted = pattern.strip().lower()
        if not any(c in wanted for c in "*?["):
            wanted = f"*{wanted}*"
        top = self.at(path)
        if not top.is_dir():
            raise ConnectorError(f"there is no folder {path[:80]!r}")
        found, stopped = self._walk(top, wanted)
        out = {"pattern": pattern, "files": found}
        if stopped: out["note"] = "the search stopped early: ask in a narrower folder"
        return out

    def _walk(self, top: Path, name_pattern: str = "*") -> tuple[list, bool]:
        """(the files the role gives below `top` whose name fits, whether the walk stopped before the end)."""
        found, seen = [], 0
        for folder, folders, files in os.walk(top, followlinks=False):
            here = Path(folder)
            # (a junction is not a "link" to os.walk, so where each folder really leads is checked here)
            folders[:] = sorted(f for f in folders if (self.entry(here / f) or {}).get("type") == "folder"
                                and (here / f).resolve() == here.resolve() / f)
            for name in sorted(files):
                seen += 1
                if fnmatch.fnmatch(name.lower(), name_pattern) and (entry := self.entry(here / name)):
                    found.append({"path": (here / name).relative_to(self.root).as_posix(), "size": entry["size"]})
            seen += len(folders)
            if len(found) >= MAX_ENTRIES or seen >= MAX_SEEN:
                return found[:MAX_ENTRIES], True
        return found, False

    def read(self, path: str = "", start: int = 0, max_chars: int = connectors.RESULT_CHARS) -> dict:
        for name, value, low, top in (("start", start, 0, 10**9), ("max_chars", max_chars, 1, connectors.RESULT_CHARS)):
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= top:
                raise ConnectorError(f"{name} is a whole number from {low} to {top}")
        if not path:
            if start:
                raise ConnectorError("start goes with a path")
            return self.read_all(max_chars)
        real = self.at(path)
        if not real.is_file() or not self.wanted(self.name_of(real)):
            raise ConnectorError(f"there is no readable file {path[:80]!r} (this store gives {', '.join(self.files)})")
        try:
            if real.stat().st_size > self.max_bytes:
                raise ConnectorError(f"the file is {real.stat().st_size} bytes, over this role's limit of {self.max_bytes}")
            with real.open("rb") as f:
                data = f.read(self.max_bytes + 1)[:self.max_bytes]
        except OSError:
            raise ConnectorError("the file cannot be read") from None
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16", errors="replace")
        elif b"\x00" in data or "." + real.name.rpartition(".")[2].lower() in results.BINARY_TYPES:
            return self.attach(real, data, start)
        else:
            text = data.decode("utf-8-sig", errors="replace")
        end = start + max_chars
        return {"path": self.name_of(real), "length": len(text), "text": text[start:end], "next_start": end if end < len(text) else None}

    def attach(self, real: Path, data: bytes, start: int) -> dict:
        """A file that is not text goes to the human whole, as an attachment of the result."""
        if start:
            raise ConnectorError("the file is not text: it cannot be read from a position")
        kind = results.guess_type(real.name)
        if results.is_textual(kind):                              # it says text and is not
            kind = results.OCTETS
        try: info = results.attach(real.name, data, kind)
        except ValueError as e: raise ConnectorError(str(e)) from None
        return {"path": self.name_of(real), "attached": info, "note": "not a text file: it is attached to the result"}

    def read_all(self, max_chars: int) -> dict:
        """The text of the files the role is set to, in the order of their paths, `max_chars` in all."""
        found, stopped = self._walk(self.root)
        paths = sorted((f["path"] for f in found), key=str.lower)
        if not paths:
            raise ConnectorError(f"there is no file that is {', '.join(self.files)}")
        files, skipped, left, at = [], [], max_chars, 0
        while at < len(paths) and left > 0 and len(files) < MAX_READ:
            try:
                one = self.read(paths[at], 0, left)
                files.append(one)
                left -= len(one.get("text", ""))
            except ConnectorError as e:
                skipped.append({"path": paths[at], "why": str(e)})
            at += 1
        out = {"files": files}
        if skipped: out["skipped"] = skipped
        if at < len(paths): out["not_read"] = paths[at:]
        if stopped: out["note"] = "there may be more files: the search stopped early"
        elif at < len(paths): out["note"] = "not every file fitted: read the others by path"
        return out


def open_store(kind: str, root: str, files=None, max_bytes: int = properties.DEFAULT_BYTES, within=()) -> FileStore:
    if kind != "folder":
        raise ConnectorError(f"there is no store of type {kind!r}; there is: {', '.join(STORES)}")
    return FolderStore(root, files, max_bytes, within)
