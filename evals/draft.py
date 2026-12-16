"""Drives the role skillset_designer the way the Skillsets page does. The page does not send it a task: it calls
functions.skillset_draft.draft() with a description. The rig runs this module in a process of its own, with the run's
environment, gives it the case's input on stdin and reads one JSON line from stdout: {"state", "output", "tokens",
"model_seconds", "seconds"}. The output of a completed run is what draft() returned, as JSON."""
import asyncio
import json
import sys
import time

from functions import llm, skillset_draft, trace


async def drive(description: str) -> dict:
    turns, chat = [], llm.chat

    async def counted(role, messages, tools, *args, **kwargs):     # draft() reports only a total, and writes no trace
        turn = await chat(role, messages, tools, *args, **kwargs)
        turns.append(turn)
        trace.write(role, "draft", "model", blocks=turn.blocks, usage=turn.usage.to_dict(), seconds=round(turn.seconds, 2))
        return turn

    llm.chat = counted
    started = time.monotonic()
    try:
        result = await skillset_draft.draft(description)
        result.pop("tokens", None)
        state, output = "completed", json.dumps(result, ensure_ascii=False)
    except (ValueError, RuntimeError) as e:
        state, output = "failed", str(e)
    finally:
        llm.chat = chat
    used = [t.usage for t in turns if not t.usage.estimated]
    tokens = {"input": sum(u.input for u in used), "output": sum(u.output for u in used), "total": sum(u.total for u in used),
              "calls": len(used), "cache_read": sum(u.cache_read for u in used)} if used else {}
    return {"state": state, "output": output, "tokens": tokens, "model_seconds": sum(t.seconds for t in turns),
            "seconds": time.monotonic() - started}


if __name__ == "__main__":
    text = sys.stdin.buffer.read().decode("utf-8")
    print(json.dumps(asyncio.run(drive(text))))                    # ASCII, so the console's code page cannot garble it
