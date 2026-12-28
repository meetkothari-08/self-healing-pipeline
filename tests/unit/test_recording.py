from datetime import UTC, datetime

from healer.ingest.recording import RecordingWriter, read_recording, recording_files


def test_new_file_each_hour_and_round_trip(tmp_path):
    clock = [datetime(2026, 1, 1, 23, 59, tzinfo=UTC)]
    writer = RecordingWriter(tmp_path, 10, now=lambda: clock[0])
    writer.write('{"title":"日本\u2028語"}')
    clock[0] = datetime(2026, 1, 2, 0, 1, tzinfo=UTC)
    writer.write("two")
    writer.close()

    files = recording_files(tmp_path)
    assert [f.relative_to(tmp_path).as_posix() for f in files] == [
        "2026-01-01/23.jsonl.gz",
        "2026-01-02/00.jsonl.gz",
    ]
    assert [list(read_recording(f)) for f in files] == [['{"title":"日本\u2028語"}'], ["two"]]


def test_restart_in_same_hour_starts_a_new_file_that_sorts_after(tmp_path):
    now = datetime(2026, 1, 1, 14, tzinfo=UTC)
    for text in ("a", "b", "c"):
        writer = RecordingWriter(tmp_path, 10, now=lambda: now)
        writer.write(text)
        writer.close()
    files = recording_files(tmp_path)
    assert [f.name for f in files] == ["14.jsonl.gz", "14_01.jsonl.gz", "14_02.jsonl.gz"]
    assert [next(read_recording(f)) for f in files] == ["a", "b", "c"]


def test_flushed_events_survive_a_killed_process(tmp_path):
    writer = RecordingWriter(tmp_path, flush_interval_s=0)
    writer.write("one")
    writer.write("two")
    (path,) = recording_files(tmp_path)
    assert list(read_recording(path)) == ["one", "two"]  # file was never closed
    writer.close()
