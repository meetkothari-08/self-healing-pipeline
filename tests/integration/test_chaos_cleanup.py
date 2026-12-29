"""After the last trial nothing broken may stay in raw: dbt would keep failing on it."""

import pytest
from psycopg.types.json import Jsonb

from healer.chaos.runner import ChaosRunner
from healer.ingest.consumer import load_batch
from healer.settings import get_env
from helpers import FakeMessage

pytestmark = pytest.mark.integration


def test_clean_up_replaces_bad_events_with_the_baseline(db, sample_events):
    good, bad = sample_events[0], {**sample_events[1], "timestamp": "2026-12-28T00:00:00Z"}
    db.execute("truncate raw.recentchange, chaos.baseline")
    db.execute("insert into chaos.baseline values (0, 0, %s)", (Jsonb(good),))
    load_batch(db, [FakeMessage(bad, 0, 0, "cleanup-test")])
    db.commit()

    runner = object.__new__(ChaosRunner)  # without a workspace, which this doesn't use
    runner._env = get_env()
    runner.clean_up()

    rows = db.execute("select event_id, jsonb_typeof(payload->'timestamp') from raw.recentchange")
    assert rows.fetchall() == [(good["meta"]["id"], "number")]
    db.execute("truncate raw.recentchange, chaos.baseline")
    db.commit()
