"""Producer -> Kafka -> consumer -> Postgres, using the Kafka client's built-in mock broker."""

import json
import threading
from uuid import uuid4

import pytest
from confluent_kafka import Producer

from healer.ingest.consumer import make_kafka_consumer, run_consumer
from healer.ingest.producer import Counters, KafkaPublisher, make_kafka_producer, run_producer
from healer.ingest.sse import SSEEvent
from healer.settings import ConsumerConfig, get_config

pytestmark = pytest.mark.integration


class StopWhenLoaded:
    """Replaces the heartbeat: stops the consumer once it has seen enough rows."""

    def __init__(self, target: int, stop: threading.Event) -> None:
        self.target, self.stop = target, stop

    def beat(self, details):
        if details["inserted"] + details["already_loaded"] >= self.target:
            self.stop.set()


class CrashBeforeOffsetCommit:
    """A consumer that dies after the database commit but before the Kafka commit."""

    def __init__(self, consumer):
        self._consumer = consumer

    def __getattr__(self, name):
        return getattr(self._consumer, name)

    def commit(self, **_kwargs):
        raise RuntimeError("simulated crash")


@pytest.fixture
def broker():
    # The mock broker lives inside this client, so keep the client alive for the test.
    host = Producer({"bootstrap.servers": "unused", "test.mock.num.brokers": 1})
    (address,) = host.list_topics(timeout=10).brokers.values()
    yield f"{address.host}:{address.port}"


@pytest.mark.timeout(60)
def test_crash_between_commits_loses_and_duplicates_nothing(broker, db, sample_events):
    topic = f"test-{uuid4()}"
    kafka = get_config().kafka.model_copy(update={"topic": topic, "dlq_topic": f"{topic}-dlq"})
    batching = ConsumerConfig(batch_seconds=0.5, batch_max_rows=120)
    n = len(sample_events)

    counters = Counters()
    publisher = KafkaPublisher(make_kafka_producer(broker), kafka, counters, "live")
    events = [SSEEvent(json.dumps(e), None) for e in sample_events]
    run_producer(events, counters, publisher, None, None, 30)
    assert (counters.published, counters.delivery_failed) == (n, 0)

    def consume(wrap=lambda c: c):
        stop = threading.Event()
        consumer = wrap(make_kafka_consumer(broker, kafka))
        run_consumer(consumer, db, topic, batching, StopWhenLoaded(n, stop), stop)

    def loaded():
        row = db.execute(
            "select count(*), count(distinct event_id), count(distinct batch_id) "
            "from raw.recentchange where kafka_topic = %s",
            (topic,),
        ).fetchone()
        db.commit()
        return row

    try:
        with pytest.raises(RuntimeError, match="simulated crash"):
            consume(CrashBeforeOffsetCommit)
        rows_before_restart = loaded()[0]
        assert 0 < rows_before_restart < n  # first batch reached the database

        consume()
        rows, distinct_events, _ = loaded()
        assert (rows, distinct_events) == (n, n)
    finally:
        db.rollback()
        db.execute("delete from raw.recentchange where kafka_topic = %s", (topic,))
        db.commit()
