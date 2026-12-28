"""Connects the producer to the faults that are active right now."""

import logging
import random
import time
from collections.abc import Callable
from typing import Any

import psycopg

from healer.chaos.mutators import MUTATORS

log = logging.getLogger(__name__)


class ActiveFaults:
    """Reads active injections every few seconds. With none, events pass through unchanged."""

    def __init__(self, connect: Callable[[], psycopg.Connection], refresh_s: float) -> None:
        self._connect = connect
        self._refresh_s = refresh_s
        self._conn: psycopg.Connection | None = None
        self._next_refresh = 0.0
        self._faults: list[tuple[str, dict[str, Any]]] = []

    def is_paused(self) -> bool:
        self._refresh()
        return any(fault == "volume_drop" for fault, _ in self._faults)

    def mutate(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        self._refresh()
        events = [event]
        for fault, params in self._faults:
            if fault in MUTATORS and random.random() < params.get("rate", 1.0):
                events = [out for item in events for out in MUTATORS[fault](item, params)]
        return events

    def _refresh(self) -> None:
        if time.monotonic() < self._next_refresh:
            return
        self._next_refresh = time.monotonic() + self._refresh_s
        try:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
                self._conn.autocommit = True
            self._faults = self._conn.execute(
                "select fault, params from chaos.injections where status = 'active'"
            ).fetchall()
        except psycopg.Error as exc:
            log.warning("could not refresh producer settings: %s", exc)
            if self._conn is not None:
                self._conn.close()
            self._conn = None
