"""Light validation of incoming events. Anything stricter is the quality checks' job:
if ingestion rejected odd-looking data, the checks would never see the problem."""

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Valid:
    event: dict[str, Any]


@dataclass(frozen=True)
class Canary:
    """Artificial test event that Wikimedia sends to monitor its own stream."""


@dataclass(frozen=True)
class Invalid:
    reason: str


def classify(raw: str) -> Valid | Canary | Invalid:
    try:
        event = json.loads(raw)
    except (ValueError, RecursionError):
        return Invalid("not valid JSON")
    if not isinstance(event, dict):
        return Invalid("not a JSON object")
    meta = event.get("meta")
    if not isinstance(meta, dict) or not meta.get("id"):
        return Invalid("missing meta.id")
    if meta.get("domain") == "canary":
        return Canary()
    return Valid(event)
