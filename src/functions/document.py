"""The document built up by the tasks sent from the web page: when a task is sent its text is added, and when its run
finishes the result (or the reason it failed) is added after it. Entries are numbered by task, so results of tasks that
overlap can still be matched to their task. Kept in memory by the process serving the page, like the runs."""
import time
from dataclasses import dataclass, field


@dataclass
class Entry:
    n: int                      # the task number
    kind: str                   # "input" | "result" | "failed"
    role: str                   # the agent the task went to
    text: str
    gen: int = 0                # which version of the document it was added to (see Document.clear)
    at: float = field(default_factory=time.time)

    def heading(self) -> str:
        return {"input": f"Task {self.n} → {self.role}",
                "result": f"Result of task {self.n} ({self.role})",
                "failed": f"Task {self.n} failed ({self.role})"}[self.kind]


def quote(text: str) -> str:
    """Text as a Markdown blockquote, so whatever an agent wrote (headings, fences) cannot break the document's structure."""
    return "\n".join(f"> {line}" if line else ">" for line in (text.strip() or "(empty)").splitlines())


class Document:
    def __init__(self):
        self.entries: list[Entry] = []
        self.count = 0          # tasks added so far in this version
        self.gen = 0            # bumped by clear(), so results of tasks sent before it are not added to the new document

    def add_input(self, role: str, text: str) -> Entry:
        """Add a task as it is sent; the returned entry is what the result is added against."""
        self.count += 1
        entry = Entry(self.count, "input", role, text, self.gen)
        self.entries.append(entry)
        return entry

    def add_result(self, task: Entry, text: str, ok: bool = True) -> None:
        """Add the outcome of the task (a result, or the reason it failed). Ignored if the document was cleared since."""
        if task.gen == self.gen:
            self.entries.append(Entry(task.n, "result" if ok else "failed", task.role, text, task.gen))

    def clear(self) -> None:
        self.entries, self.count = [], 0
        self.gen += 1

    def snapshot(self) -> list[dict]:
        return [dict(n=e.n, kind=e.kind, role=e.role, text=e.text, heading=e.heading()) for e in self.entries]

    def markdown(self) -> str:
        out = ["# Document", ""]
        for e in self.entries:
            out += [f"## {e.heading()}", "", quote(e.text), ""]
        return "\n".join(out)
