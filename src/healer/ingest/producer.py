"""Reads Wikipedia events and publishes them to Kafka and/or a recording file."""

import json
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Any

from confluent_kafka import Producer

from healer.common.heartbeat import Heartbeat
from healer.ingest.events import Canary, Invalid, classify
from healer.ingest.recording import RecordingWriter
from healer.ingest.sse import SSEEvent
from healer.settings import KafkaConfig

log = logging.getLogger(__name__)

# The chaos harness plugs in here (chaos/active.py). A mutator returns the events to publish
# instead of the original: one changed event, several duplicates, or none.
Mutator = Callable[[dict[str, Any]], list[dict[str, Any]]]


def no_mutation(event: dict[str, Any]) -> list[dict[str, Any]]:
    return [event]


@dataclass
class Counters:
    received: int = 0
    published: int = 0
    canaries_dropped: int = 0
    dead_lettered: int = 0
    delivery_failed: int = 0


class KafkaPublisher:
    def __init__(
        self,
        producer: Producer,
        config: KafkaConfig,
        counters: Counters,
        mode: str,
        mutate: Mutator = no_mutation,
    ) -> None:
        self._producer = producer
        self._config = config
        self._counters = counters
        self._mode = mode
        self._mutate = mutate

    def publish(self, event: dict[str, Any]) -> None:
        for item in self._safely_mutate(event):
            wiki = item.get("wiki")
            self._send(
                self._config.topic,
                value=json.dumps(item, ensure_ascii=False, separators=(",", ":")),
                # Same key = same partition, which keeps each wiki's events in order.
                key=wiki if isinstance(wiki, str) else None,
                headers={"producer_mode": self._mode},
            )
            self._counters.published += 1

    def dead_letter(self, raw: str, reason: str) -> None:
        self._send(self._config.dlq_topic, value=raw, key=None, headers={"error": reason})
        self._counters.dead_lettered += 1

    def flush(self) -> None:
        unsent = self._producer.flush(30)
        if unsent:
            log.error("%d messages were still unsent at shutdown", unsent)

    def _safely_mutate(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            return self._mutate(event)
        except Exception:
            log.exception("mutator failed; publishing the original event")
            return [event]

    def _send(self, topic: str, value: str, key: str | None, headers: dict[str, str]) -> None:
        # A lone surrogate such as "\ud800" can't be encoded as UTF-8; replace it, don't crash.
        payload = value.encode("utf-8", "replace")
        while True:
            try:
                self._producer.produce(
                    topic, payload, key=key, headers=headers, on_delivery=self._on_delivery
                )
                break
            except BufferError:  # local queue is full: wait for the broker to catch up
                self._producer.poll(1)
        self._producer.poll(0)  # runs delivery callbacks

    def _on_delivery(self, error: Any, _message: Any) -> None:
        if error is not None:
            self._counters.delivery_failed += 1
            log.error("delivery failed: %s", error)


def make_kafka_producer(bootstrap: str) -> Producer:
    return Producer(
        {
            "bootstrap.servers": bootstrap,
            # The broker discards copies caused by the client's own network retries.
            "enable.idempotence": True,
            "linger.ms": 100,
            "compression.type": "lz4",
        }
    )


def run_producer(
    events: Iterable[SSEEvent],
    counters: Counters,
    publisher: KafkaPublisher | None,
    recorder: RecordingWriter | None,
    heartbeat: Heartbeat | None,
    metrics_interval_s: float,
    reconnects: Callable[[], int] = lambda: 0,
    max_seconds: float | None = None,
    is_paused: Callable[[], bool] = lambda: False,
) -> None:
    started = last_report = time.monotonic()
    received_at_last_report = 0
    try:
        for sse_event in events:
            while is_paused():  # like a hung producer: no events and no heartbeat either
                time.sleep(0.5)
            counters.received += 1
            handle_event(sse_event.data, counters, publisher, recorder)

            now = time.monotonic()
            if heartbeat:
                heartbeat.beat({**asdict(counters), "reconnects": reconnects()})
            if now - last_report >= metrics_interval_s:
                rate = (counters.received - received_at_last_report) / (now - last_report)
                log.info("%.1f events/s %s reconnects=%d", rate, asdict(counters), reconnects())
                last_report, received_at_last_report = now, counters.received
            if max_seconds is not None and now - started >= max_seconds:
                break
    finally:
        if recorder:
            recorder.close()
        if publisher:
            publisher.flush()
        log.info("stopped: %s reconnects=%d", asdict(counters), reconnects())


def handle_event(
    raw: str,
    counters: Counters,
    publisher: KafkaPublisher | None,
    recorder: RecordingWriter | None,
) -> None:
    result = classify(raw)
    if isinstance(result, Canary):
        counters.canaries_dropped += 1
        return
    if recorder:
        recorder.write(raw)
    if isinstance(result, Invalid):
        if publisher:
            publisher.dead_letter(raw, result.reason)
        return
    if publisher:
        publisher.publish(result.event)
