"""Data faults. Each mutator takes one event and returns the events to publish instead.

They are pure functions: same input, same output, and the original event is never changed.
Whether an event is hit at all is decided separately, from the fault's `rate`.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

Event = dict[str, Any]
Params = dict[str, Any]


def schema_drift(event: Event, params: Params) -> list[Event]:
    """Rename a field, as if the source changed its schema."""
    old, new = params["field"], params["new_name"]
    if old not in event:
        return [event]
    return [{(new if key == old else key): value for key, value in event.items()}]


def type_change(event: Event, params: Params) -> list[Event]:
    """Send a unix timestamp as ISO-8601 text."""
    field = params["field"]
    value = event.get(field)
    if not isinstance(value, int):
        return [event]
    text = datetime.fromtimestamp(value, UTC).isoformat().replace("+00:00", "Z")
    return [{**event, field: text}]


def null_spike(event: Event, params: Params) -> list[Event]:
    """Keep the key but lose its value."""
    return [{**event, params["field"]: None}]


def duplicate_events(event: Event, params: Params) -> list[Event]:
    """Publish the same event twice."""
    return [event, event]


MUTATORS: dict[str, Callable[[Event, Params], list[Event]]] = {
    "schema_drift": schema_drift,
    "type_change": type_change,
    "null_spike": null_spike,
    "duplicate_events": duplicate_events,
}
