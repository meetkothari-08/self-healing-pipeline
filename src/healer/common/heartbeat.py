"""Components record "I'm alive" in ops.component_heartbeats, with a few useful numbers."""

import logging
import time
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

UPSERT = """
insert into ops.component_heartbeats (component, last_beat_at, details)
values (%s, now(), %s)
on conflict (component) do update
set last_beat_at = excluded.last_beat_at, details = excluded.details
"""


class Heartbeat:
    """Call beat() as often as you like; it writes at most once per interval.

    A database outage must not stop the component, so failures are logged and retried
    at the next interval.
    """

    def __init__(
        self, component: str, connect: Callable[[], psycopg.Connection], interval_s: float
    ) -> None:
        self.component = component
        self._connect = connect
        self._interval_s = interval_s
        self._conn: psycopg.Connection | None = None
        self._next_at = 0.0

    def beat(self, details: dict[str, Any]) -> None:
        if time.monotonic() < self._next_at:
            return
        self._next_at = time.monotonic() + self._interval_s
        try:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            with self._conn.transaction():
                self._conn.execute(UPSERT, (self.component, Jsonb(details)))
        except psycopg.Error as exc:
            log.warning("heartbeat failed: %s", exc)
            if self._conn is not None:
                self._conn.close()
            self._conn = None
