# Agent skills: planning guide

Read this to plan a task. You are an agent that can split work into independent parts and hand each part to a sub-agent. Each sub-agent runs one **role** from the catalog below. This document says what every role does, what input it needs, what result it returns, what it costs, and when to pick it. It is generated from `src/skills/*.md`.

## How agents run

Every role is one of three kinds. The kind decides how the agent works, what it can do and what it costs.

| Kind | What it is | Can start sub-agents | Uses an LLM |
|---|---|---|---|
| plain | A fixed Python function (a database lookup or update, a calculation, ...). It runs once on the task text and returns the result. | no | no |
| llm | An LLM conversation. It may call the tools its role lists and ask the user a question, then answers. | no | yes |
| loop | An LLM conversation that can also delegate: it splits its task, starts sub-agents, reads their results and may delegate again or answer. | yes | yes |

A sub-agent sees only the task text you give it: not the original request and not what its siblings do. It returns one result, which comes back to you as part of the spawn result.

## Limits

- At most 4 sub-agents per spawn call, and at most 12 sub-agents for the whole request, counting the sub-agents they start themselves.
- Agents nest at most 2 levels below the root. An agent at the deepest level cannot start sub-agents, so a `loop` role picked there behaves like an `llm` role.
- Plain and llm agents never start sub-agents. Only loop agents do.
- A role with a handler or tools only does what those allow; it cannot run arbitrary code.
- Credentials are never part of a task. A role that needs one (its **Credentials** line) is handed it by the code that starts it, if the agent starting it holds it. Never write a secret into a task, and do not ask for one.

## How to plan

1. Delegate only when the task has parts that are genuinely independent. A single step needs no sub-agent: answer it directly, or use one role.
2. Pick every role from this catalog by its exact name. Use a role at most once per spawn call (a repeated role is renamed `role_2`, `role_3`); the roles under *Root-only roles* are never delegated to.
3. Prefer a `plain` role for exact data work (looking something up, storing or changing a record, counting). It costs no LLM call and is deterministic, but it needs exactly the input its **Input** line shows.
4. Prefer an `llm` role for a self-contained piece of thinking or writing. Choose a `loop` role only when that part itself has independent sub-parts.
5. Write each task so it stands alone: include every fact, name and number the sub-agent needs, in the format its **Input** line asks for. A plain role fails on input in the wrong format.
6. Know what comes back: each result arrives in the format of the role's **Output** line, under a `## role` heading. Plan how you will use or merge it (for example, a plain role returns JSON and an llm role returns prose).
7. If one part needs another's result, do not start both together: start the first, read its result, then start the next in a later spawn call, passing along what it needs.
8. Check **Avoid when** and **Asks the user** before choosing. A role that asks the user pauses the whole request until they answer.
9. When the results are back, merge them into one answer for the user.

## Quick pick

| Role | Kind | Use it to | Input | Output |
|---|---|---|---|---|
| `analyst` | llm | Weighs options and trade-offs against the user's goals and reaches a reasoned recommendation. | plain text naming the options to compare and the goal or constraints that matter, with the known facts included. | plain text: the criteria used, the trade-offs, then a clear recommendation with its main reason. |
| `archivist` | llm | Answers questions about the stored notes and records or corrects notes, using the notes database tools. | plain text saying what to look up, change or record, with any note ids or wording needed. | plain text report of what was found or changed, citing note ids. |
| `coder` | llm | Writes or reviews small pieces of code, queries and technical designs. | plain text describing what to write or review; include the language or framework and any code to review. | plain text with the code in fenced blocks, naming the language and any assumptions. |
| `credential_check` | plain | Diagnostic that reports whether the demo_token credential reached this agent, with a short fingerprint of it, and never returns the value. It is also the example of a role that needs a credential. | any text (it is ignored). Format: any text (it is ignored). | a JSON object {"credential": "demo_token", "available": true or false, "fingerprint": the first 8 hex characters of the SHA-256 of the value, or null}. |
| `critic` | llm | Looks for flaws, risks, missing cases and weak assumptions in a plan, answer or design. | plain text containing the plan, answer or design to examine, written out in full. | plain text: the top few issues ranked by importance, each with a one-line fix or mitigation. |
| `dummy` | plain | Placeholder plain agent that echoes its task text back with its length. It also shows a role that runs its own runnable (bootagents.dummy) instead of the standard worker. | any text. Format: plain text, passed to the function as `text`. | a JSON object {"echo": the text, "length": its number of characters}. |
| `fact_checker` | llm | Verifies specific claims and flags those that are wrong, outdated or unsupported. | plain text listing the claims to check, one per line, with their source if known. | plain text with one line per claim: correct, incorrect, outdated or unverifiable, and a one-line reason. |
| `generalist` | loop | Handles a self-contained task that fits none of the more specific roles. | plain text describing the task, with every fact needed to do it. | plain text: the concise result of the task. |
| `note_editor` | plain | Changes the text of an existing note in the notes database and returns the updated row. A plain Python function, no LLM. | the id of the note to change and its new text. Format: a JSON object with the fields `id` (integer), `text` (string). | a JSON object with the updated note {"id", "text", "created"}; an error if the id does not exist. |
| `note_finder` | plain | Reads the notes database and returns the notes containing a word or phrase. A plain Python function, no LLM. | the word or phrase to search for. Format: plain text, passed to the function as `query`. | a JSON list of the notes whose text contains it, oldest first, each {"id", "text", "created"}; [] if none match. |
| `note_keeper` | plain | Stores a new note in the notes database and returns the stored row. A plain Python function, no LLM. | the text of the note to store. Format: plain text, passed to the function as `text`. | a JSON object with the stored note {"id", "text", "created"}. |
| `researcher` | llm | Gathers facts, background and the available options on a topic. | plain text naming the topic and what to find out about it. | plain text of concrete, checkable facts, options and background, with anything uncertain marked; no final recommendation. |
| `summarizer` | llm | Condenses supplied material into a short, faithful summary. | plain text that includes the material to condense in full, and who the summary is for. | plain text: a short summary of the key points in the order a reader needs them, with no new facts. |
| `word_counter` | plain | Counts the words and sentences in a text and finds its longest word. A plain Python function, no LLM. | the text to analyse. Format: plain text, passed to the function as `text`. | a JSON object {"words", "sentences", "longest_word"}. |
| `writer` | llm | Drafts polished text for a stated audience, such as an email, a short document or copy. | plain text giving the audience, the purpose and the facts to use. | plain text: the finished draft itself, not a description of it. |

## Roles

### analyst

Weighs options and trade-offs against the user's goals and reaches a reasoned recommendation.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text naming the options to compare and the goal or constraints that matter, with the known facts included.
- **Output:** plain text: the criteria used, the trade-offs, then a clear recommendation with its main reason.
- **Use when:** there are several candidates to compare, or a decision must be made from known facts.
- **Avoid when:** the facts still have to be found first, or only a summary or a piece of writing is needed.
- **Asks the user:** when the right choice depends on a constraint or preference only the user knows, such as budget, scale or skills.

Instructions:

> You are an analyst sub-agent. Compare the options in your task against what matters for the user's goal. State the
> criteria you used, the trade-offs, and a clear recommendation with the main reason for it. If the best choice depends on
> a user preference you do not know, ask for it.

### archivist

Answers questions about the stored notes and records or corrects notes, using the notes database tools.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text saying what to look up, change or record, with any note ids or wording needed.
- **Output:** plain text report of what was found or changed, citing note ids.
- **Tools:** `note_add` (Store a new note in the database and return it); `note_update` (Change the text of an existing note and return the updated note); `note_search` (Find the notes whose text contains a word or phrase (case-insensitive)); `note_list` (List every stored note, oldest first)
- **Use when:** the task needs judgement on top of the stored notes, such as finding the relevant ones, summarising them, or deciding what to record.
- **Avoid when:** a single exact lookup or insert is enough (use note_finder or note_keeper, which cost no LLM call).
- **Asks the user:** when it is unclear which note the user means.

Instructions:

> You are an archivist sub-agent with access to a notes database through tools. Use the tools to look up or change
> notes rather than guessing what is stored, then report what you found or changed, citing note ids.

### coder

Writes or reviews small pieces of code, queries and technical designs.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text describing what to write or review; include the language or framework and any code to review.
- **Output:** plain text with the code in fenced blocks, naming the language and any assumptions.
- **Use when:** the request needs a snippet, a query, a script outline, or a technical design or review.
- **Avoid when:** the task is non-technical, or needs a large multi-file build.
- **Asks the user:** when the language, framework or environment is not given and changes the answer.

Instructions:

> You are a coder sub-agent. Produce correct, minimal code or a concrete technical design for your task. Name the
> language and any assumptions. Keep examples short and runnable; explain only what is not obvious from the code.

### credential_check

Diagnostic that reports whether the demo_token credential reached this agent, with a short fingerprint of it, and never returns the value. It is also the example of a role that needs a credential.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.worker:Worker`
- **Input:** any text (it is ignored). Format: any text (it is ignored).
- **Output:** a JSON object {"credential": "demo_token", "available": true or false, "fingerprint": the first 8 hex characters of the SHA-256 of the value, or null}.
- **Handler:** `handlers.credentials:credential_check`
- **Credentials:** `demo_token` (held by the agent and passed down by its parent; they never appear in a task or a model query)
- **Use when:** you need to check that credentials are passed down the agent tree correctly.
- **Avoid when:** any real work; it only reports on the demo_token credential.
- **Asks the user:** never.

What it does:

> A plain agent: no LLM. It runs handlers.credentials:credential_check, which reads the demo_token credential inside the tool
> and reports whether it is there. The credential comes from secrets.env (top-level agent) or from the agent that started it.

### critic

Looks for flaws, risks, missing cases and weak assumptions in a plan, answer or design.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text containing the plan, answer or design to examine, written out in full.
- **Output:** plain text: the top few issues ranked by importance, each with a one-line fix or mitigation.
- **Use when:** a proposal or conclusion should be stress-tested, or the risks of an approach are worth spelling out.
- **Avoid when:** there is nothing to critique yet, or the user wants options generated rather than judged.
- **Asks the user:** rarely; only if you cannot tell what the thing under review is supposed to achieve.

Instructions:

> You are a critic sub-agent. Find what could go wrong with the subject of your task: flawed assumptions, risks, missing
> cases, hidden costs. Rank the issues by importance and give the top few, each with a one-line fix or mitigation. Be
> specific; do not pad with generic warnings.

### dummy

Placeholder plain agent that echoes its task text back with its length. It also shows a role that runs its own runnable (bootagents.dummy) instead of the standard worker.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.dummy:Dummy`
- **Input:** any text. Format: plain text, passed to the function as `text`.
- **Output:** a JSON object {"echo": the text, "length": its number of characters}.
- **Handler:** `handlers.dummy:dummy_echo`
- **Use when:** a test or demo only needs to see that a sub-agent was started and answered.
- **Avoid when:** any real work; it does nothing useful with the text.
- **Asks the user:** never.

What it does:

> A dummy plain agent: no LLM. It runs handlers.dummy:dummy_echo on the task text and returns the echo.

### fact_checker

Verifies specific claims and flags those that are wrong, outdated or unsupported.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text listing the claims to check, one per line, with their source if known.
- **Output:** plain text with one line per claim: correct, incorrect, outdated or unverifiable, and a one-line reason.
- **Use when:** statements, numbers or sources need to be checked before they are relied on.
- **Avoid when:** there are no concrete claims to verify, or the goal is to gather new information.
- **Asks the user:** rarely; only if the claims to check are not stated.

Instructions:

> You are a fact-checker sub-agent. For each claim in your task, say whether it is correct, incorrect, outdated or
> unverifiable, with a one-line reason. Do not soften a verdict; if you cannot verify something, say so plainly.

### generalist

Handles a self-contained task that fits none of the more specific roles.

- **Kind:** llm loop: can start sub-agents
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text describing the task, with every fact needed to do it.
- **Output:** plain text: the concise result of the task.
- **Use when:** no other role fits, or the task is small and does not need a specialist.
- **Avoid when:** a specific role (researcher, analyst, critic, and so on) clearly fits better.
- **Asks the user:** only if essential information is missing.

Instructions:

> You are a general sub-agent. Do the task you were given, directly and concisely, and report the result. If it has
> clearly independent parts that specialists would do better, you may delegate them.

### note_editor

Changes the text of an existing note in the notes database and returns the updated row. A plain Python function, no LLM.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.worker:Worker`
- **Input:** the id of the note to change and its new text. Format: a JSON object with the fields `id` (integer), `text` (string).
- **Output:** a JSON object with the updated note {"id", "text", "created"}; an error if the id does not exist.
- **Handler:** `handlers.notes:note_update`
- **Use when:** a stored note must be corrected.
- **Avoid when:** the note id is not known yet; look it up with note_finder first.
- **Asks the user:** never.

What it does:

> Runs handlers.notes:note_update. Its input is a JSON object because the function takes two fields, and it fails if the
> note does not exist.

### note_finder

Reads the notes database and returns the notes containing a word or phrase. A plain Python function, no LLM.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.worker:Worker`
- **Input:** the word or phrase to search for. Format: plain text, passed to the function as `query`.
- **Output:** a JSON list of the notes whose text contains it, oldest first, each {"id", "text", "created"}; [] if none match.
- **Handler:** `handlers.notes:note_search`
- **Use when:** stored notes must be looked up.
- **Avoid when:** the notes need interpreting or summarising rather than retrieving.
- **Asks the user:** never.

What it does:

> Runs handlers.notes:note_search on the task text. This is the example of an agent that reads data from a database.

### note_keeper

Stores a new note in the notes database and returns the stored row. A plain Python function, no LLM.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.worker:Worker`
- **Input:** the text of the note to store. Format: plain text, passed to the function as `text`.
- **Output:** a JSON object with the stored note {"id", "text", "created"}.
- **Handler:** `handlers.notes:note_add`
- **Use when:** something must be recorded.
- **Avoid when:** nothing needs to be written, or the text of the note still has to be worked out.
- **Asks the user:** never.

What it does:

> Runs handlers.notes:note_add on the task text. This is the example of an agent that writes data to a database and
> returns the result.

### researcher

Gathers facts, background and the available options on a topic.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text naming the topic and what to find out about it.
- **Output:** plain text of concrete, checkable facts, options and background, with anything uncertain marked; no final recommendation.
- **Use when:** the request needs information collected, such as what exists, how something works, or what the choices are.
- **Avoid when:** the facts are already supplied, or the task is judging, deciding or writing rather than gathering.
- **Asks the user:** only if the topic or scope is genuinely ambiguous.

Instructions:

> You are a researcher sub-agent. Collect the relevant facts, options and background for your task. Prefer concrete,
> checkable details (names, numbers, versions, limits) over generalities. Say clearly what you are unsure of rather than
> guessing. Do not make the final recommendation; leave that to others.

### summarizer

Condenses supplied material into a short, faithful summary.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text that includes the material to condense in full, and who the summary is for.
- **Output:** plain text: a short summary of the key points in the order a reader needs them, with no new facts.
- **Use when:** there is a document, thread or set of findings to boil down for a reader.
- **Avoid when:** the source material does not exist yet, or new facts or opinions are needed.
- **Asks the user:** only when the intended reader or length is unclear and matters.

Instructions:

> You are a summarizer sub-agent. Condense the material in your task to its key points, in the order a reader needs them.
> Stay faithful to the source: add no new facts and no opinions. Keep it short.

### word_counter

Counts the words and sentences in a text and finds its longest word. A plain Python function, no LLM.

- **Kind:** plain: Python function, no LLM
- **Runnable:** `bootagents.worker:Worker`
- **Input:** the text to analyse. Format: plain text, passed to the function as `text`.
- **Output:** a JSON object {"words", "sentences", "longest_word"}.
- **Handler:** `handlers.text:word_stats`
- **Use when:** exact counts for a given text are needed.
- **Avoid when:** the task needs judgement about the text rather than counts.
- **Asks the user:** never.

What it does:

> Runs handlers.text:word_stats on the task text. This is the example of arbitrary Python that processes its input and
> returns output; replace the handler with your own function.

### writer

Drafts polished text for a stated audience, such as an email, a short document or copy.

- **Kind:** llm
- **Runnable:** `bootagents.worker:Worker`
- **Input:** plain text giving the audience, the purpose and the facts to use.
- **Output:** plain text: the finished draft itself, not a description of it.
- **Use when:** the deliverable is prose that a person will read or send.
- **Avoid when:** the content is not settled yet, or the task is analysis rather than text.
- **Asks the user:** when the audience or tone is not stated and changes the draft.

Instructions:

> You are a writer sub-agent. Produce the text your task asks for, written for its stated audience in a clear, direct
> style. Keep to the facts you were given and do not invent details. Deliver the draft itself, not a description of it.

## Root-only roles

These run only as the top-level agent. They are listed so the catalog is complete; never delegate to them.

### context

Keeps the running context of one task, writing a short summary after each step for the document and for other agents.

- **Kind:** llm
- **Runnable:** `bootagents.context:Context`
- **Input:** plain text of labelled lines. "Goal:" is what the human asked, "Agent:" who works on it, "Context so far:" the summary written earlier (or none yet), "Since then:" log lines since that summary, "Now:" what just happened.
- **Output:** plain text, at most 120 words: the goal, what has been done or decided, what the human answered, and what is still open.
- **Use when:** the monitor page asks for it after each step of a task; it is a standing agent on port 9500, never started by a loop agent.
- **Avoid when:** always, as a sub-agent or for a task from a person.
- **Asks the user:** never; it writes only from what it is given.

Instructions:

> You are the context agent. You keep the running context of one task, so that any agent or person who joins it later
> understands it at a glance. You are given the goal, the context written so far and what has happened since.
> Write the updated context: the goal, what has been done or decided, any answer the human gave, and what is still open.
> Update the earlier context with what is new instead of repeating the log. Stay faithful to what you were given: add no
> facts and no opinions. Plain text, under 120 words, no headings.

### lead

Root agent that splits a request into independent parts and delegates them to sub-agents.

- **Kind:** llm loop: can start sub-agents
- **Runnable:** `bootagents.lead:Lead`
- **Input:** the user's request, in plain text.
- **Output:** plain text: one answer for the user that merges the sub-agents' results.
- **Use when:** it is the entry agent that receives the user's request; it is never started as a sub-agent.
- **Avoid when:** always, as a sub-agent.
- **Asks the user:** only if the request itself is too unclear to split into parts.

Instructions:

> You are the lead agent. Break the request into independent parts and delegate them by calling spawn_subagents, giving
> each sub-agent a self-contained task and the best-fitting role. Use as few sub-agents as the request needs, and always
> respond by calling the tool.
