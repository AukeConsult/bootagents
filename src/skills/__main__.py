"""python -m skills              print the skills planning document
python -m skills --write PATH  write it to a file (the checked-in copy is SKILLS.md at the project root)
python -m skills --properties PATH
                              write the properties and credentials of the agent classes (checked in as PROPERTIES.md)
python -m skills --tools PATH  write the index of every tool and where its code is (checked in as TOOLS.md)"""
import sys
from functions import properties
from skills import catalog_markdown

if len(sys.argv) == 3 and sys.argv[1] == "--tools":
    from functions import tool_index
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        f.write(tool_index.markdown())
    print(f"wrote {sys.argv[2]}")
elif len(sys.argv) == 3 and sys.argv[1] == "--properties":
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        f.write(properties.markdown())
    print(f"wrote {sys.argv[2]}")
elif len(sys.argv) == 3 and sys.argv[1] == "--write":
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        f.write(catalog_markdown())
    print(f"wrote {sys.argv[2]}")
elif len(sys.argv) == 1:
    sys.stdout.reconfigure(encoding="utf-8")
    print(catalog_markdown(), end="")
else:
    sys.exit(__doc__)
