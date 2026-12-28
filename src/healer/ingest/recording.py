"""Save raw events to data/recordings/<date>/<hour>.jsonl.gz (UTC) and read them back."""

import gzip
import logging
import time
import zlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


class RecordingWriter:
    def __init__(
        self, root: Path, flush_interval_s: float, now: Callable[[], datetime] = utc_now
    ) -> None:
        self._root = root
        self._flush_interval_s = flush_interval_s
        self._now = now
        self._hour: datetime | None = None
        self._file: gzip.GzipFile | None = None
        self._last_flush = 0.0
        self.lines = 0

    def write(self, raw: str) -> None:
        hour = self._now().replace(minute=0, second=0, microsecond=0)
        if self._file is None or hour != self._hour:
            self.close()
            self._file = gzip.open(self._new_path(hour), "xb")
            self._hour = hour
        # One event per line. Valid JSON has no raw newlines, so this only alters broken input.
        self._file.write(raw.replace("\n", " ").encode("utf-8", "replace") + b"\n")
        self.lines += 1
        if time.monotonic() - self._last_flush >= self._flush_interval_s:
            self._file.flush()
            self._last_flush = time.monotonic()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _new_path(self, hour: datetime) -> Path:
        """<hour>.jsonl.gz, or <hour>_01.jsonl.gz and so on after a restart in the same hour.

        We never append to an existing file: if a killed process left it cut off,
        everything appended after the cut would be unreadable.
        """
        folder = self._root / hour.strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{hour:%H}.jsonl.gz"
        restart = 0
        while path.exists():
            restart += 1
            path = folder / f"{hour:%H}_{restart:02d}.jsonl.gz"
        return path


def recording_files(root: Path) -> list[Path]:
    """All recordings in the order they were made (names sort by time)."""
    return sorted(root.glob("*/*.jsonl.gz"))


def read_recording(path: Path) -> Iterator[str]:
    """Yield raw event lines, keeping what is readable if the file was cut off."""
    try:
        with gzip.open(path, "rb") as file:
            for line in file:
                if line.endswith(b"\n"):
                    yield line[:-1].decode("utf-8")
    except (EOFError, zlib.error):
        log.warning("%s was cut off; using the readable part", path)
