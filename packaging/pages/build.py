"""Builds the documentation website (GitHub Pages) from the project's Markdown files, which stay the only copy of the text.

    pip install -e ".[pages]"
    python packaging/pages/build.py          # the site: build/pages/site/index.html

It writes a Sphinx source folder to build/pages/source: README.md split at its "##" headings, every other document as it is, and
the pages of catalog.py (one for each agent type and role),
with the links rewritten to where their target is on the site (or on GitHub when it is not part of the site). A link to a
heading or a file that does not exist stops the build. A new document is listed in DOCUMENTS; plans and reviews are found.
"""
import posixpath
import re
import shutil
import sys
from pathlib import Path

import catalog

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "pages"
REPOSITORY = "https://github.com/AukeConsult/bootagents"

START, MANUAL = "Getting started", "Manual"           # the two parts of README.md, divided at its "## Reference"
MANUAL_STARTS_AT = "Reference"

# (group in the sidebar, pattern from the project root). A pattern may match several files; README.md is handled apart.
DOCUMENTS = (
    (MANUAL, "AGENT_INTERFACES.md"),
    (MANUAL, "src/client/API.md"),
    ("Reference", "PROPERTIES.md"),
    ("Reference", "SKILLS.md"),
    ("Reference", "TOOLS.md"),
    ("Evaluation", "EVALUATION.md"),
    ("Evaluation", "evals/README.md"),
    ("Plans", "*_PLAN.md"),
    ("Plans", "TODO.md"),
    ("Reviews", "docs/review/*.md"),
)
NEWEST_FIRST = {"Reviews"}                            # the file names start with the date
GROUPS = (START, MANUAL, catalog.TYPES, catalog.ROLES, "Reference", "Evaluation", "Plans", "Reviews")

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
LINK = re.compile(r"\]\(([^()\s]+)\)")
CODE_SPAN = re.compile(r"(`+[^`]*`+)")


def lines_of(text):
    """Every line with whether it is inside (or opens or closes) a fenced code block, where nothing is changed."""
    fence = None
    for line in text.split("\n"):
        mark = FENCE.match(line)
        if fence is None:
            fence = mark.group(1) if mark else None
            yield line, mark is not None
        else:
            if mark and mark.group(1).startswith(fence) and not line.strip()[len(mark.group(1)):]:
                fence = None
            yield line, True


def slugger():
    """GitHub's anchor of a heading, numbered when the same heading comes again in one file."""
    seen = {}

    def slug(heading):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        base = re.sub(r"[^\w\- ]", "", plain.strip().lower()).replace(" ", "-")
        number = seen.get(base, 0)
        seen[base] = number + 1
        return f"{base}-{number}" if number else base

    return slug


class Page:
    def __init__(self, name, group, source, lines):
        self.name, self.group, self.source, self.lines = name, group, source, lines


def split_readme(text):
    """README.md as pages: what comes before the first "##" is the front page, then one page for each "##" section."""
    sections = [(None, [])]
    for line, code in lines_of(text):
        heading = None if code else HEADING.match(line)
        if heading and len(heading.group(1)) == 2:
            sections.append((heading.group(2), []))
        sections[-1][1].append((line, code))

    slug, group, pages, anchors = slugger(), START, [], {}
    for title, lines in sections:
        if title == MANUAL_STARTS_AT:
            group = MANUAL
        local, name = slugger(), "index"
        out = []
        for line, code in lines:
            heading = None if code else HEADING.match(line)
            if heading:
                whole, part = slug(heading.group(2)), local(heading.group(2))
                if len(heading.group(1)) == 2:
                    name = whole
                anchors[whole] = (name, part)
                if title is not None:                  # the section's "##" becomes the page's "#"
                    line = line[1:]
            out.append((line, code))
        if title is None:                              # the front page has the sidebar, not the list of contents
            out = without_contents(out)
        pages.append(Page(name, group, "README.md", out))
    return pages, anchors


def without_contents(lines):
    kept, skipping = [], False
    for line, code in lines:
        skipping = (skipping or line.startswith("**Contents:**")) and bool(line.strip())
        if not skipping:
            kept.append((line, code))
    return kept


def collect():
    """Every page, and for every source file where each of its anchors went ("" is the file itself)."""
    readme, anchors = split_readme((ROOT / "README.md").read_text(encoding="utf-8"))
    pages, targets = list(readme), {"README.md": {"": ("index", ""), **anchors}}
    for group, pattern in DOCUMENTS:
        for path in sorted(ROOT.glob(pattern), reverse=group in NEWEST_FIRST):
            source = path.relative_to(ROOT).as_posix()
            name = re.sub(r"[^a-z0-9]+", "-", source[:-3].lower()).strip("-")
            lines = list(lines_of(path.read_text(encoding="utf-8")))
            slug = slugger()
            found = {"": (name, "")}
            for line, code in lines:
                heading = None if code else HEADING.match(line)
                if heading:
                    anchor = slug(heading.group(2))
                    found[anchor] = (name, anchor)
            pages.append(Page(name, group, source, lines))
            targets[source] = found
    for name, group, text in catalog.pages():
        pages.append(Page(name, group, f"{name}.md", list(lines_of(text))))
        targets[f"{name}.md"] = {"": (name, "")}
    names = [p.name for p in pages]
    if repeated := sorted({n for n in names if names.count(n) > 1}):
        sys.exit(f"two pages with the same name: {', '.join(repeated)}")
    return pages, targets


def rewrite(page, targets, problems):
    """The page's Markdown with each link pointing at where its target is now."""
    def target(link):
        if re.match(r"[a-z][a-z0-9+.-]*:", link):
            return link
        path, _, anchor = link.partition("#")
        path = posixpath.normpath(posixpath.join(posixpath.dirname(page.source), path)) if path else page.source
        if path in targets:
            if anchor not in targets[path]:
                problems.append(f"{page.source}: no heading for the link '{link}'")
                return link
            name, local = targets[path][anchor]
            if name == page.name and local:
                return f"#{local}"
            return f"{name}.md" + (f"#{local}" if local else "")
        file = ROOT / path
        if path.startswith("..") or not file.exists():
            problems.append(f"{page.source}: no file for the link '{link}'")
            return link
        kind = "tree" if file.is_dir() else "blob"
        return f"{REPOSITORY}/{kind}/main/{path}" + (f"#{anchor}" if anchor else "")

    out = []
    for line, code in page.lines:
        if not code:
            parts = CODE_SPAN.split(line)
            parts[::2] = [LINK.sub(lambda m: f"]({target(m.group(1))})", part) for part in parts[::2]]
            line = "".join(parts)
        out.append(line)
    return "\n".join(out).rstrip() + "\n"


def contents(pages):
    """The sidebar: one hidden table of contents for each group, on the front page."""
    blocks = []
    for group in GROUPS:
        names = [p.name for p in pages if p.group == group and p.name != "index"]
        if names:
            blocks.append("\n".join(["```{toctree}", f":caption: {group}", ":hidden:", "", *names, "```"]))
    return "\n\n".join(blocks) + "\n"


def write_source(folder):
    pages, targets = collect()
    problems = []
    texts = {p.name: rewrite(p, targets, problems) for p in pages}
    if problems:
        sys.exit("\n".join(problems))
    texts["index"] += "\n" + contents(pages)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for name, text in texts.items():
        (folder / f"{name}.md").write_text(text, encoding="utf-8")
    shutil.copy(Path(__file__).with_name("conf.py"), folder / "conf.py")
    (folder / "_static").mkdir()
    (folder / "_static" / "wrap.css").write_text(".wrap pre { white-space: pre-wrap; }\n", encoding="utf-8")
    return len(texts)


def main():
    from sphinx.cmd.build import main as sphinx

    source, site = OUT / "source", OUT / "site"
    count = write_source(source)
    shutil.rmtree(site, ignore_errors=True)
    print(f"{count} pages")
    sys.exit(sphinx(["-W", "--keep-going", "-q", "-b", "html", "-d", str(OUT / "doctrees"), str(source), str(site)]))


if __name__ == "__main__":
    main()
