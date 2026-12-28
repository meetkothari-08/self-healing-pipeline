import json
from typing import Any


class FakeMessage:
    """Stands in for confluent_kafka.Message, which can't be built in Python code."""

    def __init__(self, value: Any, offset: int, partition: int = 0, topic: str = "t") -> None:
        self._value = value if isinstance(value, bytes) else json.dumps(value).encode()
        self._offset, self._partition, self._topic = offset, partition, topic

    def value(self) -> bytes:
        return self._value

    def offset(self) -> int:
        return self._offset

    def partition(self) -> int:
        return self._partition

    def topic(self) -> str:
        return self._topic

    def headers(self) -> list[tuple[str, bytes]]:
        return [("producer_mode", b"live")]

    def error(self) -> None:
        return None
