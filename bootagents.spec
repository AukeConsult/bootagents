# PyInstaller spec: a standalone, no-Python-needed build of bootagents.
#
#     pip install -e ".[build]"
#     pyinstaller bootagents.spec --noconfirm          ->  dist\bootagents\bootagents.exe
#
# It is a one-folder build on purpose. A one-file exe unpacks itself into a temp folder on every start, and each agent
# is its own process (the exe starting itself with -m), so that would unpack once per agent; and on Windows
# terminate() would end only the unpacking stub and leave the real process running.
#
# Modules named only by a string (skill `runnable:` paths, `-m <module>`, the handlers/ auto-import, uvicorn's loop and
# protocol choices) are invisible to PyInstaller's import scan, so the packages are collected whole.
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SRC = os.path.join(SPECPATH, "src")

hidden = []
for package in ("bootagents", "functions", "handlers", "skills", "a2a", "uvicorn", "anthropic"):
    hidden += collect_submodules(package)

a = Analysis(
    [os.path.join(SRC, "bootagents", "__main__.py")],
    pathex=[SRC],
    datas=collect_data_files("skills", includes=["*.md"]),      # the skill catalog is read from these files
    hiddenimports=hidden,
    excludes=["pytest", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="bootagents", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="bootagents")
