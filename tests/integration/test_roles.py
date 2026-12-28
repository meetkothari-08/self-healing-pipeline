"""The agent's safety limits must hold in the database itself, whatever the agent's code does."""

from uuid import uuid4

import psycopg
import pytest

from healer.settings import get_env
from healer.storage.db import connect

pytestmark = pytest.mark.integration


def is_denied(role: str, sql: str) -> bool:
    with connect(get_env(), role) as conn:
        # Read-only is only a default the session can switch off, so switch it off here
        # to prove that the grants alone are enough.
        conn.execute("set default_transaction_read_only = off")
        conn.commit()
        try:
            conn.execute(sql)
        except psycopg.errors.InsufficientPrivilege:
            return True
        finally:
            conn.rollback()
        return False


@pytest.mark.parametrize("table", ["raw.recentchange", "ops.incidents", "ops.check_results"])
def test_agent_ro_can_read(table):
    assert not is_denied("agent_ro", f"select * from {table} limit 1")


@pytest.mark.parametrize(
    "sql",
    [
        "insert into ops.component_heartbeats values ('x')",
        "update raw.recentchange set wiki = 'x'",
        "delete from raw.recentchange",
        "truncate raw.recentchange",
        "drop table ops.incidents",
        "create schema x",
        "create table public.x (a int)",
        "create temporary table x (a int)",
        "select * from chaos.injections",
        "select * from ops.agent_runs",
        "select value from guard.salt",
        "select guard.hash_user('x')",
        "select guard.create_sandbox_schema('sandbox_x')",
        "set role pipeline_writer",
    ],
)
def test_agent_ro_cannot(sql):
    assert is_denied("agent_ro", sql)


def test_agent_ro_can_read_tables_dbt_creates_later(db):
    schema = f"analytics_test_{uuid4().hex[:8]}"
    db.execute(f"create schema {schema}")
    db.execute(f"create table {schema}.t (a int)")
    db.commit()
    try:
        assert not is_denied("agent_ro", f"select * from {schema}.t")
    finally:
        db.execute(f"drop schema {schema} cascade")
        db.commit()


@pytest.mark.parametrize(
    "sql",
    [
        "create schema sandbox_direct",
        "delete from raw.recentchange",
        "create table analytics.x (a int)",
        "select * from ops.incidents",
        "select * from chaos.injections",
    ],
)
def test_agent_sandbox_cannot(sql):
    assert is_denied("agent_sandbox", sql)


def test_agent_sandbox_can_build_in_its_own_schema():
    with connect(get_env(), "agent_sandbox") as conn:
        conn.execute("select guard.create_sandbox_schema('sandbox_test')")
        conn.execute("create table sandbox_test.t as select * from raw.recentchange limit 0")
        conn.execute("drop schema sandbox_test cascade")
        conn.rollback()


@pytest.mark.parametrize("name", ["analytics2", "sandbox_", "sandbox_A", 'sandbox_x"; drop'])
def test_sandbox_schema_names_are_checked(name):
    with connect(get_env(), "agent_sandbox") as conn:
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("select guard.create_sandbox_schema(%s)", (name,))
