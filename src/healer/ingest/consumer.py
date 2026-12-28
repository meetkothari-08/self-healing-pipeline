"""Loads Kafka messages into raw.recentchange in micro-batches.

Delivery is at-least-once: Kafka offsets are committed only after the database
transaction. If we crash in between, the same messages are read again and the unique
key on (topic, partition, offset) makes the second insert a no-op.
"""

import json
import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from confluent_kafka import Consumer, KafkaException, Message, TopicPartition

from healer.common.heartbeat import Heartbeat
from healer.settings import ConsumerConfig, KafkaConfig

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RawRow:
    topic: str
    partition: int
    offset: int
    event_id: str | None
    event_dt: datetime | None
    wiki: str | None
    type: str | None
    payload: str
    producer_mode: str


@dataclass(frozen=True)
class RejectedRow:
    partition: int
    offset: int
    error: str
    raw_value: str


@dataclass(frozen=True)
class LoadResult:
    inserted: int
    already_loaded: int
    rejected: int


# ---------- parsing ----------


def parse_message(message: Message) -> RawRow | RejectedRow:
    text = (message.value() or b"").decode("utf-8", "replace")
    try:
        event = json.loads(text)
        if not isinstance(event, dict):
            raise ValueError("payload is not a JSON object")
    except (ValueError, RecursionError) as exc:
        return RejectedRow(message.partition(), message.offset(), str(exc), text)

    meta = event.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    headers = dict(message.headers() or [])
    return RawRow(
        topic=message.topic(),
        partition=message.partition(),
        offset=message.offset(),
        event_id=_text_or_none(meta.get("id")),
        event_dt=_datetime_or_none(meta.get("dt")),
        wiki=_text_or_none(event.get("wiki")),
        type=_text_or_none(event.get("type")),
        payload=text,
        producer_mode=headers.get("producer_mode", b"live").decode(),
    )


def _text_or_none(value: Any) -> str | None:
    """Index columns are best effort: a wrong type becomes null, the payload keeps the truth."""
    return value if isinstance(value, str) and "\x00" not in value else None


def _datetime_or_none(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


# ---------- batching ----------


@dataclass
class Batch:
    max_rows: int
    max_seconds: float
    messages: list[Message] = field(default_factory=list)
    opened_at: float = 0.0

    def add(self, message: Message, now: float) -> None:
        if not self.messages:
            self.opened_at = now
        self.messages.append(message)

    def is_due(self, now: float) -> bool:
        if not self.messages:
            return False
        return len(self.messages) >= self.max_rows or now - self.opened_at >= self.max_seconds

    def next_offsets(self) -> list[TopicPartition]:
        """Kafka stores the offset to read NEXT, so commit the highest one seen plus one."""
        highest: dict[tuple[str, int], int] = {}
        for message in self.messages:
            key = (message.topic(), message.partition())
            highest[key] = max(highest.get(key, -1), message.offset())
        return [TopicPartition(t, p, offset + 1) for (t, p), offset in highest.items()]


# ---------- loading ----------

CREATE_STAGE = """
create temporary table if not exists stage (
  kafka_topic text, kafka_partition int, kafka_offset bigint, event_id text,
  event_dt timestamptz, wiki text, type text, payload jsonb, producer_mode text, batch_id uuid
) on commit delete rows
"""

COPY_STAGE = "copy stage from stdin"

# COPY is the fastest way in, but it can't skip conflicts. So COPY into a temporary
# table, then let INSERT ... ON CONFLICT ignore anything we loaded before.
INSERT_FROM_STAGE = """
insert into raw.recentchange (kafka_topic, kafka_partition, kafka_offset, event_id,
                              event_dt, wiki, type, payload, producer_mode, batch_id)
select * from stage order by kafka_partition, kafka_offset
on conflict (kafka_topic, kafka_partition, kafka_offset) do nothing
"""

# Rejects have no unique key, so check first to stay idempotent on re-reads.
INSERT_REJECT = """
insert into raw.recentchange_rejects (kafka_partition, kafka_offset, error, raw_value)
select %(partition)s, %(offset)s, %(error)s, %(raw_value)s
where not exists (
  select 1 from raw.recentchange_rejects
  where kafka_partition = %(partition)s and kafka_offset = %(offset)s
    and raw_value = %(raw_value)s
)
"""


def load_batch(conn: psycopg.Connection, messages: Sequence[Message]) -> LoadResult:
    """Write one batch in a single transaction."""
    parsed = [parse_message(message) for message in messages]
    rows = [item for item in parsed if isinstance(item, RawRow)]
    rejects = [item for item in parsed if isinstance(item, RejectedRow)]
    batch_id = uuid4()

    with conn.transaction():
        conn.execute(CREATE_STAGE)
        try:
            with conn.transaction():  # nested = savepoint, so a failure keeps the outer one
                inserted = _copy_and_insert(conn, rows, batch_id)
        except psycopg.DataError as exc:
            log.warning("batch has a row Postgres can't store (%s); loading one by one", exc)
            inserted, bad_rows = _insert_one_by_one(conn, rows, batch_id)
            rejects += bad_rows
        for reject in rejects:
            _insert_reject(conn, reject)

    return LoadResult(inserted, len(parsed) - inserted - len(rejects), len(rejects))


def _copy_and_insert(conn: psycopg.Connection, rows: Sequence[RawRow], batch_id: UUID) -> int:
    with conn.cursor() as cur:
        with cur.copy(COPY_STAGE) as copy:
            for r in rows:
                copy.write_row(
                    (r.topic, r.partition, r.offset, r.event_id, r.event_dt, r.wiki, r.type)
                    + (r.payload, r.producer_mode, batch_id)
                )
        cur.execute(INSERT_FROM_STAGE)
        inserted = cur.rowcount
        cur.execute("delete from stage")
        return inserted


def _insert_one_by_one(
    conn: psycopg.Connection, rows: Sequence[RawRow], batch_id: UUID
) -> tuple[int, list[RejectedRow]]:
    inserted, rejects = 0, []
    for row in rows:
        try:
            with conn.transaction():
                inserted += _copy_and_insert(conn, [row], batch_id)
        except psycopg.DataError as exc:
            rejects.append(RejectedRow(row.partition, row.offset, str(exc), row.payload))
    return inserted, rejects


def _insert_reject(conn: psycopg.Connection, reject: RejectedRow) -> None:
    clean = reject.raw_value.replace("\x00", "\ufffd")  # text columns can't hold NUL bytes
    conn.execute(
        INSERT_REJECT,
        {
            "partition": reject.partition,
            "offset": reject.offset,
            "error": reject.error,
            "raw_value": clean,
        },
    )


# ---------- main loop ----------


def make_kafka_consumer(bootstrap: str, config: KafkaConfig) -> Consumer:
    return Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": config.consumer_group,
            "session.timeout.ms": config.session_timeout_s * 1000,
            "enable.auto.commit": False,  # we commit ourselves, after the database does
            "auto.offset.reset": "earliest",
        }
    )


def consumer_lag(consumer: Consumer) -> int | None:
    """Messages waiting in Kafka that we have not read yet.

    Uses the positions the client already knows, so it costs no network request.
    """
    lag = 0
    for position in consumer.position(consumer.assignment()):
        _, end = consumer.get_watermark_offsets(position, cached=True)
        if position.offset < 0 or end < 0:  # nothing read from this partition yet
            return None
        lag += max(0, end - position.offset)
    return lag


def run_consumer(
    consumer: Consumer,
    conn: psycopg.Connection,
    topic: str,
    config: ConsumerConfig,
    heartbeat: Heartbeat,
    stop: threading.Event,
) -> None:
    """Poll, batch, load, commit.

    Database and Kafka errors are not caught: the process exits, Docker restarts it, and
    it continues from the last committed offset. That is simpler than recovering in place
    and uses the same path as a crash.
    """
    batch = Batch(config.batch_max_rows, config.batch_seconds)
    totals = {"inserted": 0, "already_loaded": 0, "rejected": 0}
    last_batch_at: str | None = None

    def flush() -> None:
        nonlocal batch, last_batch_at
        result = load_batch(conn, batch.messages)
        consumer.commit(offsets=batch.next_offsets(), asynchronous=False)
        for name in totals:
            totals[name] += getattr(result, name)
        last_batch_at = datetime.now().astimezone().isoformat()
        log.info("loaded batch: %s", result)
        batch = Batch(config.batch_max_rows, config.batch_seconds)

    consumer.subscribe([topic])
    try:
        while not stop.is_set():
            message = consumer.poll(0.5)
            if message is not None:
                if message.error():
                    raise KafkaException(message.error())
                batch.add(message, time.monotonic())
            if batch.is_due(time.monotonic()):
                flush()
            heartbeat.beat(
                {**totals, "last_batch_at": last_batch_at, "lag": consumer_lag(consumer)}
            )
        if batch.messages:
            flush()
    finally:
        consumer.close()
        log.info("stopped: %s", totals)
