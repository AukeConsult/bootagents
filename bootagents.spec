# PyInstaller spec: standalone, no-Python-needed builds of bootagents. Three of them, side by side in dist\:
#
#     pip install -e ".[build]"
#     pyinstaller bootagents.spec --noconfirm
#         ->  dist\bootagents\bootagents.exe          lead, monitor, server, demo, send and every plain/llm/loop/repeat role
#             dist\bootagents-web\bootagents-web.exe  the web roles (kind: web)       } started by the main exe, which looks for
#             dist\bootagents-sql\bootagents-sql.exe  the sql roles (kind: sql)       } them next to its own folder
#
# Linux: the same spec, run on Linux (PyInstaller builds for the system it runs on; it cannot cross-compile). The folders then hold
# executables without .exe. packaging/linux builds and tests it in Docker from any machine and packs the three folders into
# one tar.gz (README "Standalone exe", "Linux").
#
# Why separate builds: the web agents will carry a browser (Playwright), which is far bigger than everything else together, and
# the sql agents are only needed where there are databases. A role says which build runs it through its skill's `runnable`
# (bootagents.web_worker:WebWorker, bootagents.sql_worker:SQLWorker), and Runnable.popen starts that runnable from the
# build named by its `executable`. Keep the three dist folders side by side; the exes started by the main one read .env,
# and works/ from the main folder (BOOTAGENTS_HOME). A main build without the others still runs everything
# else; starting a web or sql role then fails with a message naming the missing exe.
#
# One-folder builds on purpose. A one-file exe unpacks itself into a temp folder on every start, and each agent is its own
# process (an exe starting itself with -m), so that would unpack once per agent; and on Windows terminate() would end only the
# unpacking stub and leave the real process running.
#
# Modules named only by a string (skill `runnable:` paths, `-m <module>`, the handlers/ auto-import, uvicorn's loop and
# protocol choices) are invisible to PyInstaller's import scan, so the packages are collected whole, minus what a build must
# not contain.
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SRC = os.path.join(SPECPATH, "src")
BASE = ("functions", "handlers", "skills", "a2a", "uvicorn", "anthropic")      # every build needs these
ENTRY = [os.path.join(SRC, "bootagents", "__main__.py")]
SKILLS = collect_data_files("skills", includes=["*.md"])                         # the skill catalog is read from these files
WEBUI = collect_data_files("client.webui", includes=["*.html", "*.css", "*.js"])  # the monitor page, served from these files
# The documentation the monitor's Documentation page shows (client.documents). The plans and review notes are not shipped.
DOCS = [(os.path.join(SPECPATH, p), os.path.normpath(os.path.join("documentation", os.path.dirname(p))))
        for p in ("README.md", "AGENT_INTERFACES.md", "src/client/API.md", "PROPERTIES.md", "SKILLS.md", "TOOLS.md", "EVALUATION.md",
                  "evals/README.md")]

# The code that exists only in its own build (the main build's skill parser needs functions.web and functions.sql, which are
# small: the heavy part, the browser, will be imported only by functions.core.web_agent's side).
ONLY_WEB, ONLY_SQL = ["functions.core.web_agent"], ["functions.core.sql_agent"]
LEAF = ["bootagents", "bootagents.__main__", "bootagents.worker"]                # what a leaf build has of the bootagents package


def build(name, hidden, excludes, docs=()):
    a = Analysis(ENTRY, pathex=[SRC], datas=SKILLS + WEBUI + list(docs), hiddenimports=[m for m in hidden if m not in excludes],
                 excludes=["pytest", "tkinter", *excludes])
    exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=name, console=True)
    COLLECT(exe, a.binaries, a.datas, name=name)


def modules(*packages):
    return [m for p in packages for m in collect_submodules(p)]


# the main build: everything except the web and sql agent classes (it keeps the small bootagents.web_worker and
# bootagents.sql_worker stubs, which is how a lead resolves the runnable of a web or sql role)
build("bootagents", modules("bootagents", "client", *BASE), ONLY_WEB + ONLY_SQL + ["playwright"], docs=DOCS)
# the web build: the worker plus the web agent class. Add the browser here when it exists, e.g.
#     modules("playwright") + collect_data_files("playwright") in hidden, and its driver in binaries.
build("bootagents-web", LEAF + ["bootagents.web_worker"] + modules(*BASE), ONLY_SQL)
build("bootagents-sql", LEAF + ["bootagents.sql_worker"] + modules(*BASE), ONLY_WEB + ["playwright"])
