"""A diagnostic for the credential plumbing (functions.vault), and the template for a tool that uses a credential.

`credential_check` declares the credential `demo_token`, so only code running inside this tool can read it. It reports
whether the value reached this agent from .env or down the agent tree, with a short fingerprint (the start of
its SHA-256) so you can tell the right value arrived. It never returns the value."""
import hashlib

from functions import vault
from functions.tools import tool

DEMO = "demo_token"


@tool("credential_check", "Report whether the demo_token credential reached this agent, with a short fingerprint of it. "
      "Never returns the credential itself.", credentials=[DEMO], group="example")
def credential_check():
    if not vault.available(DEMO):
        return {"credential": DEMO, "available": False, "fingerprint": None}
    value = vault.get(DEMO)                          # allowed here only because the tool declared it
    return {"credential": DEMO, "available": True, "fingerprint": hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]}
