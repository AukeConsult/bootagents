---
name: api_reader
group: data
runnable: bootagents.worker:Worker
input: one call as JSON, {"operation": "<name>", "params": {...}}.
output: a JSON object with the operation, the HTTP status and what the API answered (data or text), marked as data from outside. An answer that is not text (a PDF, an image, a zip) is attached to the result as a file, and the object says its name, type and size.
kind: api
endpoint: @api_url
operation.get: GET /{path+}?*; any address under the API's address; other parameters go into the query
description: Calls the one HTTP API it is configured for and returns its answer. Read only (GET), no model. A skillset's own role based on it names the address, the key and the operations of one API.
use_when: the task needs data from the API this role is configured for and the call is known.
avoid_when: the address is another one (use web_reader for web pages), something must be changed, or it is not yet clear which operation to call.
asks_user: never
---
A connector, no model. It checks the call against the role's operations, fills in the address, adds the key when the role
authenticates, makes one GET request to the configured host and returns the answer. The address and the key are configuration
(`endpoint`, `auth`, `auth_token` in .env), never part of a task.
