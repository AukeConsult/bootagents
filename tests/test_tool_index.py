"""TOOLS.md, the index of every tool, is generated from the code and checked in."""
from pathlib import Path

from functions import sql, tool_index, web

ROOT = Path(__file__).parents[1]


def test_the_checked_in_index_is_up_to_date():
    stored = (ROOT / "TOOLS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert stored == tool_index.markdown(), "TOOLS.md is stale: run  python -m skills --tools TOOLS.md"


def test_every_database_and_site_tool_is_in_the_index():
    text = tool_index.markdown()
    missing = [n for n in (*sql.TOOL_NAMES, *web.SITE_TOOLS, "web_fetch", "web_tables", "web_search") if f"| `{n}` |" not in text]
    assert not missing
