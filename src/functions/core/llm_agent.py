"""Type 2, LLMAgent: an LLM conversation that can call tools."""
import json
import skills
from functions import agents, history, llm, mcp_tools, properties, results, tools, trace, vault
from functions.core.agent import Agent, Done, Job, Pause, Result
from functions.tokens import estimate

ATTACH = "attach_file"            # the tool every LLM agent has to return a file (handlers.files)


class LLMAgent(Agent):
    """Base class of every LLM agent. The model calls the tools its skill lists (and may ask the human); the agent runs
    them and feeds the results back, until the model answers. max_steps caps the number of model turns. Subclasses can
    offer more tools by overriding extra_tools (LoopAgent adds spawn_subagents) and handle them in run_call."""
    about = agents.about("llm")
    declares = properties.LLM                 # what it needs and accepts, with the defaults
    max_steps = 6
    can_ask = True                    # False for an agent that has no one to ask (it is not offered the ask_user tool)
    can_attach = True                 # False for an agent whose answer is not a task result (it is not offered attach_file)

    def extra_tools(self, job: Job) -> list[dict]:
        return []

    def remote_tools(self, job: Job) -> dict:
        """The tools of the MCP servers the role attaches (functions.mcp_tools), made once per task. A call is made here, in
        this process: it is not a sub-agent."""
        if not skills.get(self.role).mcp:
            return {}
        if job.remote_tools is None:
            job.remote_tools = mcp_tools.make_tools(skills.get(self.role))
        return job.remote_tools

    def tool_specs(self, job: Job) -> list[dict]:
        specs = [llm.ASK_TOOL] if self.can_ask and job.asks < 2 else []
        specs = specs + tools.specs(skills.get(self.role).tools)
        specs += [t.spec() for t in self.remote_tools(job).values() if self.can_ask or not t.approval]
        specs += self.extra_tools(job)
        if self.can_attach and ATTACH not in skills.get(self.role).tools:
            specs += tools.specs((ATTACH,))
        if (keep := skills.get(self.role).keep_tools) is not None:           # a skillset's role that keeps only some tools
            specs = [s for s in specs if s["name"] in (llm.ASK, llm.SPAWN, ATTACH) or s["name"] in keep]
        rules = job.task.skillset
        return specs if rules is None else [s for s in specs if s["name"] in (llm.ASK, llm.SPAWN) or rules.allows_tool(s["name"])]

    def refuse_tool(self, job: Job, call: llm.Call) -> "Result | None":
        """A tool the skillset does not allow is not run, even if the model names it (asking the human and delegating are
        not tools: delegating is governed by the roles). The refusal goes back to the model as the tool's result."""
        rules = job.task.skillset
        keep = skills.get(self.role).keep_tools
        if keep is not None and call.name not in (llm.ASK, llm.SPAWN, ATTACH, *keep):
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

    def can_take_a_step(self, job: Job) -> bool:
        """Whether another model call is possible, so that asking for a better answer cannot lose the one there is."""
        try: self.check_tokens(job)
        except RuntimeError: return False
        return job.steps < self.max_steps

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
            if turn.cut:                                                 # a cut answer is never passed on as a whole one
                raise RuntimeError(f"{self.role}'s answer was cut off: it is longer than the model can give in one turn")
            if not turn.calls:
                text = self.final_text(job, turn.text)
                if skills.get(self.role).returns == "json" and results.as_json(text) is None and not job.json_retried:
                    job.json_retried = True                              # once: the check at the end then fails the task
                    job.messages.append({"role": "user", "content": "That is not valid JSON. Answer again with only the JSON, "
                                                                    "complete, with nothing before or after it."})
                    continue
                limit = skills.get(self.role).max_result_tokens
                if limit and (size := estimate(text)) > limit:
                    if not job.shortened and self.can_take_a_step(job):
                        job.shortened = True
                        await self.say(up, f"the result is about {size:,} tokens, over {limit:,}: asking for a shorter one")
                        job.messages.append({"role": "user", "content": (
                            f"That result is about {size} tokens and yours may be at most {limit}. Answer again, compressed to fit: "
                            "keep what matters for the task and drop the rest. Text put in with {{result:NAME}} counts too."
                            + (" Answer with only valid JSON." if skills.get(self.role).returns == "json" else ""))})
                        continue
                    await self.say(up, f"the result is about {size:,} tokens, over {limit:,}: passed on whole")     # never cut
                return Done(text)
            job.queue = list(turn.calls)

    def final_text(self, job: Job, text: str) -> str:
        """The answer as it is returned (LoopAgent puts sub-agents' results where the model asked for them)."""
        return text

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
        if remote := self.remote_tools(job).get(call.name):
            return await self.run_remote(job, up, remote, call)
        if call.name in skills.get(self.role).tools or (call.name == ATTACH and self.can_attach):
            return await self.run_tool(up, tools.get(call.name), call)
        return Result(f"unknown tool '{call.name}'", error=True)

    async def run_remote(self, job: Job, up, tool: tools.Tool, call: llm.Call) -> "Result | Pause":
        """A tool of an MCP server. One that changes data runs only after the human said yes to this very call."""
        if not tool.approval:
            return await self.run_tool(up, tool, call)
        if held := self.approval(job, tool, call):
            return held
        await self.say(up, f"approved by the human: {call.name}")
        out = await self.run_tool(up, tool, call)
        if out.error:
            out.text += "\nThe change may or may not have been made: check before you try it again."
        return out

    def approval(self, job: Job, tool: tools.Tool, call: llm.Call) -> "Result | Pause | None":
        """None when the human has approved the call; else the Pause that asks them, or what the model is told instead. An
        answer counts only for the call that was shown (job.approving)."""
        if not self.can_ask:
            return Result(f"{call.name} needs the human's approval and this agent has no one to ask", error=True)
        if job.approving != call.id or job.pending_answer is None:
            if errors := tools.validate(call.input, tool.schema):          # do not ask about a call that cannot be made
                return Result(f"bad input for {call.name}: " + "; ".join(errors), error=True)
            try: question = mcp_tools.question(call.name, call.input)
            except ValueError as e: return Result(str(e), error=True)
            job.approving, job.pending_answer = call.id, None
            return Pause(question, ("self", None))
        answer, job.pending_answer, job.approving = job.pending_answer, None, None
        if answer.strip().lower() in ("yes", "y"):
            return None
        return Result(f"The human did not approve this call, so it was not made. Their answer: {answer}", error=True)

    async def run_tool(self, up, tool: tools.Tool, call: llm.Call) -> Result:
        """Run one registered (or generated) tool for the model; an error goes back to the model as an error result."""
        await self.say(up, f"tool {call.name} {json.dumps(call.input)[:60]}")
        attached = results.task_list()
        before = len(attached)
        try:
            out = await tools.run(tool, call.input)
            if made := attached[before:]:                                # the model is told what went along, never shown it
                out += f"\n[attached to your result: {results.describe(made)}]"
            return Result(out)
        except Exception as e:                                           # let the model recover (it never sees a credential)
            return Result(vault.scrub(f"{type(e).__name__}: {e}"), error=True)
