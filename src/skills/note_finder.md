---
name: note_finder
group: data
runnable: bootagents.worker:Worker
input: the word or phrase to search for.
output: a JSON list of the notes whose text contains it, oldest first, each {"id", "text", "created"}; [] if none match.
kind: plain
handler: handlers.notes:note_search
description: Reads the notes database and returns the notes containing a word or phrase. A plain Python function, no LLM.
use_when: stored notes must be looked up.
avoid_when: the notes need interpreting or summarising rather than retrieving.
asks_user: never
---
Runs handlers.notes:note_search on the task text. This is the example of an agent that reads data from a database.
