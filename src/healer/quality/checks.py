"""Data quality checks. Each one reads the database and returns pass/fail results.

Thresholds come from the `checks` section of config/settings.yaml. A check that has too
little data to judge returns nothing, which is neither a pass nor a fail.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from statistics import median
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from healer.common.privacy import mask_ips
from healer.quality.contract import RawContract

log = logging.getLogger(__name__)
Thresholds = dict[str, dict[str, Any]]


class CheckResult(BaseModel):
    check_name: str
    object_ref: str
    status: Literal["pass", "fail", "error"]
    observed: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)
    window_start: datetime | None = None
    window_end: datetime | None = None
    sample_rows: list[str] = Field(default_factory=list, max_length=20)
    details: dict[str, Any] = Field(default_factory=dict)


def _query(conn: psycopg.Connection, sql: str, **params: Any) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def _status(ok: bool) -> Literal["pass", "fail"]:
    return "pass" if ok else "fail"


# ---------- volume and freshness ----------


def volume_band(conn: psycopg.Connection, all_t: Thresholds, _: RawContract) -> list[CheckResult]:
    """Compare the newest window's row count with the median of earlier windows."""
    t = all_t["volume_band"]
    rows = _query(
        conn,
        """
        select floor(extract(epoch from now() - ingested_at) / %(seconds)s)::int as age,
               count(*) as n
        from raw.recentchange
        where ingested_at > now() - make_interval(secs => %(seconds)s * (%(history)s + 1))
        group by 1
        """,
        seconds=t["window_min"] * 60,
        history=t["history_windows"],
    )
    counts = {row["age"]: row["n"] for row in rows}
    history = [n for age, n in counts.items() if age >= 1]
    if len(history) < t["min_history"]:
        return []
    typical = median(history)
    current = counts.get(0, 0)
    low, high = typical * t["low_ratio"], typical * t["high_ratio"]
    return [
        CheckResult(
            check_name="volume_band",
            object_ref="raw.recentchange",
            status=_status(low <= current <= high),
            observed={"rows": current, "window_min": t["window_min"]},
            expected={"min": round(low), "max": round(high), "typical": round(typical)},
        )
    ]


def freshness(conn: psycopg.Connection, all_t: Thresholds, _: RawContract) -> list[CheckResult]:
    (row,) = _query(
        conn,
        "select extract(epoch from now() - max(ingested_at))::float / 60 as age_min, "
        "max(ingested_at) as newest from raw.recentchange",
    )
    if row["age_min"] is None:
        return []
    limit = all_t["freshness"]["max_min"]
    return [
        CheckResult(
            check_name="freshness",
            object_ref="raw.recentchange",
            status=_status(row["age_min"] <= limit),
            observed={"minutes_since_last_row": round(row["age_min"], 2)},
            expected={"max_minutes": limit},
            window_end=row["newest"],
        )
    ]


# ---------- shape of the raw events ----------


def schema_contract(
    conn: psycopg.Connection, all_t: Thresholds, contract: RawContract
) -> list[CheckResult]:
    """Every required key must be present with its agreed type, and no new keys may appear."""
    t = all_t["schema_contract"]
    minutes = all_t["volume_band"]["window_min"]
    (total_row,) = _query(
        conn,
        "select count(*) as n, min(ingested_at) as first, max(ingested_at) as last "
        "from raw.recentchange where ingested_at > now() - make_interval(mins => %(m)s)",
        m=minutes,
    )
    total = total_row["n"]
    if total == 0:
        return []
    rows = _query(
        conn,
        """
        select key, jsonb_typeof(value) as type, count(*) as n
        from raw.recentchange, jsonb_each(payload)
        where ingested_at > now() - make_interval(mins => %(m)s)
        group by 1, 2
        """,
        m=minutes,
    )
    types: dict[str, dict[str, int]] = {}
    for row in rows:
        types.setdefault(row["key"], {})[row["type"]] = row["n"]

    known = set(contract.required) | set(contract.optional)
    new_keys = {
        key: round(sum(seen.values()) / total, 3)
        for key, seen in types.items()
        if key not in known and sum(seen.values()) / total > t["new_key_min_presence"]
    }
    window = {"window_start": total_row["first"], "window_end": total_row["last"]}

    results = []
    for key, expected_type in contract.required.items():
        seen = types.get(key, {})
        presence = sum(seen.values()) / total
        # A null value is the null_rate check's business, so judge the type without nulls.
        non_null = {name: n for name, n in seen.items() if name != "null"}
        dominant = max(non_null, key=non_null.__getitem__) if non_null else None
        ok = presence >= t["presence_min"] and dominant in (expected_type, None)
        results.append(
            CheckResult(
                check_name="schema_contract",
                object_ref=f"raw.recentchange.payload.{key}",
                status=_status(ok),
                observed={"presence": round(presence, 4), "types": seen},
                expected={"presence_min": t["presence_min"], "type": expected_type},
                details={} if ok else {"new_unexpected_keys": new_keys},
                sample_rows=[] if ok else _sample_payloads(conn, minutes),
                **window,
            )
        )
    for key, presence in new_keys.items():
        results.append(
            CheckResult(
                check_name="schema_contract",
                object_ref=f"raw.recentchange.payload.{key}",
                status="fail",
                observed={"presence": presence, "types": types[key]},
                expected={"known_key": True},
                details={"reason": "key is not in the contract"},
                **window,
            )
        )
    return results


def _sample_payloads(conn: psycopg.Connection, minutes: float) -> list[str]:
    """Three recent events without their longest fields, with IP addresses masked."""
    rows = _query(
        conn,
        """
        select (payload - array['parsedcomment', 'comment', 'title_url', 'notify_url', 'meta',
                                'log_params', '_replay'])::text as payload
        from raw.recentchange
        where ingested_at > now() - make_interval(mins => %(m)s)
        order by raw_id desc limit 3
        """,
        m=minutes,
    )
    return [mask_ips(row["payload"]) for row in rows]


def type_mix(
    conn: psycopg.Connection, all_t: Thresholds, contract: RawContract
) -> list[CheckResult]:
    """The shares of edit, new, log ... should not jump, and no unknown type may appear."""
    rows = _query(
        conn,
        """
        select coalesce(type, 'missing') as type,
               count(*) filter (where ingested_at > now() - make_interval(mins => %(m)s)) as now_n,
               count(*) filter (where ingested_at <= now() - make_interval(mins => %(m)s)) as old_n
        from raw.recentchange
        where ingested_at > now() - make_interval(mins => %(m)s * (%(history)s + 1))
        group by 1
        """,
        m=all_t["volume_band"]["window_min"],
        history=all_t["volume_band"]["history_windows"],
    )
    now_total, old_total = sum(r["now_n"] for r in rows), sum(r["old_n"] for r in rows)
    if not now_total or not old_total:
        return []
    now_share = {r["type"]: round(100 * r["now_n"] / now_total, 1) for r in rows if r["now_n"]}
    old_share = {r["type"]: round(100 * r["old_n"] / old_total, 1) for r in rows if r["old_n"]}
    moved = max(
        abs(now_share.get(x, 0) - old_share.get(x, 0)) for x in now_share.keys() | old_share.keys()
    )
    unknown = sorted(set(now_share) - set(contract.event_types))
    limit = all_t["type_mix"]["max_pp_change"]
    return [
        CheckResult(
            check_name="type_mix",
            object_ref="raw.recentchange.payload.type",
            status=_status(moved <= limit and not unknown),
            observed={"share_pct": now_share, "unknown_types": unknown},
            expected={"baseline_pct": old_share, "max_pp_change": limit},
        )
    ]


# ---------- transformed tables ----------


def null_rate(conn: psycopg.Connection, all_t: Thresholds, _: RawContract) -> list[CheckResult]:
    """Share of nulls in important staged columns, compared with earlier windows."""
    t = all_t["null_rate"]
    if not _table_exists(conn, "analytics.stg_recentchange"):
        return []
    # Column names come from our own config file, never from data.
    columns = ", ".join(
        f"avg(({field} is null or {field} = '')::int)::float as {field}" for field in t["fields"]
    )
    # Staging is refreshed every few minutes, so measure from its newest row, not from now().
    rows = _query(
        conn,
        f"""
        with newest as (select max(ingested_at) as at from analytics.stg_recentchange)
        select floor(extract(epoch from newest.at - ingested_at) / %(seconds)s)::int as age,
               min(ingested_at) as first, max(ingested_at) as last, {columns}
        from analytics.stg_recentchange, newest
        where ingested_at > newest.at - make_interval(secs => %(seconds)s * (%(history)s + 1))
        group by 1 order by 1
        """,
        seconds=all_t["volume_band"]["window_min"] * 60,
        history=all_t["volume_band"]["history_windows"],
    )
    if not rows or rows[0]["age"] != 0:
        return []
    current, history = rows[0], rows[1:]
    results = []
    for field in t["fields"]:
        baseline = median([row[field] for row in history]) if history else 0.0
        limit = max(t["floor"], t["multiplier"] * baseline)
        results.append(
            CheckResult(
                check_name="null_rate",
                object_ref=f"stg_recentchange.{field}",
                status=_status(current[field] <= limit),
                observed={"null_rate": round(current[field], 4)},
                expected={"max": round(limit, 4), "baseline": round(baseline, 4)},
                window_start=current["first"],
                window_end=current["last"],
            )
        )
    return results


def distribution_bot_share(
    conn: psycopg.Connection, all_t: Thresholds, _: RawContract
) -> list[CheckResult]:
    """Bot share in the 5-minute mart. Watching the mart also catches wrong SQL, not just data."""
    if not _table_exists(conn, "analytics.fct_edits_5min"):
        return []
    rows = _query(
        conn,
        """
        select bucket_start, sum(events)::int as events,
               100 * (1 - sum(human_events) / sum(events))::float as bot_pct
        from analytics.fct_edits_5min
        where bucket_start > (select max(bucket_start) from analytics.fct_edits_5min)
                             - interval '1 hour'
        group by 1 order by 1 desc
        """,
    )
    recent, older = rows[:2], rows[2:]
    recent_events = sum(row["events"] for row in recent)
    if recent_events < 200 or len(older) < 3:
        return []
    current = sum(row["bot_pct"] * row["events"] for row in recent) / recent_events
    baseline = median([row["bot_pct"] for row in older])
    limit = all_t["distribution_bot_share"]["max_pp_change"]
    return [
        CheckResult(
            check_name="distribution_bot_share",
            object_ref="fct_edits_5min.human_events",
            status=_status(abs(current - baseline) <= limit),
            observed={"bot_share_pct": round(current, 1)},
            expected={"baseline_pct": round(baseline, 1), "max_pp_change": limit},
            window_start=recent[-1]["bucket_start"],
        )
    ]


def _table_exists(conn: psycopg.Connection, name: str) -> bool:
    return _query(conn, "select to_regclass(%(name)s) is not null as ok", name=name)[0]["ok"]


CHECKS: list[Callable[[psycopg.Connection, Thresholds, RawContract], list[CheckResult]]] = [
    volume_band,
    freshness,
    schema_contract,
    type_mix,
    null_rate,
    distribution_bot_share,
]


def run_checks(
    conn: psycopg.Connection, thresholds: Thresholds, contract: RawContract
) -> list[CheckResult]:
    """Run every check. One that crashes is reported as an error and doesn't stop the others."""
    results: list[CheckResult] = []
    for check in CHECKS:
        try:
            with conn.transaction():
                results += check(conn, thresholds, contract)
        except psycopg.Error as exc:
            log.exception("check %s crashed", check.__name__)
            results.append(
                CheckResult(
                    check_name=check.__name__,
                    object_ref="check",
                    status="error",
                    details={"error": str(exc)},
                )
            )
    return results
