from datetime import UTC, datetime

from healer.ingest.consumer import Batch, RawRow, RejectedRow, parse_message
from helpers import FakeMessage


def test_batch_is_due_by_size_or_age():
    batch = Batch(max_rows=2, max_seconds=30)
    assert not batch.is_due(now=1000)  # an empty batch is never due
    batch.add(FakeMessage({}, 0), now=1000)
    assert not batch.is_due(now=1029)
    assert batch.is_due(now=1030)
    batch.add(FakeMessage({}, 1), now=1001)
    assert batch.is_due(now=1001)


def test_commits_next_offset_per_partition():
    batch = Batch(10, 30)
    for partition, offset in [(0, 5), (1, 9), (0, 6)]:
        batch.add(FakeMessage({}, offset, partition), now=0)
    offsets = {(o.topic, o.partition, o.offset) for o in batch.next_offsets()}
    assert offsets == {("t", 0, 7), ("t", 1, 10)}


def test_extracts_index_columns():
    event = {"meta": {"id": "a", "dt": "2026-01-01T00:00:00.5Z"}, "wiki": "enwiki", "type": "edit"}
    row = parse_message(FakeMessage(event, 3))
    assert isinstance(row, RawRow)
    assert (row.event_id, row.wiki, row.type, row.offset) == ("a", "enwiki", "edit", 3)
    assert row.event_dt == datetime(2026, 1, 1, 0, 0, 0, 500_000, tzinfo=UTC)


def test_drifted_types_still_load_so_checks_can_see_them():
    row = parse_message(FakeMessage({"meta": "gone", "wiki": 5, "type": None}, 0))
    assert isinstance(row, RawRow)
    assert (row.event_id, row.event_dt, row.wiki, row.type) == (None, None, None, None)


def test_non_json_is_rejected():
    assert isinstance(parse_message(FakeMessage(b"\xff{", 0)), RejectedRow)
    assert isinstance(parse_message(FakeMessage(b"[1]", 0)), RejectedRow)
