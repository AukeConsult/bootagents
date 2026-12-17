"""Type 3, LoopAgent: an LLM loop that can start sub-agents."""
import asyncio, hashlib, json, re
from dataclasses import dataclass, fields, is_dataclass, replace
from a2a.helpers import new_text_message
from a2a.types import SendMessageRequest, TaskState
import skills
from functions import agents, env, filters, llm, params, properties, request as requests, results, skillset as skillsets, vault
from functions.core.agent import Job, Pause, Result, wait_for_card
from functions.core.llm_agent import LLMAgent
from functions.core.organizer import Lease, Remote, process_role
from functions.core.runnable import Runnable, child_port, resolve_runnable
from functions.serve import connect, consume, own_events
from functions.task import (MAX_CHILDREN, MAX_DEPTH, round_cost, share_budget, with_answer, with_budget, with_depth, with_hook,
                            with_parent, with_request, with_service, with_skillset)


MARKER = re.compile(r"\{\{result:([\w#]+)\}\}")          # in a loop agent's answer: put that sub-agent's whole result here


@dataclass(frozen=True)
class Question:
    """A sub-agent's question for this agent's model (collect returns it instead of the results)."""
    role: str
    text: str


def canonical(value):
    """A value as plain JSON data in one fixed order, for comparing what two sub-agent processes would run with."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: canonical(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict): return {str(k): canonical(v) for k, v in sorted(value.items(), key=lambda i: str(i[0]))}
    if isinstance(value, (set, frozenset)): return sorted(repr(canonical(v)) for v in value)
    if isinstance(value, (list, tuple)): return [canonical(v) for v in value]
    return value if isinstance(value, (str, int, float, bool, type(None))) else repr(value)


class LoopAgent(LLMAgent):
    """Base class of every loop agent: an LLMAgent that can also start sub-agents (the spawn_subagents tool). Each
    spawn call runs a round: borrow the sub-agents, forward their logs and questions upward, wait for all results, return
    them to the model, which may then delegate again or answer. Which code starts for a sub-agent is up to its role: the
    skill names the runnable (see runnable_for). The processes belong to the organizer at the top of the tree
    (functions.core.organizer), which keeps one per parameter set for every agent below it."""
    about = agents.about("loop")
    declares = properties.Loop                 # what it needs and accepts, with the defaults
    max_steps = properties.Loop.tops["max_steps"]

    def runnable_for(self, role: str) -> type[Runnable]:
        """The runnable to start for a sub-agent of this role: the one its skill names (`runnable:`). It is started as
        `python -m <module> <role> <port> --depth --budget --parent-port`."""
        return resolve_runnable(skills.get(role).runnable)

    def max_depth(self, job: Job) -> int:
        """How deep this task may nest: the standard limit, or the skillset's or a guardrail's if that is lower."""
        rules = job.task.skillset
        return job.guards.low("max_depth", MAX_DEPTH if rules is None else rules.limit("max_depth", MAX_DEPTH))

    def max_children(self, job: Job) -> int:
        """How many sub-agents may start at a time."""
        rules = job.task.skillset
        return job.guards.low("max_children", MAX_CHILDREN if rules is None else rules.limit("max_children", MAX_CHILDREN))

    def guarded(self, job: Job, role: str) -> str:
        """The guardrail that keeps this role from being started, or "" if none does."""
        if not job.guards:
            return ""
        skill = skills.get(role)
        return job.guards.refuses_role(skill) or job.guards.refuses_role(replace(skill, name=role))

    def blocked(self, job: Job) -> set[str]:
        """The catalog roles the guardrails keep from being started."""
        return {n for n in skills.spawnable_names() if self.guarded(job, n)} if job.guards else set()

    def prompt_rules(self, job: Job):
        """The task's skillset, and in what the planner reads also without the roles the guardrails refuse."""
        rules = job.task.skillset
        if not (blocked := self.blocked(job)):
            return rules
        return skillsets.combine(rules, skillsets.Skillset(name="guardrails", deny_roles=frozenset(blocked)))

    def allowed_roles(self, job: Job):
        """The roles this task may start (a set), or None if the skillset does not narrow them."""
        rules, blocked = job.task.skillset, self.blocked(job)
        if rules is None and not blocked:
            return None
        return {n for n in skills.spawnable_names() if (rules is None or rules.allows_role(n)) and n not in blocked}

    def refusal(self, job: Job, subtasks: list[dict]) -> str:
        """Why these sub-agents may not start under the task's skillset or guardrails, or "" if they may. A role that is not in
        the catalog counts as the role it would fall back to, so it cannot be a way round the roles list."""
        if held := [s["role"] for s in subtasks if self.guarded(job, s["role"])]:
            return f"the guardrail {self.guarded(job, held[0])} does not allow the role(s) {', '.join(held)}"
        rules = job.task.skillset
        if rules is None: return ""
        bad = [s["role"] for s in subtasks if not (rules.allows_role(s["role"]) and rules.allows_role(skills.get(s["role"]).name))]
        if not bad: return ""
        allowed = sorted(self.allowed_roles(job))
        return (f"the skillset {rules.name!r} does not allow the role(s) {', '.join(bad)}; "
                f"allowed: {', '.join(allowed) or 'none, so do the work yourself'}")

    def extra_tools(self, job):
        roles = self.allowed_roles(job)
        may = job.task.depth < self.max_depth(job) and job.left >= 1 and self.max_children(job) >= 1 and (roles is None or roles)
        return ([llm.spawn_tool(roles)] if may else []) + ([llm.ANSWER_TOOL] if job.asked_by_sub else [])

    async def run_call(self, job, up, call):
        if call.name == llm.ANSWER_SUB:
            return await self.answer_subagent(job, up, call)
        if call.name != llm.SPAWN:
            return await super().run_call(job, up, call)
        if job.spawn_id != call.id:                                      # a new round
            if job.spawn_id is not None:
                return Result("cannot start sub-agents: some are still working; answer their question with answer_subagent",
                              error=True)
            try: asked = llm.subagent_list(call.input.get("subagents"))
            except ValueError as e: return Result(f"cannot start sub-agents: {e}", error=True)
            subtasks = llm.unique_roles(asked[:self.max_children(job)])
            if not subtasks or job.task.depth >= self.max_depth(job) or job.left < 1:
                return Result("cannot start sub-agents: depth or budget exhausted", error=True)
            if self.refusal(job, subtasks):
                return Result("cannot start sub-agents: " + self.refusal(job, subtasks), error=True)
            await self.start_round(job, up, call.id, subtasks)
        return await self.finish_round(job, up)

    async def finish_round(self, job: Job, up) -> "Result | Pause":
        """What a call that waits for the round gives the model: the results, or a sub-agent's question first."""
        answers = await self.collect(job, up)
        if isinstance(answers, Pause): return answers
        if isinstance(answers, Question):
            waiting = [s["role"] for s in job.subtasks if s["role"] not in job.results and s["role"] != answers.role]
            return Result(vault.scrub(f"[{answers.role}] asks you: {answers.text}\n\nAnswer with answer_subagent (role "
                                      f"{answers.role!r}); leave the answer out if you have nothing to add."
                                      + (f" Still working: {', '.join(waiting)}." if waiting else "")))
        return self.round_result(job, answers)

    async def answer_subagent(self, job: Job, up, call) -> "Result | Pause":
        if job.answering != call.id:                                     # (else: resumed while collecting after the answer)
            role = str(call.input.get("role") or "")
            if job.open_question is None or role != job.open_question[0]:
                return Result(f"no sub-agent called {role!r} is waiting for an answer", error=True)
            job.answering = call.id
            await self.reply(job, up, role, str(call.input.get("answer") or "").strip())
        out = await self.finish_round(job, up)
        if not isinstance(out, Pause): job.answering = None
        return out

    async def reply(self, job: Job, up, role: str, answer: str) -> None:
        """Give a sub-agent the answer to its question ("" : there is nothing to add)."""
        job.open_question = None
        await self.say(up, f"answered {role}: {filters.out(answer)[:200]}" if answer else f"nothing to add for {role}")
        job.answers[role].set_result(answer or llm.NOTHING)

    async def caller_question(self, job: Job, up, role: str, text: str) -> "Question | Pause | None":
        """A sub-agent asked its caller, which is this agent: its model gets the question."""
        job.open_question, job.asked_by_sub = (role, text), True
        job.questions_heard += 1
        return Question(role, text)

    async def between_steps(self, job, up):
        """Collect a round whose question the model did not answer: the sub-agents are told there is nothing to add."""
        while job.draining:
            out = await self.collect(job, up)
            if isinstance(out, Pause): return out
            if isinstance(out, Question):
                await self.reply(job, up, out.role, "")
                continue
            job.draining = False
            job.messages.append({"role": "user", "content": "Your sub-agents have answered:\n\n" + self.round_result(job, out).text})
        return None

    async def before_answer(self, job, up):
        """A sub-agent still waits for an answer: the model is told once; after that it gets none and the round is collected."""
        if job.open_question is None:
            return False
        if not job.reminded:
            job.reminded = True
            job.messages.append({"role": "user", "content": f"The sub-agent {job.open_question[0]} is still waiting for your "
                                                            "answer. Call answer_subagent first, then give your result."})
            return True
        await self.reply(job, up, job.open_question[0], "")
        job.draining = True
        return True

    def round_result(self, job: Job, answers: dict) -> Result:
        results.add(job.attachments, job.round_attachments)              # they go with this agent's result
        blocks = []
        for role, text in answers.items():                               # whole: a sub-agent's result is never cut
            name, n = role, 1
            while name in job.child_texts:                               # the same role in an earlier round
                n += 1
                name = f"{role}#{n}"
            job.child_texts[name] = text
            files = job.child_files.get(role)
            blocks.append(f"## {name}\n{text}" + (f"\n[attached to your result: {results.describe(files)}]" if files else ""))
        return Result(vault.scrub("\n\n".join(blocks)))                  # what goes back to the model never has a credential

    def final_text(self, job: Job, text: str) -> str:
        """`{{result:name}}` in the answer becomes that sub-agent's whole result, so the model need not retype it."""
        return MARKER.sub(lambda m: job.child_texts.get(m.group(1), m.group(0)), text)

    async def collect(self, job: Job, up) -> "dict[str, str] | Pause | Question":
        """Wait for the round's sub-agents, forwarding their logs and debug records and relaying their questions: one for the
        human upward (a Pause; call again after the answer), one for the caller to `caller_question`. Returns every result by
        role and ends the round (their attachments are then in job.round_attachments). A failed sub-agent fails this agent."""
        while len(job.results) < len(job.subtasks):
            if job.asking is None and job.open_question is None and job.caller_waiting:
                if outcome := await self.caller_question(job, up, *job.caller_waiting.pop(0)):
                    return outcome
                continue
            if job.asking is None and job.waiting:                       # relay the next sub-agent question upward
                role, q = job.waiting.pop(0)
                return Pause(f"[{role}] asks: {q}", ("child", role))
            kind, role, text = await job.events.get()
            if kind == "log": await self.send(up, self.record(text))     # a sub-agent's log line, forwarded verbatim
            elif kind == "debug": await self.send_record(up, text)       # a debug record, passed on as it is
            elif kind == "ask": job.waiting.append((role, text))
            elif kind == "ask_caller": job.caller_waiting.append((role, text))
            elif kind == "fail":
                while not job.events.empty():                            # what the others have recorded goes on first
                    other, _, record = job.events.get_nowait()
                    if other == "debug": await self.send_record(up, record)
                raise RuntimeError(f"{role} failed: {text}")
            else: job.results[role] = text
        answers = dict(job.results)
        job.round_attachments = [a for role in answers for a in job.child_files.get(role, ())]
        self.end_round(job)
        return answers

    async def start_round(self, job: Job, up, call_id: str, subtasks: list[dict], leaf: bool = False):
        """Start the round's sub-agents. A `leaf` round starts children that may not start any of their own: each costs
        one agent of the budget, and gets none to hand on (a repeat agent's worker and checker)."""
        self.check_deadline(job)
        why = self.refusal(job, subtasks)
        if why:
            raise RuntimeError("cannot start sub-agents: " + why)             # the repeat agent's worker and checker come this way
        if leaf:
            n = max(0, min(len(subtasks), MAX_CHILDREN, job.left))
            budgets, cost = [0] * n, n
        else:
            n, budgets = share_budget(job.left, [self.wants_budget(s["role"]) for s in subtasks])
            cost = round_cost(budgets, job.task.depth + 1)
        job.left -= cost
        job.spawn_id, job.results = call_id, {}
        job.subtasks = [{**s, "budget": b} for s, b in zip(subtasks[:n], budgets)]     # its share travels with the task
        job.child_files, job.round_attachments, job.child_tasks = {}, [], {}
        await self.say(up, f"spawning {n} sub-agent(s): " + ", ".join(s["role"] for s in job.subtasks))
        async def lend(role):
            lease = await self.borrow(job, process_role(role))
            if job.closed:                                               # the task ended while the process was starting
                self.give_back(job, lease)
                return
            job.leases[role] = lease
            if lease.withheld:
                await self.say(up, f"withholding credentials from {role}: {', '.join(lease.withheld)} "
                                   f"(skillset {job.task.skillset.name!r})")
            if lease.given: await self.say(up, f"passing credentials to {role}: {', '.join(lease.given)}")
            await self.say(up, f"{'reusing' if lease.reused else 'started'} sub-agent {role} (pid {lease.pid})")

        self.activity(job, "waiting for sub-agents")
        outcomes = await asyncio.gather(*[lend(s["role"]) for s in job.subtasks], return_exceptions=True)
        if failed := next((o for o in outcomes if isinstance(o, BaseException)), None):
            self.release_children(job)
            raise failed
        job.running = {s["role"]: asyncio.create_task(self.run_child(job, s, job.leases[s["role"]].port))
                       for s in job.subtasks if s["role"] in job.leases}
        job.bg = list(job.running.values())

    async def borrow(self, job: Job, role: str) -> Lease:
        """A process for a sub-agent: the organizer lends it (here, if this agent is the organizer)."""
        if self.parent_port:
            return await Remote(job.hook, self.port).lease(role, job.task.id)
        return await self.organizer.lend(job, role, ticket=job.hook.ticket if job.hook else "")

    def starter(self, role: str, needs: tuple, roles: str, ceiling: int):
        """How to start the process for a role: (process, port) once it serves."""
        async def start():
            proc = self.spawn_child(self.runnable_for(role), role, budget=ceiling, credentials=needs,     # it takes a port from the OS
                                    **({"embedded": roles} if roles else {}))
            try:
                port = await child_port(proc)                            # what the child announced
                await wait_for_card(port, proc)
            except BaseException:
                self.stop([proc])
                raise
            return proc, port
        return start

    def parameter_set(self, job: Job, role: str, needs: tuple, roles: str, ceiling: int) -> str:
        """What a process for this role would run with, as one hash: two tasks share a process only if it is the same. The
        role as written and as used, the skillset's own roles and values, the parameters, the model and the values of the
        credentials it is handed (hashed: never kept or shown)."""
        skill = skills.get(role)
        values, _ = params.resolve(skill.params, skill.name)
        what = [role, canonical(skills.raw(role)), canonical(skill), roles, canonical(values), canonical(job.layer),
                llm.model(role), env.value("llm_model"), canonical(vault.grant(needs)), ceiling]
        return hashlib.sha256(json.dumps(what, sort_keys=True, default=repr).encode("utf-8")).hexdigest()

    @staticmethod
    def wants_budget(role: str):
        """What a child of this role needs for its own descendants: nothing (it starts nobody), a number (a repeat agent starts its
        worker and checker each round), or None (a loop agent may start any). An agent is not given budget it cannot use, so the
        caller keeps it for a later round."""
        skill = skills.get(role)
        if skill.kind == "loop": return None
        if skill.kind == "repeat": return 2 * skill.max_rounds
        return 0

    def end_round(self, job: Job):
        for t in job.bg: t.cancel()
        self.release_children(job)                                       # the processes stay for the next round or task
        job.bg, job.subtasks, job.results, job.spawn_id = [], [], {}, None
        job.caller_waiting, job.open_question = [], None

    async def run_child(self, job: Job, s: dict, port: int):
        """Talk to one sub-agent: forward its logs, park its questions until the answer arrives, collect its result."""
        role = s["role"]
        def on_status(state, text):
            if text and state == TaskState.TASK_STATE_WORKING: job.events.put_nowait(("log", role, text))
        def on_debug(record):
            job.events.put_nowait(("debug", role, record))
        task_id = job.child_tasks[role] = asyncio.get_running_loop().create_future()     # needed to cancel it
        def on_task(found):
            if not task_id.done(): task_id.set_result(found)
        try:
            client = await connect(f"http://127.0.0.1:{port}")
            msg = with_skillset(with_service(with_parent(new_text_message(s["task"], role=1), job.task.id), job.task.service_id),
                                job.task.skillset)                       # the rules go down with the task
            with_request(msg, requests.Request(job.task.request.debug, job.guards, job.deadline))   # and all that holds this agent
            with_budget(msg, s.get("budget"))
            with_depth(with_hook(msg, job.hook), job.task.depth + 1)     # where it reports its status, and how deep it is
            own = msg.message_id
            while True:
                stream = own_events(client.send_message(SendMessageRequest(message=msg)), own, on_task=on_task)
                r = await consume(stream, on_status=on_status, on_debug=on_debug)
                if r["state"] != TaskState.TASK_STATE_INPUT_REQUIRED:
                    job.ledger.merge(r.get("tokens"))                     # what this sub-agent (and its own sub-agents) spent
                if r["state"] == TaskState.TASK_STATE_INPUT_REQUIRED:
                    fut = asyncio.get_running_loop().create_future(); job.answers[role] = fut
                    await job.events.put(("ask_caller" if r.get("ask") == "caller" else "ask", role, r["text"]))
                    answer = await fut
                    reply = new_text_message(answer, role=1, task_id=r["task_id"], context_id=r["context_id"])
                    msg = with_hook(with_answer(with_service(reply, job.task.service_id), r.get("question")), job.hook)
                    continue
                if r["state"] != TaskState.TASK_STATE_COMPLETED:
                    await job.events.put(("fail", role, r["text"] or f"ended in state {r['state']}")); break
                job.child_files[role] = r.get("attachments") or []
                await job.events.put(("done", role, "\n".join(r["artifacts"]) or r["text"])); break
            await client.close()
        except Exception as e:
            await job.events.put(("fail", role, repr(e)))
