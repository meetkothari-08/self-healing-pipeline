"""These tests empty tables, so they only ever use the separate `postgres-test` container
(port 5434), never the database of a running pipeline."""

import os

import pytest

os.environ["POSTGRES_HOST"] = os.environ.get("TEST_POSTGRES_HOST", "127.0.0.1")
os.environ["POSTGRES_PORT"] = os.environ.get("TEST_POSTGRES_PORT", "5434")

from healer.settings import get_env  # noqa: E402  (must read the variables set above)
from healer.storage.db import connect  # noqa: E402

get_env.cache_clear()


@pytest.fixture
def db():
    with connect(get_env()) as conn:
        yield conn
