"""Allows the agent to run one read-only query and nothing else.

This is the second line of defence. The first is the database role `agent_ro`, which has
no write access. The guard gives clearer errors and blocks functions that a plain SELECT
could misuse.
"""

import sqlglot
from sqlglot import exp

ROW_LIMIT = 200

BLOCKED_FUNCTIONS = {
    "dblink", "nextval", "setval", "set_config", "query_to_xml", "query_to_xml_and_xmlschema",
    "table_to_xml", "schema_to_xml", "database_to_xml", "cursor_to_xml", "txid_current",
}  # fmt: skip
BLOCKED_PREFIXES = ("pg_", "lo_", "dblink_", "guard")
WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter)


class UnsafeQuery(ValueError):
    pass


def guard_query(sql: str) -> str:
    """Return the query with a row limit around it, or raise UnsafeQuery."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.SqlglotError as exc:
        raise UnsafeQuery(f"could not parse the query: {exc}") from exc
    if len(statements) != 1:
        raise UnsafeQuery("send exactly one statement")
    query = statements[0]
    if not isinstance(query, exp.Query):
        raise UnsafeQuery("only SELECT and WITH queries are allowed")
    for node in query.walk():
        if isinstance(node, WRITES):  # e.g. WITH x AS (DELETE ... RETURNING *) SELECT ...
            raise UnsafeQuery("the query changes data")
        if isinstance(node, exp.Into | exp.Lock):
            raise UnsafeQuery("SELECT INTO and FOR UPDATE are not allowed")
        if isinstance(node, exp.Func):
            _check_function(node)
    return f"select * from ({query.sql(dialect='postgres')}) as q limit {ROW_LIMIT}"


def _check_function(node: exp.Func) -> None:
    name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
    parent = node.parent
    if isinstance(parent, exp.Dot) and parent.expression is node:  # schema.function(...)
        if parent.this.name.lower() in ("guard", "pg_catalog"):
            raise UnsafeQuery(f"schema {parent.this.name} is not allowed")
    if name in BLOCKED_FUNCTIONS or name.startswith(BLOCKED_PREFIXES):
        raise UnsafeQuery(f"function {name} is not allowed")
