"""Type 2, LLMAgent: an LLM conversation that can call tools."""
import json
import skills
from functions import agents, llm, tools, vault
from functions.core.agent import Agent, Done, Job, Pause, Result


class LLMAgent(Agent):
    """Base class of every LLM agent. The model calls the tools its skill lists (and may ask the human); the agent runs
    them and feeds the results back, until the model answers. max_steps caps the number of model turns. Subclasses can
    offer more tools by overriding extra_tools (LoopAgent adds spawn_subagents) and handle them in run_call."""
    about = agents.about("llm")
    max_steps = 6
    can_ask = True                    # False for an agent that has no one to ask (it is not offered the ask_user tool)

    def extra_tools(self, job: Job) -> list[dict]:
        return []

    def tool_specs(self, job: Job) -> list[dict]:
        specs = [llm.ASK_TOOL] if self.can_ask and job.asks < 2 else []
        return specs + tools.specs(skills.get(self.role).tools) + self.extra_tools(job)

    async def work(self, job, up):
        while True:
            if job.queue:                                                # run the tool calls of the last model turn
                call = job.queue[0]
                out = await self.run_call(job, up, call)
                if isinstance(out, Pause): return out
                job.queue.pop(0)
                block = {"type": "tool_result", "tool_use_id": call.id, "content": out.text}
                if out.error: block["is_error"] = True
                job.tool_results.append(block)
                continue
            if job.tool_results:                                         # hand the results back to the model
                job.messages.append({"role": "user", "content": job.tool_results}); job.tool_results = []
            if job.steps >= self.max_steps:
                raise RuntimeError(f"{self.role} used all {self.max_steps} steps without finishing")
            job.steps += 1
            turn = await llm.chat(self.role, job.messages, self.tool_specs(job), job.task.brief)
            job.ledger.add(self.role, turn.usage)                        # count the call, even if the task then fails
            job.messages.append({"role": "assistant", "content": turn.blocks})
            if not turn.calls: return Done(turn.text)
            job.queue = list(turn.calls)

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
