"""Waits for incidents and starts one agent run at a time."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from healer.agent.graph import PROMPT_VERSION, Agent, State, incident_context, load_prompt
from healer.agent.patching import BadPatch
from healer.agent.pr import render
from healer.agent.tools import Toolbox
from healer.agent.trace import Budget, BudgetExceeded, Trace
from healer.llm.client import Conversation, start_conversation
from healer.settings import Config, Env
from healer.storage.db import connect
from healer.transform.workspace import head

log = logging.getLogger(__name__)
REPORTS = Path("data/agent_reports")
StartChat = Callable[[Toolbox], Conversation]


class AgentRunner:
    def __init__(
        self,
        env: Env,
        config: Config,
        model: str | None = None,
        start_chat: StartChat | None = None,
    ) -> None:
        self._env, self._config = env, config
        self._model = model or config.agent.model
        if self._model not in config.agent.prices_per_mtok:
            raise ValueError(f"add a price for {self._model} to settings.yaml first")
        self._start_chat = start_chat or self._real_chat
        # Bookkeeping only. The agent's tools get their own read-only connection.
        self._conn = connect(env)
        self._conn.autocommit = True

    def _real_chat(self, tools: Toolbox) -> Conversation:
        c = self._config.agent
        key = self._env.llm_api_key.get_secret_value()
        system = load_prompt("investigate")
        return start_conversation(c.provider, key, self._model, c.effort, system, tools.specs)

    def run_forever(self, stop: threading.Event) -> None:
        # Runs that were cut off by a restart are not repeated: they already cost money.
        self._conn.execute(
            "update ops.incidents set agent_status = 'failed' where agent_status = 'running'"
        )
        while not stop.is_set():
            if incidents := self.next_group():
                self.handle(incidents)
            else:
                stop.wait(self._config.agent.poll_s)

    def next_group(self) -> list[dict[str, Any]]:
        """All waiting incidents, once the first one is old enough for related ones to arrive."""
        # A late symptom of a problem the agent has already looked at needs no second run.
        self._conn.execute(
            """
            update ops.incidents as late set agent_status = 'skipped'
            where late.status = 'open' and late.agent_status = 'pending' and exists (
                select 1 from ops.incidents as handled
                where handled.id = any(late.related_incident_ids) and handled.status = 'open'
                  and handled.agent_status in ('done', 'failed', 'budget_exceeded'))
            """
        )
        with self._conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(
                """
                select id, check_name, object_ref, opened_at, first_check_result_id
                from ops.incidents
                where status = 'open' and agent_status = 'pending' and exists (
                    select 1 from ops.incidents
                    where status = 'open' and agent_status = 'pending'
                      and opened_at < clock_timestamp() - make_interval(secs => %s))
                order by id
                """,
                (self._config.agent.settle_s,),
            ).fetchall()

    def handle(self, incidents: list[dict[str, Any]]) -> None:
        run_id = uuid4()
        ids = [incident["id"] for incident in incidents]
        log.info("run %s for incidents %s", run_id, ids)
        self._set_agent_status(ids, "running")
        self._conn.execute(
            "insert into ops.agent_runs (run_id, incident_ids, started_at, status, prompt_version, "
            "model) values (%s, %s, clock_timestamp(), 'running', %s, %s)",
            (run_id, ids, PROMPT_VERSION, self._model),
        )
        budget = Budget(self._config.agent)
        folder = REPORTS / str(run_id)
        state: State = {}
        status, error = "done", ""
        try:
            with connect(self._env, "agent_ro") as read_only:
                tools = Toolbox(read_only, self._env.pipeline_workspace)
                agent = Agent(
                    env=self._env,
                    config=self._config,
                    run_id=run_id,
                    incidents=incidents,
                    context=incident_context(
                        self._conn, incidents, head(self._env.pipeline_workspace)
                    ),
                    chat=self._start_chat(tools),
                    tools=tools,
                    trace=Trace(self._conn, run_id, self._model, budget),
                    budget=budget,
                    folder=folder,
                )
                try:
                    agent.run()
                finally:
                    state = agent.state
            if "sandbox" in state and not state["sandbox"].passed:
                status = "fix_failed"
        except BudgetExceeded as exc:
            status, error = "budget_exceeded", str(exc)
        except BadPatch as exc:
            status, error = "fix_failed", str(exc)
        except Exception as exc:  # one failed run must not stop the service
            log.exception("agent run failed")
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        self._finish(run_id, ids, state, budget, status, error, folder)

    def _finish(
        self, run_id, ids: list[int], state: State, budget: Budget,
        status: str, error: str, folder: Path,
    ) -> None:  # fmt: skip
        diagnosis, sandbox = state.get("diagnosis"), state.get("sandbox")
        folder.mkdir(parents=True, exist_ok=True)
        report = folder / "report.md"
        text = render(
            "report.md.j2",
            run_id=run_id,
            status=status,
            error=error,
            action=state.get("action"),
            incident_ids=ids,
            budget=budget,
            d=diagnosis,
            sandbox=sandbox,
            diff=state.get("diff"),
        )
        report.write_text(text, encoding="utf-8", newline="\n")
        self._conn.execute(
            """
            update ops.agent_runs set finished_at = clock_timestamp(), status = %s, diagnosis = %s,
                action = %s, patch = %s, sandbox_result = %s, pr_ref = %s, tokens_in = %s,
                tokens_out = %s, cost_usd = %s, tool_calls = %s, diagnosed_at = %s,
                fix_ready_at = %s, report_path = %s
            where run_id = %s
            """,
            (
                status,
                Jsonb(diagnosis.model_dump(mode="json")) if diagnosis else None,
                state.get("action"),
                state.get("diff") or None,
                Jsonb(sandbox.model_dump(mode="json")) if sandbox else None,
                state.get("pr_ref"),
                budget.tokens_in,
                budget.tokens_out,
                budget.cost_usd,
                budget.tool_calls,
                state.get("diagnosed_at"),
                state.get("fix_ready_at"),
                report.as_posix(),
                run_id,
            ),
        )
        # A finished run with a rejected fix still counts as handled.
        self._set_agent_status(ids, "done" if status == "fix_failed" else status)
        log.info(
            "run %s: %s, action %s, $%.4f", run_id, status, state.get("action"), budget.cost_usd
        )

    def _set_agent_status(self, ids: list[int], status: str) -> None:
        self._conn.execute(
            "update ops.incidents set agent_status = %s where id = any(%s)", (status, ids)
        )
