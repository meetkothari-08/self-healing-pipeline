"""The agent as a graph of steps.

    investigate -> diagnose -> decide -+-> propose_patch -> verify -> open_pr
                                       |        ^------------'  (one retry)
                                       +-> done (runbook or escalate)

The model decides what to look at and what it means. Everything with consequences (which
action is allowed, what may be edited, whether a fix counts) is decided by code.
"""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict
from uuid import UUID

import psycopg
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from healer.agent.patching import BadPatch, patched_worktree
from healer.agent.pr import open_pr
from healer.agent.sandbox import verify_fix
from healer.agent.schemas import Action, Diagnosis, PatchProposal, RootCause, SandboxResult
from healer.agent.tools import Toolbox, as_json
from healer.agent.trace import Budget, Trace
from healer.llm.client import Conversation, Reply, ToolResult
from healer.settings import Config, Env

log = logging.getLogger(__name__)
PROMPT_VERSION = "v1"
PROMPTS = Path(__file__).parent / "prompts"

# Faults that come from outside can't be fixed by changing our SQL.
UPSTREAM_CAUSES = {RootCause.volume_drop, RootCause.null_spike}


def load_prompt(name: str) -> str:
    return (PROMPTS / f"{name}_{PROMPT_VERSION}.md").read_text(encoding="utf-8")


class State(TypedDict, total=False):
    diagnosis: Diagnosis
    diagnosed_at: datetime
    action: Action
    proposal: PatchProposal
    diff: str
    sandbox: SandboxResult
    attempts: int
    pr_ref: str
    fix_ready_at: datetime


def decide_action(diagnosis: Diagnosis, escalate_below: float) -> Action:
    if diagnosis.root_cause == RootCause.unknown or diagnosis.confidence < escalate_below:
        return "escalate"
    if diagnosis.root_cause in UPSTREAM_CAUSES:
        return "runbook"
    return "code_fix"


def incident_context(conn: psycopg.Connection, incidents: list[dict[str, Any]], head: str) -> str:
    """What the on-call engineer sees first: the failing checks and when they failed."""
    lines = [f"Time now: {datetime.now(UTC).isoformat(timespec='seconds')}"]
    lines.append(f"Deployed commit: {head[:10]}")
    for incident in incidents:
        observed, expected, details, start, end = conn.execute(
            "select observed, expected, details, window_start, window_end "
            "from ops.check_results where id = %s",
            (incident["first_check_result_id"],),
        ).fetchone()
        lines += [
            f"\nIncident {incident['id']}: {incident['check_name']} failed on "
            f"{incident['object_ref']} at {incident['opened_at'].isoformat(timespec='seconds')}",
            f"  observed: {observed}",
            f"  expected: {expected}",
            f"  data window: {start} to {end}" if start else "",
            f"  details: {as_json(details)[:2500]}",
        ]
    return "\n".join(line for line in lines if line)


@dataclass
class Agent:
    env: Env
    config: Config
    run_id: UUID
    incidents: list[dict[str, Any]]
    context: str
    chat: Conversation
    tools: Toolbox
    trace: Trace
    budget: Budget
    folder: Path

    def run(self) -> State:
        """Run to the end. `self.state` keeps partial results if a budget stops the run."""
        self.state: State = {"attempts": 0}
        graph = StateGraph(State)
        steps = [
            self.investigate, self.diagnose, self.decide,
            self.propose_patch, self.verify, self.open_pr,
        ]  # fmt: skip
        for step in steps:
            graph.add_node(step.__name__, self._remember(step))
        graph.add_edge(START, "investigate")
        graph.add_edge("investigate", "diagnose")
        graph.add_edge("diagnose", "decide")
        graph.add_conditional_edges(
            "decide", lambda s: "propose_patch" if s["action"] == "code_fix" else END
        )
        graph.add_edge("propose_patch", "verify")
        graph.add_conditional_edges("verify", self._after_verify)
        graph.add_edge("open_pr", END)
        graph.compile().invoke(self.state)
        return self.state

    def _remember(self, step):
        def wrapped(state: State) -> State:
            update = step(state)
            self.state.update(update)
            return update

        return wrapped

    def _ask(self, name: str, text: str | None, **kwargs: Any) -> Reply:
        self.budget.check()
        reply = self.chat.send(text, **kwargs)
        results = "\n".join(result.content for result in kwargs.get("tool_results", ()))
        self.trace.llm(name, text or results, reply)
        return reply

    # ---------- steps ----------

    def investigate(self, _: State) -> State:
        reply = self._ask("investigate", self.context)
        while reply.tool_calls:
            results, finished = self._run_tools(reply)
            if finished or self.budget.tool_calls_left <= 0:
                self._pending = results  # answered together with the next question
                return {}
            reply = self._ask("investigate", None, tool_results=results)
        self._pending = []
        return {}

    def _run_tools(self, reply: Reply) -> tuple[list[ToolResult], bool]:
        results, finished = [], False
        for call in reply.tool_calls:
            if call.name == "finish_investigation":
                finished = True
                results.append(ToolResult(call.id, "ok"))
                continue
            if self.budget.tool_calls_left <= 0:
                results.append(ToolResult(call.id, "tool call limit reached", is_error=True))
                continue
            self.budget.tool_calls += 1
            started = time.monotonic()
            output, failed = self.tools.run(call.name, call.args)
            self.trace.tool(
                call.name, as_json(call.args), output, int(1000 * (time.monotonic() - started))
            )
            results.append(ToolResult(call.id, output, failed))
        return results, finished

    def diagnose(self, _: State) -> State:
        question, results = load_prompt("diagnose"), self._pending
        for attempt in range(2):
            reply = self._ask("diagnose", question, tool_results=results, schema=Diagnosis)
            try:
                diagnosis = Diagnosis.model_validate_json(reply.text)
                return {"diagnosis": diagnosis, "diagnosed_at": datetime.now(UTC)}
            except ValidationError as exc:
                if attempt == 1:
                    raise
                question, results = f"That was not valid: {exc}\nTry again.", []
        raise AssertionError("unreachable")

    def decide(self, state: State) -> State:
        limit = self.config.agent.escalate_below_confidence
        return {"action": decide_action(state["diagnosis"], limit)}

    def propose_patch(self, state: State) -> State:
        if state["attempts"] == 0:
            question = load_prompt("patch") + self._code_listing()
        else:
            question = f"The fix failed: {state['sandbox'].reason}\nPropose a corrected fix."
        reply = self._ask("propose_patch", question, schema=PatchProposal)
        try:
            proposal = PatchProposal.model_validate_json(reply.text)
        except ValidationError as exc:
            raise BadPatch(f"no usable patch: {exc}") from exc
        return {"proposal": proposal, "attempts": state["attempts"] + 1}

    def _code_listing(self) -> str:
        """All models and macros. They are small, and seeing them avoids wrong `old_text`."""
        root = self.env.pipeline_workspace
        files = sorted((root / "dbt").glob("models/**/*.sql"))
        files += sorted((root / "dbt").glob("macros/*.sql"))
        return "".join(
            f'\n<file path="{file.relative_to(root).as_posix()}">\n'
            f"{file.read_text(encoding='utf-8')}</file>\n"
            for file in files
        )

    def verify(self, state: State) -> State:
        started = time.monotonic()
        diff = ""
        try:
            with patched_worktree(self.env.pipeline_workspace, state["proposal"]) as (tree, diff):
                opened_at = min(incident["opened_at"] for incident in self.incidents)
                result = verify_fix(
                    self.env, self.config, tree, self.run_id, opened_at, datetime.now(UTC)
                )
        except BadPatch as exc:
            result = SandboxResult(passed=False, reason=f"patch rejected: {exc}")
        self.trace.tool(
            "run_sandbox",
            diff or as_json([edit.model_dump() for edit in state["proposal"].edits]),
            as_json(result.model_dump()),
            int(1000 * (time.monotonic() - started)),
        )
        return {"sandbox": result, "diff": diff}

    def _after_verify(self, state: State) -> str:
        if state["sandbox"].passed:
            return "open_pr"
        again = state["attempts"] < self.config.agent.max_patch_attempts
        return "propose_patch" if again else END

    def open_pr(self, state: State) -> State:
        ref = open_pr(
            self.env,
            self.run_id,
            self.folder,
            state["diagnosis"],
            self.incidents,
            state["proposal"],
            state["diff"],
            state["sandbox"],
        )
        return {"pr_ref": ref, "fix_ready_at": datetime.now(UTC)}
