"""Database access shared by all pages."""

from typing import Any

import pandas as pd
import psycopg
import streamlit as st
from psycopg.rows import dict_row

from healer.common.privacy import mask_ips
from healer.settings import get_env
from healer.storage.db import connect


def query(sql: str, params: Any = None) -> pd.DataFrame:
    """Run one query in a read-only transaction. Text is masked again, as a last safeguard."""
    try:
        with connect(get_env()) as conn:
            conn.read_only = True
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                rows, columns = cur.fetchall(), [c.name for c in cur.description]
    except psycopg.OperationalError as exc:
        st.error("The database is not reachable. Start it with `make up-core`.")
        st.caption(str(exc))
        st.stop()
    except psycopg.errors.UndefinedTable:
        return pd.DataFrame()  # dbt has not run yet
    masked = [
        {key: mask_ips(value) if isinstance(value, str) else value for key, value in row.items()}
        for row in rows
    ]
    return pd.DataFrame(masked, columns=columns)


def ago(seconds: float | None) -> str:
    if seconds is None or pd.isna(seconds):
        return "never"
    seconds = int(seconds)
    if seconds < 120:
        return f"{seconds} s ago"
    if seconds < 7200:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h ago"
