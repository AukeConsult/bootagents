"""The Setup page: the names of `.env` that properties refer to, and setting their values.

Every name comes from the catalog and the saved skillsets (a skill file's `@name`, a skillset's `values` and roles, the names the
credential slots mean). A secret's value goes in only: nothing here returns one. The program's own settings (env.RESERVED) are
never listed or written."""
import skills
from functions import env, mcp_definitions, params, refs, skillset

DEFAULT_LABEL = "default"


def _is_secret(name: str, secrets) -> bool:
    return name in secrets or refs.is_model_key(name) or name.endswith(refs.SECRET_ENDINGS)


def _contexts():
    """(label, values, role definitions): no skillset, then each saved one."""
    yield DEFAULT_LABEL, {}, ()
    for item in skillset.listing():
        if item["builtin"] or item["error"]:
            continue
        try: sk = skillset.get(item["name"])
        except (LookupError, ValueError, OSError): continue
        yield sk.name, sk.values, sk.embedded


def references() -> dict[str, dict]:
    """{name: {"secret": bool, "used_by": [role.property, ...], "required": bool}} for every name of .env something refers to."""
    from functions import requirements
    out, secrets = {}, params.secret_names()

    def add(name, user, secret, required=False):
        row = out.setdefault(name, {"secret": False, "used_by": [], "required": False})
        row["secret"] = row["secret"] or secret or _is_secret(name, secrets)
        row["required"] = row["required"] or required
        if user not in row["used_by"]: row["used_by"].append(user)

    for label, values, defs in _contexts():
        own = label != DEFAULT_LABEL
        mine = {d["name"] for d in defs}
        try:
            with skills.view(defs):
                token = params.use_layer(values)
                try:
                    for s in skills.load().values():
                        if own and s.name not in mine and not values:
                            continue                                     # nothing of this skillset in it
                        user = f"{s.name} ({label})" if own else s.name
                        needed = {params.target(s, slot) for slot in requirements.required_credentials(s)}
                        for row in skills.explain(s):
                            if row["secret"]:
                                add(row["value"][1:], f"{user}.{row['name']}", True, row["value"][1:] in needed)
                            elif row["ref"]:
                                add(row["ref"][1:], f"{user}.{row['name']}", False)
                        for prop, name in s.absent:
                            add(name, f"{user}.{prop}", False, True)
                finally:
                    params.reset_layer(token)
        except ValueError:                                              # its roles are not valid: the skillset page says so
            continue
    return out


def referenced() -> set[str]:
    """The names secret slots mean somewhere, without model keys: what a skillset's "credentials handed down" can list."""
    return {name for name, row in references().items() if row["secret"] and not refs.is_model_key(name)}


def listing() -> dict:
    """What the page shows: every referenced name, whether .env has it, its value when it is not secret, and who uses it."""
    have = env.values()
    rows = []
    found = references()
    for server in mcp_definitions.listing():                       # the key (and address) of a saved MCP server can be set here too
        for prop, value in (("auth_key", server["auth_key"]), ("url", server["url"])):
            if refs.is_ref(value):
                row = found.setdefault(value.strip()[1:], {"secret": False, "used_by": [], "required": False})
                row["secret"] = row["secret"] or prop == "auth_key"
                row["used_by"].append(f"MCP server {server['name']}.{prop}")
    for name, row in sorted(found.items()):
        entry = {"name": name, "secret": row["secret"], "set": name in have, "required": row["required"],
                 "used_by": sorted(row["used_by"])}
        if not row["secret"]:
            entry["value"] = have.get(name, "")
        rows.append(entry)
    path = env.find()
    return {"names": rows, "file": str(path) if path else ""}


def save(values: dict) -> None:
    """Set (a text) or remove (null or "") values in .env. All are checked before anything is written; an error never quotes one."""
    if not isinstance(values, dict) or not all(v is None or isinstance(v, str) for v in values.values()):
        raise ValueError("values is {name: value, or null to remove it}")
    env.set_values({name: (value or None) for name, value in values.items()})
