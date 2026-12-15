---
name: note_editor
runnable: bootagents.worker:Worker
kind: plain
handler: handlers.notes:note_update
description: Changes the text of an existing note in the notes database and returns the updated row. A plain Python function, no LLM.
use_when: a stored note must be corrected. Input: a JSON object such as {"id": 3, "text": "new text"}.
avoid_when: the note id is not known yet; look it up with note_finder first.
asks_user: never.
---
Runs handlers.notes:note_update. Its input is a JSON object because the function takes two fields, and it fails if the
note does not exist.
