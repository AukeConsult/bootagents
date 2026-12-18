---
name: note_keeper
group: data
runnable: bootagents.worker:Worker
input: the text of the note to store.
output: a JSON object with the stored note {"id", "text", "created"}.
kind: plain
handler: handlers.notes:note_add
description: Stores a new note in the notes database and returns the stored row. A plain Python function, no LLM.
use_when: something must be recorded.
avoid_when: nothing needs to be written, or the text of the note still has to be worked out.
asks_user: never
---
Runs handlers.notes:note_add on the task text. This is the example of an agent that writes data to a database and
returns the result.
