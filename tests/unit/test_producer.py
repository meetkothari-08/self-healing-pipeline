import json

import pytest

from healer.ingest.producer import Counters, KafkaPublisher, run_producer
from healer.ingest.recording import RecordingWriter, read_recording, recording_files
from healer.ingest.sse import SSEEvent
from healer.settings import get_config


class FakeProducer:
    def __init__(self, full_times: int = 0) -> None:
        self.sent, self.full_times, self.flushed = [], full_times, False

    def produce(self, topic, value, key, headers, on_delivery):
        if self.full_times:
            self.full_times -= 1
            raise BufferError
        self.sent.append((topic, value, key, headers))

    def poll(self, _timeout):
        return 0

    def flush(self, _timeout):
        self.flushed = True
        return 0


GOOD = '{"meta":{"id":"1","domain":"x"},"wiki":"enwiki"}'
CANARY = '{"meta":{"id":"2","domain":"canary"}}'


def run(raws, tmp_path, producer, **kwargs):
    counters = Counters()
    publisher = KafkaPublisher(producer, get_config().kafka, counters, "live", **kwargs)
    recorder = RecordingWriter(tmp_path, 0)
    run_producer([SSEEvent(r, None) for r in raws], counters, publisher, recorder, None, 30)
    return counters


def test_routes_events(tmp_path):
    producer = FakeProducer()
    counters = run([GOOD, CANARY, "{oops"], tmp_path, producer)

    raw, dead = producer.sent
    assert raw[0] == "wiki.recentchange.raw" and raw[2] == "enwiki"
    assert json.loads(raw[1]) == json.loads(GOOD)
    assert dead[0] == "wiki.recentchange.dlq" and dead[3] == {"error": "not valid JSON"}
    assert (counters.received, counters.published, counters.canaries_dropped) == (3, 1, 1)
    assert producer.flushed
    (path,) = recording_files(tmp_path)
    assert list(read_recording(path)) == [GOOD, "{oops"]


def test_waits_when_local_queue_is_full(tmp_path):
    producer = FakeProducer(full_times=3)
    run([GOOD], tmp_path, producer)
    assert len(producer.sent) == 1


def test_unencodable_text_does_not_crash(tmp_path):
    producer = FakeProducer()
    run(['{"meta":{"id":"1"},"title":"\\ud800"}'], tmp_path, producer)
    assert json.loads(producer.sent[0][1])["title"] == "?"


@pytest.mark.parametrize("copies", [0, 2])
def test_mutator_controls_what_is_published(tmp_path, copies):
    producer = FakeProducer()
    run([GOOD], tmp_path, producer, mutate=lambda e: [e] * copies)
    assert len(producer.sent) == copies


def test_broken_mutator_publishes_the_original(tmp_path):
    producer = FakeProducer()
    run([GOOD], tmp_path, producer, mutate=lambda e: 1 / 0)
    assert len(producer.sent) == 1
