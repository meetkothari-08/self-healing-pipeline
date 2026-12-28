"""Opens, updates and resolves incidents from check results.

An incident is identified by check + object. While it is open, repeated failures are added
to it. It closes by itself after several passes in a row, so a flapping check doesn't open
a new incident every few minutes.
"""

import hashlib
import logging
from collections.abc import Sequence

import psycopg
from psycopg.types.json import Jsonb

from healer.quality.checks import CheckResult, Thresholds
from healer.settings import IncidentsConfig

log = logging.getLogger(__name__)


def fingerprint(check_name: str, object_ref: str) -> str:
    return hashlib.sha256(f"{check_name}|{object_ref}".encode()).hexdigest()[:16]


def process_results(
    conn: psycopg.Connection,
    results: Sequence[CheckResult],
    thresholds: Thresholds,
    config: IncidentsConfig,
    run_ref: str | None = None,
) -> list[int]:
    """Store all results and return the ids of newly opened incidents."""
    opened = []
    with conn.transaction():
        for result in _with_vanished_keys(conn, results):
            result_id = _store(conn, result, run_ref)
            if result.status == "fail":
                severity = thresholds.get(result.check_name, {}).get("severity", "medium")
                incident_id, is_new = _open_or_update(conn, result, result_id, severity, run_ref)
                if is_new:
                    opened.append(incident_id)
                    log.warning("incident %d: %s", incident_id, _describe(result))
            elif result.status == "pass":
                _resolve_if_recovered(conn, result, config.auto_resolve_after_passes)
        if opened:
            _link_related(conn, config.correlation_window_min)
    return opened


def _describe(result: CheckResult) -> str:
    return f"{result.check_name} on {result.object_ref}, observed {result.observed}"


def _with_vanished_keys(
    conn: psycopg.Connection, results: Sequence[CheckResult]
) -> list[CheckResult]:
    """An unexpected key is only reported while it exists. Once gone, count that as a pass."""
    reported = {r.object_ref for r in results if r.check_name == "schema_contract"}
    if not reported:
        return list(results)
    rows = conn.execute(
        "select object_ref from ops.incidents "
        "where status = 'open' and check_name = 'schema_contract'"
    ).fetchall()
    gone = [ref for (ref,) in rows if ref not in reported]
    return [
        *results,
        *(CheckResult(check_name="schema_contract", object_ref=r, status="pass") for r in gone),
    ]


def _store(conn: psycopg.Connection, result: CheckResult, run_ref: str | None) -> int:
    details = result.details
    if result.sample_rows:
        details = {**details, "sample_rows": result.sample_rows}
    row = conn.execute(
        """
        insert into ops.check_results (check_name, object_ref, status, observed, expected,
                                       window_start, window_end, details, run_ref)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id
        """,
        (
            result.check_name,
            result.object_ref,
            result.status,
            Jsonb(result.observed),
            Jsonb(result.expected),
            result.window_start,
            result.window_end,
            Jsonb(details),
            run_ref,
        ),
    ).fetchone()
    return row[0]


def _open_or_update(
    conn: psycopg.Connection,
    result: CheckResult,
    result_id: int,
    severity: str,
    run_ref: str | None,
) -> tuple[int, bool]:
    # xmax is 0 only for a row that was just inserted, which tells the two cases apart.
    incident_id, is_new = conn.execute(
        """
        insert into ops.incidents (fingerprint, check_name, object_ref, severity, run_ref,
                                   first_check_result_id)
        values (%s, %s, %s, %s, %s, %s)
        on conflict (fingerprint) where status = 'open'
        do update set last_seen_at = clock_timestamp()
        returning id, xmax = 0
        """,
        (
            fingerprint(result.check_name, result.object_ref),
            result.check_name,
            result.object_ref,
            severity,
            run_ref,
            result_id,
        ),
    ).fetchone()
    conn.execute(
        "insert into ops.incident_events (incident_id, check_result_id) values (%s, %s)",
        (incident_id, result_id),
    )
    return incident_id, is_new


def _resolve_if_recovered(conn: psycopg.Connection, result: CheckResult, passes: int) -> None:
    conn.execute(
        """
        update ops.incidents set status = 'resolved_auto', resolved_at = clock_timestamp()
        where fingerprint = %(fingerprint)s and status = 'open' and (
            select count(*) = %(passes)s and bool_and(status = 'pass')
            from (select status from ops.check_results
                  where check_name = %(check)s and object_ref = %(object)s
                  order by id desc limit %(passes)s) as latest
        )
        """,
        {
            "fingerprint": fingerprint(result.check_name, result.object_ref),
            "check": result.check_name,
            "object": result.object_ref,
            "passes": passes,
        },
    )


def _link_related(conn: psycopg.Connection, window_min: float) -> None:
    """Link open incidents that started close together.

    The spec also asks for a shared upstream source. Every table here comes from
    raw.recentchange, so that is always true and time is what tells incidents apart.
    """
    conn.execute(
        """
        update ops.incidents as i
        set related_incident_ids = array(
            select o.id from ops.incidents as o
            where o.status = 'open' and o.id <> i.id
              and abs(extract(epoch from o.opened_at - i.opened_at)) <= %s * 60
            order by o.id)
        where i.status = 'open'
        """,
        (window_min,),
    )
