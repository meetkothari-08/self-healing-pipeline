from uuid import uuid4

import pytest

from healer.common.heartbeat import Heartbeat
from healer.ingest.consumer import LoadResult, load_batch
from healer.settings import get_env
from healer.storage.db import connect
from helpers import FakeMessage

pytestmark = pytest.mark.integration


@pytest.fixture
def topic(db):
    """A unique topic name, so tests never mix with real rows, removed afterwards."""
    name = f"test-{uuid4()}"
    yield name
    db.rollback()
    db.execute("delete from raw.recentchange where kafka_topic = %s", (name,))
    db.execute("delete from raw.recentchange_rejects where raw_value like %s", (f"%{name}%",))
    db.commit()


def count(db, topic):
    row = db.execute(
        "select count(*), count(distinct event_id) from raw.recentchange where kafka_topic = %s",
        (topic,),
    ).fetchone()
    db.commit()
    return row


def test_rereading_the_same_offsets_adds_nothing(db, topic, sample_events):
    messages = [FakeMessage(e, i, i % 3, topic) for i, e in enumerate(sample_events)]
    n = len(messages)
    assert load_batch(db, messages) == LoadResult(n, 0, 0)
    assert load_batch(db, messages) == LoadResult(0, n, 0)
    assert count(db, topic)[0] == n


def test_event_published_twice_is_kept_twice(db, topic, sample_events):
    event = sample_events[0]
    load_batch(db, [FakeMessage(event, 0, 0, topic), FakeMessage(event, 1, 0, topic)])
    assert count(db, topic) == (2, 1)


def test_bad_rows_are_rejected_without_losing_the_batch(db, topic):
    messages = [
        FakeMessage({"meta": {"id": "a"}}, 0, 0, topic),
        FakeMessage({"meta": {"id": "b"}, "title": f"nul \x00 {topic}"}, 1, 0, topic),
        FakeMessage(f"not json {topic}".encode(), 2, 0, topic),
        FakeMessage({"meta": {"id": "c"}}, 3, 0, topic),
    ]
    assert load_batch(db, messages) == LoadResult(2, 0, 2)
    load_batch(db, messages)  # re-reading must not add rejects either
    rejects = db.execute(
        "select kafka_offset from raw.recentchange_rejects where raw_value like %s order by 1",
        (f"%{topic}%",),
    ).fetchall()
    assert rejects == [(1,), (2,)]
    assert count(db, topic)[0] == 2


def test_heartbeat_updates_one_row(db):
    name = f"test-{uuid4()}"
    heartbeat = Heartbeat(name, lambda: connect(get_env()), interval_s=0)
    heartbeat.beat({"n": 1})
    heartbeat.beat({"n": 2})
    query = "select details from ops.component_heartbeats where component = %s"
    assert db.execute(query, (name,)).fetchall() == [({"n": 2},)]
    db.execute("delete from ops.component_heartbeats where component = %s", (name,))
    db.commit()
