"""Type 8, APIAgent: calls one configured HTTP API (kind `api`).

The role names the address (`endpoint`), how it authenticates (`auth`, with the key in .env) and its operations
(`operation.<name>: GET /path/{x}`); a task picks one and gives its parameters. See functions.api."""
from functions import agents, api, properties, vault, web
from functions.core.connector_agent import ConnectorAgent


class APIAgent(ConnectorAgent):
    about = agents.about("api")
    declares = properties.API                 # what it needs and accepts, with the defaults

    def offered(self, s) -> list[str]:
        return [name for name, _ in s.operations]

    def handle(self, s, operation: str, params: dict) -> dict:
        op = api.parse_operation(operation, dict(s.operations)[operation])
        token = vault.get(web.AUTH) if self.uses_token(s) and vault.available(web.AUTH) else ""
        return api.call(s.endpoint, op, params, s.auth, s.auth_name, s.auth_user, token, s.max_bytes)
