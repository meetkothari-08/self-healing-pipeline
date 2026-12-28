"""Re-publishes recorded events as if they were happening now.

Each event keeps its distance to the previous one (divided by the speed). Its times are
moved to the present, and it gets a new id: the recording is played in a loop, and
repeating the original ids would look exactly like the duplicate_events fault.
"""

import json
import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

from healer.ingest.events import Valid, classify
from healer.ingest.recording import read_recording, recording_files, utc_now
from healer.ingest.sse import SSEEvent


def replay_events(
    path: Path,
    speed: float,
    max_gap_s: float,
    stop: threading.Event,
    now: Callable[[], datetime] = utc_now,
    loop: bool = True,
) -> Iterator[SSEEvent]:
    files = recording_files(path)
    if not files:
        raise FileNotFoundError(f"no recordings under {path}; run `make record` first")

    run_id = uuid.uuid4()
    due = now()
    previous: datetime | None = None
    for round_number in count():
        for file in files:
            for raw in read_recording(file):
                if stop.is_set():
                    return
                result = classify(raw)
                if not isinstance(result, Valid):
                    yield SSEEvent(raw, None)
                    continue
                event = result.event
                recorded_at = datetime.fromisoformat(event["meta"]["dt"])
                if previous is not None:
                    gap = (recorded_at - previous).total_seconds()
                    due += timedelta(seconds=min(max(gap, 0), max_gap_s) / speed)
                previous = recorded_at

                wait = (due - now()).total_seconds()
                if wait > 0:
                    stop.wait(wait)
                elif wait < -5:  # we were paused; continue from now instead of rushing
                    due = now()
                yield SSEEvent(json.dumps(retime(event, due, f"{run_id}/{round_number}")), None)
        if not loop:
            return


def retime(event: dict, at: datetime, namespace: str) -> dict:
    meta = event["meta"]
    return {
        **event,
        "meta": {
            **meta,
            "id": str(uuid.uuid5(uuid.NAMESPACE_OID, f"{namespace}/{meta['id']}")),
            "dt": at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        },
        "timestamp": int(at.timestamp()),
        "_replay": {"original_dt": meta["dt"], "original_id": meta["id"]},
    }
