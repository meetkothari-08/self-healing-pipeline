"""The scheduled jobs. Airflow runs each as a CLI command; `healer scheduler` runs them
in one small process when Airflow is not wanted."""

import logging
import shutil
import threading
import time

import psycopg

from healer.quality.checks import run_checks
from healer.quality.contract import load_contract
from healer.quality.dbt_results import dbt_check_results
from healer.quality.incidents import process_results
from healer.settings import Config, Env
from healer.storage.db import connect, pipeline_lock
from healer.transform.dbt_runner import ARTIFACTS, DbtRun, run_dbt

log = logging.getLogger(__name__)
KEEP_DBT_RUNS = 200


def dbt_build(
    env: Env, config: Config, run_ref: str | None = None, full_refresh: bool = False
) -> DbtRun:
    with connect(env) as conn, pipeline_lock(conn):
        run = run_dbt(env, env.pipeline_workspace / "dbt", full_refresh=full_refresh)
        opened = process_results(
            conn, dbt_check_results(run), config.checks, config.incidents, run_ref or run.run_id
        )
    log.info("dbt run %s ok=%s, new incidents: %s", run.run_id, run.ok, opened)
    return run


def quality_checks(env: Env, config: Config, run_ref: str | None = None) -> list[int]:
    with connect(env) as conn, pipeline_lock(conn):
        # The contract is read from the workspace, the version the pipeline is running.
        contract = load_contract(env.pipeline_workspace / "config" / "raw_contract.yaml")
        results = run_checks(conn, config.checks, contract)
        opened = process_results(conn, results, config.checks, config.incidents, run_ref)
    failed = sum(r.status == "fail" for r in results)
    log.info("%d checks, %d failed, new incidents: %s", len(results), failed, opened)
    return opened


def housekeeping(env: Env, config: Config) -> None:
    with connect(env) as conn, pipeline_lock(conn):
        days = config.retention.raw_days
        for table, column in [
            ("raw.recentchange", "ingested_at"),
            ("raw.recentchange_rejects", "rejected_at"),
            ("analytics.stg_recentchange", "ingested_at"),  # also holds user names
        ]:
            if conn.execute("select to_regclass(%s)", (table,)).fetchone()[0]:
                conn.execute(
                    f"delete from {table} where {column} < now() - make_interval(days => %s)",
                    (days,),
                )
        conn.commit()
        conn.autocommit = True  # VACUUM can't run inside a transaction
        conn.execute("vacuum analyze raw.recentchange")
        conn.autocommit = False
    with connect(env, "agent_sandbox") as conn:
        drop_old_sandboxes(conn, config.retention.sandbox_hours)
    for old in sorted(ARTIFACTS.glob("*"))[:-KEEP_DBT_RUNS]:
        shutil.rmtree(old, ignore_errors=True)


def drop_old_sandboxes(conn: psycopg.Connection, hours: float) -> None:
    """Sandbox names end in their creation time, e.g. sandbox_inc_ab12_1767225600."""
    names = conn.execute(
        "select nspname from pg_namespace where nspname ~ '^sandbox_.*_[0-9]{10}$'"
    ).fetchall()
    for (name,) in names:
        if time.time() - int(name.rsplit("_", 1)[1]) > hours * 3600:
            conn.execute(f'drop schema "{name}" cascade')
    conn.commit()


def run_scheduler(env: Env, config: Config, stop: threading.Event) -> None:
    """Run dbt and the checks on their schedules until stopped."""
    next_dbt = next_checks = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_dbt:
                next_dbt = time.monotonic() + config.schedule.dbt_min * 60
                dbt_build(env, config)
            if time.monotonic() >= next_checks:
                next_checks = time.monotonic() + config.schedule.checks_min * 60
                quality_checks(env, config)
        except Exception:
            log.exception("scheduled job failed; trying again at its next slot")
        stop.wait(1)
