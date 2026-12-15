---
name: note_finder
runnable: bootagents.worker:Worker
kind: plain
handler: handlers.notes:note_search
description: Reads the notes database and returns the notes containing a word or phrase. A plain Python function, no LLM.
use_when: stored notes must be looked up. Input: the word or phrase to search for.
avoid_when: the notes need interpreting or summarising rather than retrieving.
asks_user: never.
---
Runs handlers.notes:note_search on the task text. This is the example of an agent that reads data from a database.
