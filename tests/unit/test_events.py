import json

import pytest

from healer.ingest.events import Canary, Invalid, Valid, classify


def test_every_real_event_is_valid(sample_events):
    assert len(sample_events) >= 200
    assert all(isinstance(classify(json.dumps(e)), Valid) for e in sample_events)


def test_canary_is_recognised():
    assert classify('{"meta": {"id": "x", "domain": "canary"}}') == Canary()


@pytest.mark.parametrize(
    "raw", ["{oops", "[1]", "null", "{}", '{"meta": null}', '{"meta": {"id": ""}}', "[" * 100_000]
)
def test_unusable_events_are_invalid(raw):
    assert isinstance(classify(raw), Invalid)
