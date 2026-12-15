"""Your Python functions, exposed to agents. Every module in this package is imported the first time a tool is
needed, so adding a file here is enough; decorate its functions with functions.tools.tool.

The examples are placeholders: replace them with functions that read or update your own data, call your own
services, or process input in any way you like."""
import importlib, pkgutil

for _m in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_m.name}")
