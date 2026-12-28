"""Budget and audit trail of one agent run."""

import logging
import time
from dataclasses import dataclass, field
from uuid import UUID

import psycopg

from healer.common.privacy import mask_ips
from healer.llm.client import Reply
from healer.llm.pricing import cost_usd
from healer.settings import AgentConfig

log = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    config: AgentConfig
    started: float = field(default_factory=time.monotonic)
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    fresh_tokens: int = 0
    cost_usd: float = 0.0

    def check(self) -> None:
        """Called before every LLM call, so a run can pass a limit by at most one call."""
        c = self.config
        elapsed = time.monotonic() - self.started
        for name, used, limit in [
            ("tokens", self.fresh_tokens, c.max_tokens),
            ("cost", self.cost_usd, c.max_cost_usd),
            ("seconds", elapsed, c.max_wall_s),
        ]:
            if used >= limit:
                raise BudgetExceeded(f"{name}: used {used:.4g} of {limit}")

    @property
    def tool_calls_left(self) -> int:
        return self.config.max_tool_calls - self.tool_calls


class Trace:
    """Writes every LLM and tool call to ops.agent_traces as it happens."""

    def __init__(self, conn: psycopg.Connection, run_id: UUID, model: str, budget: Budget) -> None:
        self._conn, self._run_id, self._model, self._budget = conn, run_id, model, budget
        self._step = 0

    def llm(self, name: str, sent: str, reply: Reply) -> None:
        usage, budget = reply.usage, self._budget
        cost = cost_usd(usage, self._model, budget.config)
        tokens_in = usage.input + usage.cache_read + usage.cache_write
        budget.tokens_in += tokens_in
        budget.tokens_out += usage.output
        budget.fresh_tokens += usage.fresh
        budget.cost_usd += cost
        calls = ", ".join(f"{call.name}({call.args})" for call in reply.tool_calls)
        output = "\n".join(part for part in (reply.text, calls) if part)
        self._write("llm", name, sent, output, tokens_in, usage.output, cost, reply.latency_ms)

    def tool(self, name: str, args: str, output: str, latency_ms: int) -> None:
        self._write("tool", name, args, output, 0, 0, 0, latency_ms)

    def _write(
        self, kind: str, name: str, sent: str, received: str,
        tokens_in: int, tokens_out: int, cost: float, latency_ms: int,
    ) -> None:  # fmt: skip
        self._step += 1
        log.info("step %d %s %s (%d ms)", self._step, kind, name, latency_ms)
        self._conn.execute(
            """
            insert into ops.agent_traces (run_id, step, kind, name, input_summary, output_summary,
                                          tokens_in, tokens_out, cost_usd, latency_ms)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (self._run_id, self._step, kind, name, _clean(sent), _clean(received),
             tokens_in, tokens_out, cost, latency_ms),
        )  # fmt: skip


def _clean(text: str) -> str:
    return mask_ips(text).replace("\x00", "")[:4000]
