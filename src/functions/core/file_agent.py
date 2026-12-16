"""Type 9, FileStoreAgent: reads one configured file store (kind `files`).

The role names the folder (`endpoint: @name`, from .env), the files (`files`) and which of list, find and read it offers;
a task picks one and gives its parameters. See functions.stores. It only reads."""
from functions import agents, connectors, properties, stores
from functions.connectors import ConnectorError
from functions.core.connector_agent import ConnectorAgent


class FileStoreAgent(ConnectorAgent):
    about = agents.about("files")
    declares = properties.FileStore           # what it needs and accepts, with the defaults

    def offered(self, s) -> list[str]:
        return [name for name, _ in s.operations]

    def uses_token(self, s) -> bool:
        return False                          # a folder is opened by the machine's own rights

    def handle(self, s, operation: str, params: dict) -> dict:
        takes = dict(stores.PARAMS[operation])
        if unknown := sorted(set(params) - set(takes)):
            raise ConnectorError(f"{operation} has no parameter {unknown[0][:40]!r}; it is {stores.hint(operation)}")
        if missing := [n for n, required in takes.items() if required and params.get(n) in (None, "")]:
            raise ConnectorError(f"{operation} needs the parameter {missing[0]}; it is {stores.hint(operation)}")
        store = stores.open_store(s.store, s.endpoint, s.files, s.max_bytes, s.within)
        out = getattr(store, operation)(**{k: v for k, v in params.items() if v is not None})
        return {"operation": operation, **out, "warning": connectors.UNTRUSTED}
