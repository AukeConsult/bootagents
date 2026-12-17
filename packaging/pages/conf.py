# Sphinx settings of the documentation website; build.py copies this file next to the pages it writes.
project = "bootagents"
author = "AukeConsult"

extensions = ["myst_parser", "sphinxcontrib.mermaid"]
myst_heading_anchors = 6                        # the anchors GitHub makes, so links between the documents keep working
myst_fence_as_directive = ["mermaid"]           # ```mermaid blocks are drawn, as GitHub draws them
suppress_warnings = ["myst.header"]             # a document may skip a heading level; GitHub does not mind either

html_theme = "furo"
html_title = "bootagents"
html_static_path = ["_static"]
html_css_files = ["wrap.css"]        # the role instructions wrap instead of scrolling sideways
html_show_sourcelink = False
html_copy_source = False
html_theme_options = {
    "source_repository": "https://github.com/AukeConsult/bootagents/",
}
