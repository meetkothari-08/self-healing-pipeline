import json

import pytest

from healer.common.privacy import mask_ips


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('"user":"81.2.69.142"', '"user":"192.0.2.1"'),
        ("User talk:81.2.69.142.", "User talk:192.0.2.1."),
        ("by 2A02:C7C:5D3E:1F00:9:8:7:6 today", "by 2001:db8::1 today"),
        ("2a02:c7c::6", "2001:db8::1"),
        ("at 12:34:56 on 1.2.3", "at 12:34:56 on 1.2.3"),
        ("2026-12-25T00:22:30.300Z", "2026-12-25T00:22:30.300Z"),
        ("999.1.1.1", "999.1.1.1"),
    ],
)
def test_mask_ips(text, expected):
    assert mask_ips(text) == expected


def test_fixture_contains_no_real_ips(sample_events):
    text = json.dumps(sample_events, ensure_ascii=False)
    assert mask_ips(text) == text
