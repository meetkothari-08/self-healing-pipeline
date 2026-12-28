"""Gives every trial the same clean starting point.

Bad rows from one trial would otherwise still be in raw during the next, where the checks
and the agent would find them. So 30 minutes of recorded, clean events are kept in
chaos.baseline, and before each trial raw is replaced by a copy that ends "now".
"""

import json
from datetime import datetime
from pathlib import Path

import psycopg

from healer.ingest.events import Valid, classify
from healer.ingest.recording import read_recording, recording_files

ANALYTICS = [
    "stg_recentchange", "int_edits_enriched", "fct_edits_5min",
    "fct_edits_hourly", "fct_top_pages_hourly",
]  # fmt: skip


def load_baseline(conn: psycopg.Connection, recordings: Path, minutes: float) -> int:
    """Fill chaos.baseline with the first `minutes` of the longest recording."""
    longest = max(recording_files(recordings), key=lambda path: path.stat().st_size)
    events: list[tuple[datetime, dict]] = []
    for raw in read_recording(longest):
        result = classify(raw)
        if isinstance(result, Valid):
            at = datetime.fromisoformat(result.event["meta"]["dt"])
            events.append((at, result.event))
            if (at - events[0][0]).total_seconds() > minutes * 60:
                break
    end = events[-1][0]
    with conn.transaction():
        conn.execute("truncate chaos.baseline")
        with conn.cursor() as cur, cur.copy("copy chaos.baseline from stdin") as copy:
            for i, (at, event) in enumerate(events):
                copy.write_row((i, (end - at).total_seconds(), json.dumps(event)))
        conn.execute("analyze chaos.baseline")
    return len(events)


def restore_baseline(conn: psycopg.Connection) -> None:
    """Replace everything in raw with the baseline, shifted so its last event is now."""
    with conn.transaction():
        conn.execute("truncate raw.recentchange, raw.recentchange_rejects")
        conn.execute(
            """
            insert into raw.recentchange (kafka_topic, kafka_partition, kafka_offset, event_id,
                event_dt, wiki, type, payload, producer_mode, ingested_at, batch_id)
            select 'baseline', 0, position, payload->'meta'->>'id', at,
                payload->>'wiki', payload->>'type',
                payload || jsonb_build_object(
                    'timestamp', extract(epoch from at)::bigint,
                    'meta', payload->'meta' || jsonb_build_object('dt', at)),
                'replay', at, '00000000-0000-0000-0000-000000000000'
            from chaos.baseline,
                 lateral (select now() - make_interval(secs => seconds_before_end) as at) as t
            order by position
            """
        )
        for table in ANALYTICS:
            conn.execute(f"drop table if exists analytics.{table} cascade")
        conn.execute(
            """
            update ops.incidents
            set status = 'resolved_manual', resolved_at = clock_timestamp(),
                agent_status = case agent_status when 'pending' then 'skipped' else agent_status end
            where status = 'open'
            """
        )
    # Planner statistics still describe the old table, which makes the next queries slow.
    conn.execute("analyze raw.recentchange")
    conn.commit()
