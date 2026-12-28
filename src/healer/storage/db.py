from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import psycopg

from healer.settings import Env

Role = Literal["pipeline_writer", "agent_ro", "agent_sandbox"]


def connect(env: Env, role: Role = "pipeline_writer") -> psycopg.Connection:
    password = getattr(env, f"{role}_password").get_secret_value()
    return psycopg.connect(
        host=env.postgres_host,
        port=env.postgres_port,
        dbname=env.postgres_db,
        user=role,
        password=password,
        connect_timeout=5,
        application_name=f"healer-{role}",
    )


# dbt runs, checks and benchmark resets must not overlap: a check that reads half-built
# tables would report problems that don't exist.
PIPELINE_LOCK = 4_200_001


@contextmanager
def pipeline_lock(conn: psycopg.Connection) -> Iterator[None]:
    conn.execute("select pg_advisory_lock(%s)", (PIPELINE_LOCK,))
    conn.commit()
    try:
        yield
    finally:
        conn.rollback()
        conn.execute("select pg_advisory_unlock(%s)", (PIPELINE_LOCK,))
        conn.commit()
