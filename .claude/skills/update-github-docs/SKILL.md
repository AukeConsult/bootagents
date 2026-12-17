---
name: update-github-docs
description: Update the documentation website on GitHub Pages (built from the project's Markdown files by packaging/pages/build.py). Use when the user asks to update, refresh or publish the documentation or the GitHub pages, to add a document to the site, to bring the docs in step with the code, or when the documentation build fails.
---

# Update the GitHub documentation

The site (https://aukeconsult.github.io/bootagents/) is **built from the Markdown files in the repository**. There is no
second copy: to change a page, change its source file. Never edit anything under `build/pages/`.

The pages under *Agent types* and *Agent roles* have no Markdown file: `packaging/pages/catalog.py` writes them at build
time. To change what they say, change the source: a role's page from `src/skills/<role>.md`, a type's page from its entry in
`functions/agents.py` (`IMPLEMENTATIONS`) and `functions/properties.py`. A new role or type gets its page by itself; a new
type also needs a line in `MANUAL` in `catalog.py`. Keep it to `skills.builtin()`: a user's own roles must not be published.

## 1. Find what is out of date

If the user named the topic or the document, go there. Otherwise see what changed in the code since the documents did:

```powershell
git log -1 --format=%h -- "*.md"
git diff <that commit> --stat -- src packaging pyproject.toml bootagents.spec
git status --short
```

| What changed | Where it is documented |
|---|---|
| A role, a handler's schema, the limits in `functions.task` | `SKILLS.md`, generated: `python -m skills --write SKILLS.md` |
| A tool: added, removed, renamed, its description or who uses it | `TOOLS.md`, generated: `python -m skills --tools TOOLS.md` |
| A property or a kind in `functions.properties` | `PROPERTIES.md`, generated: `python -m skills --properties PROPERTIES.md` |
| `functions.core`, `serve`, the skill fields, the task contract | `AGENT_INTERFACES.md` |
| A request or an answer of the page's API | `src/client/API.md` |
| Something the user sees or runs | `README.md` |
| The eval rig or its coverage | `evals/README.md`, `EVALUATION.md` |

Check each statement you touch against the code. Do not document what is planned as if it exists; plans stay in the plan
files. Never edit a generated file by hand.

## 2. Write so that both GitHub and the site show it

- Each `##` heading of `README.md` is one page of the site; what comes before `## Reference` is under *Getting started*,
  the rest under *Manual*. A renamed heading changes the page's address.
- Link with relative paths and GitHub's heading anchors (`[tokens](README.md#tokens)`). The build moves them to the right
  page, sends links to code to GitHub, and stops on a link to a heading or a file that does not exist.
- Diagrams are ```` ```mermaid ```` blocks. One `#` title for each file.
- The site is public, like the repository. No keys, tokens, values from `.env`, personal data or local paths.

## 3. A new document

Plan files (`*_PLAN.md`) and `docs/review/*.md` are found by themselves. Anything else gets a line in `DOCUMENTS` in
`packaging/pages/build.py`. The monitor's Documentation page has its own list, `src/client/documents.py` (and
`bootagents.spec` for what the exe carries): say if the two should both have it.

## 4. Build and check

```powershell
pip install -e ".[pages]"
python packaging/pages/build.py
```

Warnings are errors, so a clean run is what the workflow needs. Look at the changed pages in `build/pages/site/`, not only
at the exit code: a list or a table that GitHub draws can still look wrong.

## 5. Publish

`.github/workflows/pages.yml` publishes on every push to `main` that touches a Markdown file, the builder, `src/skills`,
`src/functions` or `src/handlers`; a pull request only builds. **Commit and push only when the user asks.** After a push, see that the run passed:

```powershell
curl.exe -s "https://api.github.com/repos/AukeConsult/bootagents/actions/workflows/pages.yml/runs?per_page=1"
```

A failed `deploy` job with "Not Found" means Pages is not switched on: the user sets **Settings > Pages > Source: GitHub
Actions** once. Do not change repository settings for them.

## Report

Which documents changed and why, whether the build was clean, and whether it is published or only in the working folder.
