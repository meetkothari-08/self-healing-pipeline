import json
import threading
from datetime import UTC, datetime, timedelta

from healer.ingest.recording import RecordingWriter
from healer.ingest.replay import replay_events

START = datetime(2026, 1, 1, tzinfo=UTC)


class Clock:
    """Time that only moves when somebody waits."""

    def __init__(self):
        self.time = START
        self.stopped = False

    def now(self):
        return self.time

    def wait(self, seconds):
        self.time += timedelta(seconds=seconds)

    def is_set(self):
        return self.stopped


def record(tmp_path, seconds):
    writer = RecordingWriter(tmp_path, 0)
    for i, second in enumerate(seconds):
        dt = datetime(2025, 6, 1, 0, 0, second, tzinfo=UTC).isoformat()
        writer.write(json.dumps({"meta": {"id": f"e{i}", "dt": dt}, "timestamp": 1}))
    writer.close()


def test_spacing_is_kept_and_divided_by_speed(tmp_path):
    record(tmp_path, [0, 4, 6, 59])
    clock = Clock()
    events = [
        json.loads(e.data)
        for e in replay_events(tmp_path, 2, max_gap_s=5, stop=clock, now=clock.now, loop=False)
    ]
    offsets = [e["timestamp"] - START.timestamp() for e in events]
    assert offsets == [0, 2, 3, 5]  # the 53 s silence is cut to 5 s, then halved
    assert events[1]["meta"]["dt"] == "2026-01-01T00:00:02.000Z"
    assert events[1]["_replay"]["original_id"] == "e1"


def test_looping_never_repeats_an_event_id(tmp_path):
    record(tmp_path, [0, 1])
    clock = Clock()
    stream = replay_events(tmp_path, 1, 5, clock, clock.now)
    ids = [json.loads(next(stream).data)["meta"]["id"] for _ in range(6)]
    assert len(set(ids)) == 6


def test_stops(tmp_path):
    record(tmp_path, [0, 1])
    stop = threading.Event()
    stop.set()
    assert list(replay_events(tmp_path, 1, 5, stop)) == []
