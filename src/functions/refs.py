"""`@name`: a property whose value is in `.env` (functions.env), and the rules that keep a secret where it belongs.

Every property takes either a literal or `@name`; a secret one (a credential in functions.properties: a connection, a token, the
model key, a parameter of type `secret`) takes only `@name`. The guards, in code:

  - a setting of the program itself (env.RESERVED) can never be referenced;
  - the key of a model is named `llm_key...`, and only `llm_key` may refer to such a name;
  - a property that is not secret cannot refer to a name that a secret property uses (`secret_names` of the caller), or to one
    that ends in `_key`, `_token`, `_secret` or `_password`, so a key never ends up in a prompt or an address.

A value never comes from a task, a message or a model: only from a skill file or a skillset, which name it."""
import re

from functions import env

REF = re.compile(r"^@[a-z][a-z0-9_]{0,63}$")
SECRET_ENDINGS = ("_key", "_token", "_secret", "_password")
MCP_KEY_ENDING = "_mcp_key"             # the key of an MCP server: it means the value of that name and no other
MODEL_KEY = "llm_key"


def is_ref(value) -> bool:
    return isinstance(value, str) and bool(REF.match(value.strip()))


def is_model_key(name: str) -> bool:
    return name == MODEL_KEY or name.startswith(MODEL_KEY + "_")


def secret_ref(prop: str, value) -> str:
    """The name a secret property `prop` refers to. ValueError if the value is not `@name` or names what it may not; what was typed
    is never quoted (it may be a real key)."""
    if not is_ref(value):
        raise ValueError(f"{prop} is secret: write @name, the name of a value in .env, never the value itself")
    name = value.strip()[1:]
    if env.reserved(name):
        raise ValueError(f"{prop}: @{name} is a setting of the program and cannot be referenced")
    if prop == MODEL_KEY and not is_model_key(name):
        raise ValueError(f"llm_key: the name of a model key starts with llm_key (such as @llm_key_{name}), so no other property can read it")
    if prop != MODEL_KEY and is_model_key(name):
        raise ValueError(f"{prop}: @{name} is a model key, which only llm_key may refer to")
    return name


def plain_ref(prop: str, value: str, secret_names=()) -> str:
    """The name a property that is not secret refers to. ValueError if that name is, or looks like, a secret."""
    name = value.strip()[1:]
    if env.reserved(name):
        raise ValueError(f"{prop}: @{name} is a setting of the program and cannot be referenced")
    if is_model_key(name) or name.endswith(SECRET_ENDINGS) or name in secret_names:
        raise ValueError(f"{prop} is not secret, so it cannot refer to @{name}, which names a secret")
    return name
