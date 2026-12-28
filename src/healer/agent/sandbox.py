"""Proves a fix on real data before anyone is asked to review it.

The patched dbt project is built in its own schema, twice: on the window that contains the
problem, and on a clean window from before it, to show that normal data still works.

Passing dbt's tests is not enough. A renamed title or an inverted bot filter breaks no dbt
test, and a filter that throws away the bad rows would make every test pass. So the rebuilt
tables are also compared with raw.
"""

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from healer.agent.schemas import SandboxResult
from healer.settings import Config, Env
from healer.storage.db import connect
from healer.transform.dbt_runner import run_dbt

log = logging.getLogger(__name__)
SANDBOX_ARTIFACTS = Path("data/sandbox_artifacts")


def verify_fix(
    env: Env, config: Config, tree: Path, run_id: UUID, opened_at: datetime, now: datetime
) -> SandboxResult:
    c = config.sandbox
    windows = {
        "faulty": (opened_at - timedelta(minutes=c.window_before_min), now),
        "clean": (
            opened_at - timedelta(minutes=c.clean_from_min),
            opened_at - timedelta(minutes=c.clean_to_min),
        ),
    }
    # The creation time at the end lets housekeeping find leftovers.
    schema = f"sandbox_inc_{run_id.hex[:12]}_{int(time.time())}"
    details: dict[str, Any] = {}
    with connect(env, "agent_sandbox") as conn:
        conn.autocommit = True
        conn.execute("select guard.create_sandbox_schema(%s)", (schema,))
        try:
            for name, (start, end) in windows.items():
                problems, details[name] = _build_and_compare(
                    env, config, conn, tree, schema, start, end
                )
                if problems:
                    reason = f"{name} window: " + "; ".join(problems)
                    return SandboxResult(passed=False, reason=reason, details=details)
        finally:
            conn.execute(f"drop schema {schema} cascade")
    return SandboxResult(passed=True, reason="both windows passed", details=details)


def _build_and_compare(
    env: Env,
    config: Config,
    conn: psycopg.Connection,
    tree: Path,
    schema: str,
    start: datetime,
    end: datetime,
) -> tuple[list[str], dict[str, Any]]:
    raw = _raw_facts(conn, start, end)
    details: dict[str, Any] = {"start": start.isoformat(), "end": end.isoformat(), "raw": raw}
    if raw["events"] < config.sandbox.min_rows:
        return [f"only {raw['events']} events to test on"], details

    run = run_dbt(
        env,
        tree / "dbt",
        artifacts_root=SANDBOX_ARTIFACTS,
        target="sandbox",
        sandbox_schema=schema,
        variables={"window_start": start.isoformat(), "window_end": end.isoformat()},
        full_refresh=True,
        timeout_s=120,
    )
    counts: dict[str, int] = {}
    for node in run.results:
        counts[node["status"]] = counts.get(node["status"], 0) + 1
    details["dbt"] = counts
    if not run.ok:
        messages = [
            f"{node['unique_id'].split('.')[2]}: {node['message']}"
            for node in run.results
            if node["status"] in ("error", "fail")
        ]
        return [f"dbt failed: {m[:600]}" for m in messages or [run.output[-1200:]]], details

    built = _built_facts(conn, schema, config.checks["null_rate"]["fields"])
    details["built"] = built
    return compare_with_raw(raw, built, config), details


def compare_with_raw(raw: dict[str, Any], built: dict[str, Any], config: Config) -> list[str]:
    problems = []
    if built["events"] < config.sandbox.min_row_retention * raw["events"]:
        problems.append(
            f"rows were lost: raw has {raw['events']} events, staging {built['events']}"
        )
    if built["mart_events"] < config.sandbox.min_row_retention * built["events"]:
        problems.append(f"rows were lost before the mart: {built['mart_events']} are left")
    max_null = config.checks["null_rate"]["floor"]
    for field, share in built["null_rates"].items():
        if share > max_null:
            problems.append(f"{field} is still null in {share:.1%} of rows")
    if raw["bot_pct"] is not None and abs(built["bot_pct"] - raw["bot_pct"]) > 1:
        problems.append(
            f"fct_edits_5min implies {built['bot_pct']:.1f}% bot events, "
            f"raw has {raw['bot_pct']:.1f}%"
        )
    return problems


def _raw_facts(conn: psycopg.Connection, start: datetime, end: datetime) -> dict[str, Any]:
    events, bot_pct = conn.execute(
        """
        select count(*), 100 * avg((payload->>'bot' = 'true')::int)::float
        from (select distinct on (event_id) payload from raw.recentchange
              where ingested_at >= %s and ingested_at < %s) as unique_events
        """,
        (start, end),
    ).fetchone()
    return {"events": events, "bot_pct": bot_pct}


def _built_facts(conn: psycopg.Connection, schema: str, fields: list[str]) -> dict[str, Any]:
    nulls = ", ".join(f"avg(({f} is null or {f} = '')::int)::float" for f in fields)
    events, *shares = conn.execute(
        f"select count(distinct event_id), {nulls} from {schema}.stg_recentchange"
    ).fetchone()
    mart_events, bot_pct = conn.execute(
        "select coalesce(sum(events), 0)::int, "
        "100 * (1 - sum(human_events) / nullif(sum(events), 0))::float "
        f"from {schema}.fct_edits_5min"
    ).fetchone()
    return {
        "events": events,
        "null_rates": dict(zip(fields, shares, strict=True)),
        "mart_events": mart_events,
        "bot_pct": bot_pct if bot_pct is not None else 0.0,
    }
