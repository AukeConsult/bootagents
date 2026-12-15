"""Where running agents advertise themselves so the monitor can find them.
Override with the A2A_REGISTRY environment variable."""
import os, pathlib, tempfile

REG = pathlib.Path(os.environ.get("A2A_REGISTRY", pathlib.Path(tempfile.gettempdir()) / "bootagents-registry"))
