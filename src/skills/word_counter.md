---
name: word_counter
group: write
runnable: bootagents.worker:Worker
input: the text to analyse.
output: a JSON object {"words", "sentences", "longest_word"}.
kind: plain
handler: handlers.text:word_stats
description: Counts the words and sentences in a text and finds its longest word. A plain Python function, no LLM.
use_when: exact counts for a given text are needed.
avoid_when: the task needs judgement about the text rather than counts.
asks_user: never
---
Runs handlers.text:word_stats on the task text. This is the example of arbitrary Python that processes its input and
returns output; replace the handler with your own function.
