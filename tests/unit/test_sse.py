import threading

import httpx
import pytest

from healer.ingest.sse import SSEClient, SSEEvent, backoff_delay, iter_lines, parse_sse


def test_parses_events_and_ignores_comments():
    lines = [":ok", "", "event: message", "id: 1", 'data: {"a":1}', "", "data: x", "data: y", ""]
    assert list(parse_sse(lines)) == [SSEEvent('{"a":1}', "1"), SSEEvent("x\ny", "1")]


def test_event_cut_off_by_disconnect_is_not_yielded():
    assert list(parse_sse(["id: 1", 'data: {"a"'])) == []


def test_lines_split_across_chunks_and_unicode_separators_kept():
    chunks = ["da", "ta: a\u2028b\r", "\n\r\nnext\n"]
    assert list(iter_lines(chunks)) == ["data: a\u2028b", "", "next"]


def test_backoff_grows_and_is_capped():
    for attempt, ceiling in [(0, 1), (1, 2), (3, 8), (10, 60), (5000, 60)]:
        assert ceiling / 2 <= backoff_delay(attempt, 1, 60) <= ceiling


@pytest.mark.parametrize("problem", ["server_error", "timeout"])
def test_reconnects_and_resumes_from_last_event_id(problem):
    seen_headers = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers.get("last-event-id"))
        if len(seen_headers) == 1:
            return httpx.Response(200, text="id: 7\ndata: first\n\n")
        if len(seen_headers) == 2:
            if problem == "timeout":
                raise httpx.ReadTimeout("quiet")
            return httpx.Response(503)
        return httpx.Response(200, text="id: 8\ndata: second\n\n")

    stop = threading.Event()
    client = SSEClient(
        httpx.Client(transport=httpx.MockTransport(handler)), "http://test", stop, 0.001, 0.001
    )
    received = []
    for event in client.events():
        received.append(event.data)
        if len(received) == 2:
            stop.set()

    assert received == ["first", "second"]
    assert seen_headers == [None, "7", "7"]
    assert client.reconnects == 2
