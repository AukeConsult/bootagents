"""python -m skills              print the skills planning document
python -m skills --write PATH  write it to a file (the checked-in copy is SKILLS.md at the project root)"""
import sys
from skills import catalog_markdown

if len(sys.argv) == 3 and sys.argv[1] == "--write":
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        f.write(catalog_markdown())
    print(f"wrote {sys.argv[2]}")
elif len(sys.argv) == 1:
    sys.stdout.reconfigure(encoding="utf-8")
    print(catalog_markdown(), end="")
else:
    sys.exit(__doc__)
