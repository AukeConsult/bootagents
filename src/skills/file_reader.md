---
name: file_reader
group: data
runnable: bootagents.worker:Worker
input: one call as JSON, {"operation": "list" | "find" | "read", "params": {...}}.
output: a JSON object with the operation and its result (entries, files, or the text of a file in pieces), marked as data from outside. A file that is not text is attached to the result, and the object says its name, type and size.
kind: files
endpoint: @files_folder
description: Lists, finds and reads files in the one folder or share it is configured for. Read only, no model. A skillset's own role based on it names the folder and the file types.
use_when: the task needs what is in the files of the configured folder and the call is known.
avoid_when: the data is in a database or an API, something must be changed, or what is in a PDF or office document must be read (it can only be handed over as a file).
asks_user: never
---
A connector, no model. It lists, searches by name or reads inside the role's folder, only the files the role names (`files`:
names or paths with wildcards); `read` without a path gives the text of those files, and a file that is not text is attached to the result. The folder is configuration (`endpoint`
as `@name` in .env), never part of a task; a path that leads outside it is refused, and files that look like keys are never given.
