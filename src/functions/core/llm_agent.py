"""Type 2, LLMAgent: an LLM conversation that can call tools."""
import json
import skills
from functions import agents, history, llm, properties, tools, trace, vault
from functions.core.agent import Agent, Done, Job, Pause, Result


class LLMAgent(Agent):
    """Base class of every LLM agent. The model calls the tools its skill lists (and may ask the human); the agent runs
    them and feeds the results back, until the model answers. max_steps caps the number of model turns. Subclasses can
    offer more tools by overriding extra_tools (LoopAgent adds spawn_subagents) and handle them in run_call."""
    about = agents.about("llm")
    declares = properties.LLM                 # what it needs and accepts, with the defaults
    max_steps = 6
    can_ask = True                    # False for an agent that has no one to ask (it is not offered the ask_user tool)

    def extra_tools(self, job: Job) -> list[dict]:
        return []

    def tool_specs(self, job: Job) -> list[dict]:
        specs = [llm.ASK_TOOL] if self.can_ask and job.asks < 2 else []
        specs = specs + tools.specs(skills.get(self.role).tools) + self.extra_tools(job)
        if (keep := skills.get(self.role).keep_tools) is not None:           # a skillset's role that keeps only some tools
            specs = [s for s in specs if s["name"] in (llm.ASK, llm.SPAWN) or s["name"] in keep]
        rules = job.task.skillset
        return specs if rules is None else [s for s in specs if s["name"] in (llm.ASK, llm.SPAWN) or rules.allows_tool(s["name"])]

    def refuse_tool(self, job: Job, call: llm.Call) -> "Result | None":
        """A tool the skillset does not allow is not run, even if the model names it (asking the human and delegating are
        not tools: delegating is governed by the roles). The refusal goes back to the model as the tool's result."""
        rules = job.task.skillset
        keep = skills.get(self.role).keep_tools
        if keep is not None and call.name not in (llm.ASK, llm.SPAWN, *keep):
            return Result(f"tool '{call.name}' is not one of this role's tools", error=True)
        if rules is not None and call.name not in (llm.ASK, llm.SPAWN) and not rules.allows_tool(call.name):
            return Result(f"tool '{call.name}' is not allowed by the skillset {rules.name!r}", error=True)

    def check_tokens(self, job: Job) -> None:
        """Stop before another model call once the skillset's token limit is used up (this agent's calls and the sub-agents'
        that have reported)."""
        rules = job.task.skillset
        used = job.ledger.total.total
        if rules is not None and rules.max_tokens is not None and used > rules.max_tokens:
            raise RuntimeError(f"{self.role} stopped: the skillset {rules.name!r} allows {rules.max_tokens} tokens and {used} were used")

    async def work(self, job, up):
        while True:
            if job.queue:                                                # run the tool calls of the last model turn
                call = job.queue[0]
                out = self.refuse_tool(job, call) or await self.run_call(job, up, call)
                if isinstance(out, Pause): return out
                job.queue.pop(0)
                block = {"type": "tool_result", "tool_use_id": call.id, "content": out.text}
                if out.error: block["is_error"] = True
                trace.write(self.role, job.task.id, "tool", name=call.name, input=call.input, output=out.text, error=out.error)
                job.tool_results.append(block)
                continue
            if job.tool_results:                                         # hand the results back to the model
                job.messages.append({"role": "user", "content": job.tool_results}); job.tool_results = []
                history.shrink(job.messages)                             # older long results become stubs: they were paid for on every step
            if job.steps >= self.max_steps:
                raise RuntimeError(f"{self.role} used all {self.max_steps} steps without finishing")
            self.check_tokens(job)
            job.steps += 1
            rules = {"skillset": job.task.skillset} if job.task.skillset is not None else {}      # only a session with rules passes them
            turn = await llm.chat(self.role, job.messages, self.tool_specs(job), job.task.brief, **rules)
            job.ledger.add(self.role, turn.usage)                        # count the call, even if the task then fails
            trace.write(self.role, job.task.id, "model", step=job.steps, blocks=turn.blocks, usage=turn.usage.to_dict(),
                        seconds=round(turn.seconds, 2))
            if turn.parts: await self.say(up, self.token_line(turn))      # live calls only: where this call's tokens went
            job.messages.append({"role": "assistant", "content": turn.blocks})
            if not turn.calls: return Done(turn.text)
            job.queue = list(turn.calls)

    @staticmethod
    def token_line(turn: llm.Turn) -> str:
        """One log line for a live model call: what it cost, how long it took and where the input went (the eval rig reads it,
        see evals/runner.py)."""
        u = turn.usage
        cached = f", {u.cache_read:,} cached" if u.cache_read else ""
        written = f", {u.cache_write:,} written to the cache" if u.cache_write else ""
        parts = ", ".join(f"{name} {n:,}" for name, n in turn.parts.items())
        return f"model call: in {u.input:,}{cached}{written}, out {u.output:,}, {turn.seconds:.1f} s (input by part, about: {parts})"

    async def run_call(self, job: Job, up, call: llm.Call) -> "Result | Pause":
        """Run one tool call of the model and return its result (or a Pause when the human has to answer)."""
        if call.name == llm.ASK:
            if job.pending_answer is not None:                           # resumed: the human answered
                answer, job.pending_answer = job.pending_answer, None
                job.asks += 1
                return Result(answer)
            return Pause(call.input.get("question", "?"), ("self", None))
        if call.name in skills.get(self.role).tools:
            return await self.run_tool(up, tools.get(call.name), call)
        return Result(f"unknown tool '{call.name}'", error=True)

    async def run_tool(self, up, tool: tools.Tool, call: llm.Call) -> Result:
        """Run one registered (or generated) tool for the model; an error goes back to the model as an error result."""
        await self.say(up, f"tool {call.name} {json.dumps(call.input)[:60]}")
        try: return Result(await tools.run(tool, call.input))
        except Exception as e:                                           # let the model recover (it never sees a credential)
            return Result(vault.scrub(f"{type(e).__name__}: {e}"), error=True)
