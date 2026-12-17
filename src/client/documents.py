"""The documentation the monitor's page shows: the project's own Markdown files, asked for by name. Only the files named here
are ever read, never a path from a request, and one that is not on this installation is left out of the list."""
import sys
from pathlib import Path

from functions import env

# (name, title, group, file from the project root). The exe and the Linux package carry the ones bootagents.spec lists.
DOCUMENTS = (
    ("readme", "Overview", "Guides", "README.md"),
    ("agent-interfaces", "Agent interfaces", "Guides", "AGENT_INTERFACES.md"),
    ("frontend-api", "Frontend API", "Guides", "src/client/API.md"),
    ("properties", "Properties and credentials", "Reference", "PROPERTIES.md"),
    ("skills", "Agent skills", "Reference", "SKILLS.md"),
    ("tools", "Tools", "Reference", "TOOLS.md"),
    ("evaluation", "Evaluating the agents", "Evaluation", "EVALUATION.md"),
    ("eval-rig", "Running the evals", "Evaluation", "evals/README.md"),
    ("mcp-plan", "MCP servers", "Plans", "MCP_PLAN.md"),
    ("organizer-plan", "Organizer", "Plans", "ORGANIZER_PLAN.md"),
    ("subagent-pool-plan", "Reused sub-agents", "Plans", "SUBAGENT_POOL_PLAN.md"),
    ("task-request-plan", "Task request and guardrails", "Plans", "TASK_REQUEST_PLAN.md"),
    ("todo", "To do", "Plans", "TODO.md"),
)
REVIEWS = "docs/review"                    # every Markdown file in this folder is a document of the group "Reviews"


def root() -> Path:
    """Where the files are: the project root, or in the exe the folder its data was unpacked to."""
    return Path(sys._MEIPASS) / "documentation" if getattr(sys, "frozen", False) else env.ROOT


def available() -> list:
    """The documents that are there, as {name, title, group, path}."""
    base = root()
    reviews = [(f"review-{f.stem}", f.stem, "Reviews", f"{REVIEWS}/{f.name}")
               for f in sorted((base / REVIEWS).glob("*.md"), reverse=True)]                # the newest first
    return [{"name": name, "title": title, "group": group, "path": path}
            for name, title, group, path in (*DOCUMENTS, *reviews) if (base / path).is_file()]


def read(name: str):
    """The document of that name with its Markdown as `text`, or None."""
    for doc in available():
        if doc["name"] == name:
            return {**doc, "text": (root() / doc["path"]).read_text(encoding="utf-8", errors="replace")}
    return None
