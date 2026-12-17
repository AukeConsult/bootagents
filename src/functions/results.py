"""What an agent returns: always a text, with its media type, and possibly attachments.

**What goes where:** what another agent has to work on goes in the text; what only the human needs is an attachment (a file or
binary object). Models never see the content of an attachment, only its name, type and size. A parent agent adds its
sub-agents' attachments to its own result, so they reach the result of the task, and the monitor saves them with the session.

On the wire the result is one A2A artifact: a text part (`media_type` says whether it is JSON) and a `raw` part per
attachment. The A2A library does the base64 encoding and decoding, so everything here handles plain bytes.

A tool or a handler makes an attachment with `attach(name, data)` while it runs; `tools.run` collects what it made and, when the
call succeeded, adds it to the task's (`use`, set by Agent.execute)."""
import contextlib
import contextvars
import json
import mimetypes
import re
from dataclasses import dataclass

from functions import filters, vault

TEXT, JSON = "text/plain", "application/json"
RETURNS = ("text", "json")             # what a role's `returns` property may say
MAX_BYTES = 10_000_000                 # one attachment
MAX_COUNT = 20                         # attachments of one task
MAX_TOTAL = 25_000_000                 # bytes of all of them
MAX_NAME = 80                          # characters of a file name
OCTETS = "application/octet-stream"

# By suffix, ours first: what the system says depends on the machine (Windows calls a .csv an Excel file).
TEXT_TYPES = {".txt": "text/plain", ".log": "text/plain", ".md": "text/markdown", ".csv": "text/csv",
              ".tsv": "text/tab-separated-values", ".json": JSON, ".xml": "application/xml", ".yaml": "application/yaml",
              ".yml": "application/yaml", ".html": "text/html", ".py": "text/x-python", ".js": "text/javascript",
              ".sql": "application/sql", ".svg": "image/svg+xml"}
BINARY_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp", ".zip": "application/zip", ".gz": "application/gzip",
                ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}
_MEDIA = re.compile(r"[\w!#$&^.+-]{1,60}/[\w!#$&^.+-]{1,120}")
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)      # file names Windows keeps for itself


@dataclass(frozen=True)
class Attachment:
    name: str                          # a plain file name, never a path
    media_type: str
    data: bytes

    def info(self) -> dict:
        """Everything about it but the content."""
        return {"name": self.name, "media_type": self.media_type, "size": len(self.data)}


def clean_name(name) -> str:
    """A safe file name from whatever was given: no folders, no characters a file system refuses, not hidden, not too long."""
    name = re.split(r"[\\/]", str(name or ""))[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    if len(name) > MAX_NAME:
        stem, dot, suffix = name.rpartition(".")
        name = stem[:MAX_NAME - len(suffix) - 1] + "." + suffix if dot and len(suffix) < 12 else name[:MAX_NAME]
    if _RESERVED.fullmatch(name):
        name = "_" + name
    return name or "attachment"


def guess_type(name: str) -> str:
    """The media type of a file name."""
    suffix = "." + name.rpartition(".")[2].lower() if "." in name else ""
    return TEXT_TYPES.get(suffix) or BINARY_TYPES.get(suffix) or mimetypes.guess_type(name)[0] or OCTETS


def is_textual(media_type: str) -> bool:
    return media_type.startswith("text/") or media_type.endswith(("json", "xml", "yaml", "javascript", "sql"))


def make(name, data, media_type: str | None = None) -> Attachment:
    """A checked attachment. A held credential is removed from a text file; a binary one that holds it is refused (one packed
    inside a zip, PDF or office file cannot be seen). ValueError for one that is too large."""
    name = clean_name(filters.out(str(name)))
    media_type = (media_type or guess_type(name)).split(";")[0].strip().lower()
    if not _MEDIA.fullmatch(media_type):
        media_type = OCTETS
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("an attachment's content is a text or bytes")
    data = bytes(data)
    checked = False
    if is_textual(media_type):
        try:
            data = filters.out(vault.scrub(data.decode("utf-8"))).encode("utf-8")
            checked = True
        except UnicodeDecodeError: pass                      # not UTF-8: checked as binary below
    if filters.active() and not checked:
        raise ValueError(f"the file {name} is not a text, so the result filter cannot check it: it is not passed on")
    if found := vault.found_in(data):
        raise ValueError(f"the file {name} holds the credential {found} and is not passed on")
    if len(data) > MAX_BYTES:
        raise ValueError(f"the file {name} is {len(data):,} bytes; an attachment may be at most {MAX_BYTES:,}")
    return Attachment(name, media_type, data)


def add(into: list, new) -> None:
    """Add attachments to a list (one that is there already is not added twice), held to the limits: ValueError, and nothing
    is added, if they would not fit."""
    fresh = []
    for a in new:
        if a not in into and a not in fresh:
            fresh.append(a)
    if len(into) + len(fresh) > MAX_COUNT:
        raise ValueError(f"a task may have at most {MAX_COUNT} attachments")
    if sum(len(a.data) for a in (*into, *fresh)) > MAX_TOTAL:
        raise ValueError(f"the attachments of a task may be at most {MAX_TOTAL:,} bytes together")
    into += fresh


def describe(attachments) -> str:
    """`a.csv (text/csv, 12 bytes), ...` for a log line or a model."""
    return ", ".join(f"{a.name} ({a.media_type}, {len(a.data):,} bytes)" for a in attachments)


# ---- collecting what tools make
_task: contextvars.ContextVar = contextvars.ContextVar("task_attachments", default=None)     # the running task's list
_call: contextvars.ContextVar = contextvars.ContextVar("call_attachments", default=None)     # the running tool call's


def use(attachments: list) -> contextvars.Token:
    """From here on, in this context, `attachments` is the task's list. Undo with reset(token)."""
    return _task.set(attachments)


def reset(token: contextvars.Token) -> None:
    _task.reset(token)


def task_list() -> list:
    """The attachments of the task that is running (an empty throw-away list outside one)."""
    held = _task.get()
    return [] if held is None else held


@contextlib.contextmanager
def collect():
    """While this runs, attach() puts what it makes in the list it yields (used by tools.run, and by tests of a handler)."""
    made: list = []
    token = _call.set(made)
    try: yield made
    finally: _call.reset(token)


def attach(name: str, data, media_type: str | None = None) -> dict:
    """Attach a file to the result of the task, from inside a tool or a handler. Returns its name, type and size (which is what
    the tool should return: the content is for the human, not for a model). ValueError if it does not fit."""
    made = _call.get()
    if made is None:
        raise RuntimeError("attach() works only while a tool or a handler runs")
    one = make(name, data, media_type)
    add(made, [one])
    add(list(task_list()), made)            # fits with what the task already has, or the call fails now and says why
    return one.info()


# ---- the text
def as_json(text: str) -> str | None:
    """The JSON a result text holds: the text itself, or what is inside one ``` fence around all of it. None if it is not JSON."""
    s = text.strip()
    if m := re.fullmatch(r"```(?:json)?[ \t]*\n(.*?)\n?```", s, re.S):
        s = m.group(1).strip()
    try: json.loads(s)
    except ValueError: return None
    return s


def type_of(text: str) -> str:
    """What a result text is: JSON when it is a JSON object or array, else plain text."""
    s = text.strip()
    if s[:1] in ("{", "["):
        try:
            json.loads(s)
            return JSON
        except ValueError:
            pass
    return TEXT


# ---- the wire
def parts(text: str, media_type: str, attachments) -> list:
    """The parts of the result artifact: the text first, then one `raw` part per attachment."""
    from a2a.helpers import new_raw_part, new_text_part
    return [new_text_part(text, media_type=media_type),
            *[new_raw_part(a.data, media_type=a.media_type, filename=a.name) for a in attachments]]


def read(artifact) -> tuple[str, list]:
    """(media type of the text, attachments) of a result artifact. It comes from another process, so names and sizes are
    checked again here; ValueError if there is more than a task may have."""
    media_type, found = "", []
    for part in artifact.parts:
        if part.HasField("text"):
            media_type = media_type or part.media_type
        elif part.HasField("raw"):
            if len(part.raw) > MAX_BYTES:
                raise ValueError(f"an attachment is over {MAX_BYTES:,} bytes")
            kind = part.media_type if _MEDIA.fullmatch(part.media_type) else OCTETS
            add(found, [Attachment(clean_name(part.filename), kind, bytes(part.raw))])
    return media_type, found
