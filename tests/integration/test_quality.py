"""Checks and incidents against a real database, using events written by the test."""

import copy
from datetime import timedelta

import pytest

from healer.ingest.consumer import load_batch
from healer.quality.checks import CheckResult, run_checks
from healer.quality.contract import load_contract
from healer.quality.incidents import process_results
from healer.settings import load_config
from helpers import FakeMessage

pytestmark = pytest.mark.integration
CONFIG = load_config("eval")


@pytest.fixture
def clean(db):
    """An empty pipeline inside a transaction that is rolled back, so nothing is lost."""
    with db.transaction(force_rollback=True):
        db.execute("truncate raw.recentchange, ops.incidents, ops.incident_events cascade")
        db.execute("drop table if exists analytics.stg_recentchange, analytics.fct_edits_5min")
        yield db


def fill(db, events, minutes_ago):
    marker = f"fill-{minutes_ago}"
    load_batch(db, [FakeMessage(e, i, 0, marker) for i, e in enumerate(events)])
    db.execute(
        "update raw.recentchange set ingested_at = now() - %s where kafka_topic = %s",
        (timedelta(minutes=minutes_ago), marker),
    )


def failures(db):
    results = run_checks(db, CONFIG.checks, load_contract())
    assert not [r for r in results if r.status == "error"]
    return {(r.check_name, r.object_ref) for r in results if r.status == "fail"}


@pytest.fixture
def healthy(clean, sample_events):
    for minutes in range(3, 21, 2):
        fill(clean, sample_events, minutes)
    return clean


def test_normal_data_passes(healthy, sample_events):
    fill(healthy, sample_events, 1)
    assert failures(healthy) == set()


def test_stopped_producer_fails_volume_and_freshness(healthy):
    raw = "raw.recentchange"
    assert failures(healthy) == {("volume_band", raw), ("freshness", raw)}


def test_renamed_field_is_reported_as_missing_and_new_key(healthy, sample_events):
    events = copy.deepcopy(sample_events)
    for event in events:
        event["username"] = event.pop("user")
    fill(healthy, events, 1)
    prefix = "raw.recentchange.payload."
    assert failures(healthy) == {
        ("schema_contract", prefix + "user"),
        ("schema_contract", prefix + "username"),
    }


def test_changed_type_fails_but_null_does_not(healthy, sample_events):
    events = copy.deepcopy(sample_events)
    for event in events:
        event["timestamp"] = "2026-01-01T00:00:00Z"
        event["title"] = None
    fill(healthy, events, 1)
    assert failures(healthy) == {("schema_contract", "raw.recentchange.payload.timestamp")}


def result(status, obj="x"):
    return CheckResult(check_name="demo", object_ref=obj, status=status)


def process(db, *results):
    return process_results(db, results, CONFIG.checks, CONFIG.incidents)


def test_repeated_failures_share_one_incident_until_three_passes(clean):
    (incident,) = process(clean, result("fail"))
    assert process(clean, result("fail")) == []
    process(clean, result("pass"))
    process(clean, result("pass"))
    process(clean, result("fail"))  # flapping: the count of passes starts again
    query = "select status from ops.incidents where id = %s"
    for expected in ["open", "open", "resolved_auto"]:
        process(clean, result("pass"))
        assert clean.execute(query, (incident,)).fetchone() == (expected,)
    assert process(clean, result("fail")) != []  # a new problem gets a new incident
    events = clean.execute(
        "select count(*) from ops.incident_events where incident_id = %s", (incident,)
    ).fetchone()
    assert events == (3,)


def test_incidents_opened_together_are_related(clean):
    first, second = process(clean, result("fail", "a"), result("fail", "b"))
    rows = clean.execute("select id, related_incident_ids from ops.incidents order by id")
    assert rows.fetchall() == [(first, [second]), (second, [first])]
