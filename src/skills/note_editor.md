---
name: note_editor
group: data
runnable: bootagents.worker:Worker
input: the id of the note to change and its new text.
output: a JSON object with the updated note {"id", "text", "created"}; an error if the id does not exist.
kind: plain
handler: handlers.notes:note_update
description: Changes the text of an existing note in the notes database and returns the updated row. A plain Python function, no LLM.
use_when: a stored note must be corrected.
avoid_when: the note id is not known yet; look it up with note_finder first.
asks_user: never
---
Runs handlers.notes:note_update. Its input is a JSON object because the function takes two fields, and it fails if the
note does not exist.
