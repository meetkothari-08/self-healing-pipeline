"""A small Server-Sent Events client with reconnect and resume.

SSE is plain text over one long HTTP response. Each event is a few "field: value" lines
followed by a blank line. The `id` of the last event we saw is sent back in the
Last-Event-ID header when we reconnect, and Wikimedia continues from that position.
"""

import logging
import random
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SSEEvent:
    data: str
    id: str | None


def parse_sse(lines: Iterable[str]) -> Iterator[SSEEvent]:
    data: list[str] = []
    event_id: str | None = None
    for line in lines:
        if line == "":  # a blank line ends the event
            if data:
                yield SSEEvent(data="\n".join(data), id=event_id)
            data = []
            continue
        if line.startswith(":"):  # comment, used as a keep-alive
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "data":
            data.append(value)
        elif field == "id":
            event_id = value
    # An event cut off by a dropped connection is not yielded; resume fetches it again.


def iter_lines(chunks: Iterable[str]) -> Iterator[str]:
    r"""Split text on \n or \r\n only.

    httpx's own iter_lines() also splits on characters such as U+2028, which can legally
    appear inside a JSON string, so it would cut an event in half.
    """
    pending: list[str] = []
    for chunk in chunks:
        *complete, rest = chunk.split("\n")
        for part in complete:
            yield ("".join(pending) + part).removesuffix("\r")
            pending = []
        pending.append(rest)


def backoff_delay(attempt: int, base_s: float, max_s: float) -> float:
    """Exponential backoff with jitter: 1s, 2s, 4s ... capped, then scaled by 50-100%.

    Jitter stops many clients that were dropped together from reconnecting together.
    """
    return min(max_s, base_s * 2 ** min(attempt, 30)) * random.uniform(0.5, 1.0)


class SSEClient:
    def __init__(
        self,
        http: httpx.Client,
        url: str,
        stop: threading.Event,
        backoff_base_s: float = 1,
        backoff_max_s: float = 60,
        on_retry: Callable[[], None] = lambda: None,
    ) -> None:
        self._http = http
        self._url = url
        self._stop = stop
        self._backoff_base_s = backoff_base_s
        self._backoff_max_s = backoff_max_s
        self._on_retry = on_retry
        self.last_event_id: str | None = None
        self.reconnects = 0

    def events(self) -> Iterator[SSEEvent]:
        """Yield events until stopped, reconnecting whenever the connection ends."""
        failures = 0
        while not self._stop.is_set():
            try:
                for event in self._read_one_connection():
                    failures = 0  # the connection works, so start backoff from scratch
                    yield event
                    # Only after the caller has handled it: a crash must not skip it.
                    self.last_event_id = event.id or self.last_event_id
                    if self._stop.is_set():
                        return
                log.info("stream ended by the server")
            except httpx.HTTPError as exc:
                log.warning("stream error: %s: %s", type(exc).__name__, exc)
            delay = backoff_delay(failures, self._backoff_base_s, self._backoff_max_s)
            failures += 1
            self.reconnects += 1
            self._on_retry()
            log.info("reconnecting in %.1fs", delay)
            self._stop.wait(delay)

    def _read_one_connection(self) -> Iterator[SSEEvent]:
        headers = {"Accept": "text/event-stream"}
        if self.last_event_id:
            headers["Last-Event-ID"] = self.last_event_id
        with self._http.stream("GET", self._url, headers=headers) as response:
            response.raise_for_status()
            log.info("connected (resuming: %s)", self.last_event_id is not None)
            yield from parse_sse(iter_lines(response.iter_text()))
