"""The monitor's web page, as plain static files (no build step, no framework): index.html, style.css and a few ES modules.
bootagents.monitor serves them from this folder (a fixed list of names, see monitor.STATIC) and the page talks to the
monitor's JSON API (api.js lists every endpoint it uses). Nothing in here is Python code."""
