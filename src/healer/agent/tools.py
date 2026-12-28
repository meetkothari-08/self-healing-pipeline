"""The agent's investigation tools. All of them only read.

Each tool is a method with a Pydantic input model. Output is text, cut to a maximum length
to protect the token budget, and IP addresses are masked before the model sees anything.
"""

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from psycopg import sql as pgsql
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, ValidationError

from healer.agent.sql_guard import UnsafeQuery, guard_query
from healer.common.privacy import mask_ips
from healer.llm.client import ToolSpec
from healer.transform.dbt_runner import ARTIFACTS, latest_artifact
from healer.transform.workspace import git

MAX_OUTPUT_CHARS = 6000
LOG_DIR = Path("data/logs")
READABLE_DIRS = ("dbt", "config")


class ToolError(Exception):
    """A problem the model can react to, such as a wrong table name."""


# ---------- inputs ----------


class NoInput(BaseModel):
    pass


class IncidentInput(BaseModel):
    incident_id: int


class CheckHistoryInput(BaseModel):
    check_name: str
    object_ref: str
    hours: float = Field(default=2, gt=0, le=48)


class QueryInput(BaseModel):
    sql: str = Field(description="One PostgreSQL SELECT or WITH query")


class Window(BaseModel):
    start: datetime = Field(description="ISO 8601 with time zone")
    end: datetime = Field(description="ISO 8601 with time zone")


class ProfileInput(BaseModel):
    table: Literal["raw.recentchange", "analytics.stg_recentchange", "analytics.int_edits_enriched"]
    column: str = Field(description="A column, or for the raw table also a payload key")
    window_a: Window = Field(description="Before the problem")
    window_b: Window = Field(description="During the problem")


class SchemaDiffInput(BaseModel):
    window_a: Window = Field(description="Before the problem")
    window_b: Window = Field(description="During the problem")


class LineageInput(BaseModel):
    model: str = Field(description="A dbt model name, or recentchange for the raw source")


class ReadFileInput(BaseModel):
    path: str = Field(description="A file under dbt/ or config/, or a folder to list")


class RecentChangesInput(BaseModel):
    n: int = Field(default=5, ge=1, le=10)


class ShowCommitInput(BaseModel):
    hash: str = Field(pattern=r"^[0-9a-f]{7,40}$")


class ReadLogsInput(BaseModel):
    source: Literal["dbt", "airflow", "consumer", "producer"]
    pattern: str = Field(default="error|warn|fail", description="Case-insensitive regex")


class FinishInput(BaseModel):
    notes: str = Field(description="What you found, in a few sentences")


# ---------- tools ----------


class Toolbox:
    def __init__(self, conn: psycopg.Connection, workspace: Path) -> None:
        """`conn` must belong to agent_ro, the role that can't write."""
        self._conn = conn
        self._conn.autocommit = True
        self._workspace = workspace
        self._tools: dict[str, tuple[ToolSpec, Callable[[Any], str]]] = {}
        for name, description, model, run in [
            ("get_incident", "One incident with its failing check results.",
             IncidentInput, self.get_incident),
            ("list_related_incidents", "Incidents that opened around the same time.",
             IncidentInput, self.list_related_incidents),
            ("get_check_history", "Pass/fail timeline of one check on one object.",
             CheckHistoryInput, self.get_check_history),
            ("query_db", "Run a read-only query. Schemas: raw, analytics (dbt models), ops "
             "(check results and incidents). At most 200 rows and 5 seconds.",
             QueryInput, self.query_db),
            ("profile_column", "Compare a column between two time windows: null rate, distinct "
             "count, types and top values.", ProfileInput, self.profile_column),
            ("get_schema_diff", "Compare the keys and types of raw event payloads between two "
             "time windows. Shows missing, new and changed keys.",
             SchemaDiffInput, self.get_schema_diff),
            ("get_lineage", "What a dbt model reads from and what depends on it.",
             LineageInput, self.get_lineage),
            ("read_file", "Read pipeline code or config.", ReadFileInput, self.read_file),
            ("recent_changes", "Latest commits to the pipeline code. Most are harmless; use "
             "show_commit to judge one.", RecentChangesInput, self.recent_changes),
            ("show_commit", "The diff of one commit.", ShowCommitInput, self.show_commit),
            ("read_logs", "Matching log lines with context, newest last.",
             ReadLogsInput, self.read_logs),
            ("get_component_health", "Heartbeats of producer and consumer, and consumer lag.",
             NoInput, self.get_component_health),
            ("finish_investigation", "Call this when you can explain the problem.",
             FinishInput, lambda args: "ok"),
        ]:  # fmt: skip
            self._tools[name] = (ToolSpec(name, description, model), run)

    @property
    def specs(self) -> list[ToolSpec]:
        return [spec for spec, _ in self._tools.values()]

    def run(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Run a tool. Returns its output and whether it is an error message."""
        if name not in self._tools:
            return f"there is no tool called {name}", True
        spec, function = self._tools[name]
        try:
            output, failed = function(spec.input_model.model_validate(args)), False
        except (ToolError, UnsafeQuery, ValidationError, RuntimeError, psycopg.Error) as exc:
            output, failed = f"{type(exc).__name__}: {exc}", True
        output = mask_ips(output)
        if len(output) > MAX_OUTPUT_CHARS:
            output = output[:MAX_OUTPUT_CHARS] + "\n[output cut; ask for something narrower]"
        return output, failed

    def _rows(self, query: Any, params: Any = None) -> list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(query, params).fetchall()

    # incidents and checks

    def get_incident(self, args: IncidentInput) -> str:
        incidents = self._rows(
            "select id, check_name, object_ref, severity, status, opened_at, last_seen_at, "
            "related_incident_ids from ops.incidents where id = %s",
            (args.incident_id,),
        )
        if not incidents:
            raise ToolError(f"no incident {args.incident_id}")
        results = self._rows(
            """
            select r.created_at, r.observed, r.expected, r.details
            from ops.incident_events e join ops.check_results r on r.id = e.check_result_id
            where e.incident_id = %s order by r.id desc limit 3
            """,
            (args.incident_id,),
        )
        return as_json({"incident": incidents[0], "latest_failures": results})

    def list_related_incidents(self, args: IncidentInput) -> str:
        return table_text(
            self._rows(
                """
                select id, check_name, object_ref, severity, status, opened_at
                from ops.incidents
                where id = any(select unnest(related_incident_ids) from ops.incidents where id = %s)
                order by id
                """,
                (args.incident_id,),
            )
        )

    def get_check_history(self, args: CheckHistoryInput) -> str:
        return table_text(
            self._rows(
                """
                select created_at, status, observed from ops.check_results
                where check_name = %s and object_ref = %s
                  and created_at > now() - make_interval(secs => %s)
                order by id desc limit 200
                """,
                (args.check_name, args.object_ref, args.hours * 3600),
            )
        )

    # data

    def query_db(self, args: QueryInput) -> str:
        rows = self._rows(guard_query(args.sql))
        return f"{len(rows)} rows\n{table_text(rows)}"

    def profile_column(self, args: ProfileInput) -> str:
        schema, table = args.table.split(".")
        columns = {
            row["column_name"]
            for row in self._rows(
                "select column_name from information_schema.columns "
                "where table_schema = %s and table_name = %s",
                (schema, table),
            )
        }
        if args.column in columns:
            value = pgsql.SQL("to_jsonb({})").format(pgsql.Identifier(args.column))
        elif schema == "raw":
            value = pgsql.SQL("payload->{}").format(pgsql.Literal(args.column))
        else:
            raise ToolError(f"{args.table} has no column {args.column}. It has {sorted(columns)}")
        query = pgsql.SQL(
            """
            with sampled as (
                select {value} as v from {table}
                where ingested_at >= %(start)s and ingested_at < %(end)s limit 50000)
            select count(*) as rows,
                   count(*) filter (where v is null) as missing,
                   count(*) filter (where v = 'null' or v = '""') as null_or_empty,
                   count(distinct v) as distinct_values,
                   (select jsonb_object_agg(t, n) from (
                       select coalesce(jsonb_typeof(v), 'missing') as t, count(*) as n
                       from sampled group by 1) x) as types,
                   (select jsonb_agg(jsonb_build_array(left(v::text, 80), n)) from (
                       select v, count(*) as n from sampled group by 1
                       order by 2 desc limit 5) y) as top_values
            from sampled
            """
        ).format(value=value, table=pgsql.Identifier(schema, table))
        return as_json(
            {
                name: self._rows(query, {"start": window.start, "end": window.end})[0]
                for name, window in [("window_a", args.window_a), ("window_b", args.window_b)]
            }
        )

    def get_schema_diff(self, args: SchemaDiffInput) -> str:
        a, b = self._key_profile(args.window_a), self._key_profile(args.window_b)
        if not a or not b:
            raise ToolError(f"no rows in window {'a' if not a else 'b'}")
        lines = []
        for key in sorted(a.keys() | b.keys()):
            if key not in b:
                lines.append(f"MISSING in b: {key} (in a: {a[key]})")
            elif key not in a:
                lines.append(f"NEW in b: {key} {b[key]}")
            elif _differs(a[key], b[key]):
                lines.append(f"CHANGED: {key} a={a[key]} b={b[key]}")
        return "\n".join(lines) or f"no differences across {len(a)} keys"

    def _key_profile(self, window: Window) -> dict[str, dict[str, float]]:
        """For each key, the share of events that have it, split by type."""
        rows = self._rows(
            """
            with sampled as (select payload from raw.recentchange
                             where ingested_at >= %(start)s and ingested_at < %(end)s limit 5000)
            select key, jsonb_typeof(value) as type,
                   round(count(*)::numeric / (select count(*) from sampled), 3)::float as share
            from sampled, jsonb_each(payload)
            where key <> '_replay'  -- our own marker on replayed events, not part of the source
            group by 1, 2
            """,
            {"start": window.start, "end": window.end},
        )
        profile: dict[str, dict[str, float]] = {}
        for row in rows:
            profile.setdefault(row["key"], {})[row["type"]] = row["share"]
        return profile

    # code

    def get_lineage(self, args: LineageInput) -> str:
        path = latest_artifact("manifest.json", ARTIFACTS)
        if path is None:
            raise ToolError("no dbt run has finished yet")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        kinds = ("model", "seed", "source")
        ids = {
            uid.split(".")[-1]: uid for uid in manifest["parent_map"] if uid.split(".")[0] in kinds
        }
        if args.model not in ids:
            raise ToolError(f"unknown model. Known: {sorted(ids)}")

        def walk(edges: dict[str, list[str]]) -> list[str]:
            found: list[str] = []
            level = [ids[args.model]]
            for _ in range(3):
                level = [n for uid in level for n in edges.get(uid, []) if n.split(".")[0] in kinds]
                found += [n.split(".")[-1] for n in level]
            return list(dict.fromkeys(found))

        return as_json(
            {"upstream": walk(manifest["parent_map"]), "downstream": walk(manifest["child_map"])}
        )

    def read_file(self, args: ReadFileInput) -> str:
        path = safe_path(self._workspace, args.path)
        if path.is_dir():
            files = sorted(p for p in path.rglob("*") if p.is_file() and "target" not in p.parts)
            return "\n".join(p.relative_to(self._workspace).as_posix() for p in files)
        if not path.is_file():
            raise ToolError(f"{args.path} does not exist")
        return "\n".join(path.read_text(encoding="utf-8").splitlines()[:400])

    def recent_changes(self, args: RecentChangesInput) -> str:
        format_ = "--format=%n%h | %an | %aI | %s"
        return git(self._workspace, "log", f"-{args.n}", format_, "--name-only").strip()[:3000]

    def show_commit(self, args: ShowCommitInput) -> str:
        root = git(self._workspace, "rev-list", "--max-parents=0", "HEAD").strip()
        if root.startswith(args.hash):
            return "This is the first deployment of all files. Use read_file instead."
        text = git(self._workspace, "show", "--format=%h %aI %s", args.hash, "--", *READABLE_DIRS)
        return "\n".join(text.splitlines()[:300])

    # logs and health

    def read_logs(self, args: ReadLogsInput) -> str:
        if args.source == "dbt":
            path = latest_artifact("output.log", ARTIFACTS)
        elif args.source == "airflow":
            logs = sorted((LOG_DIR / "airflow").rglob("*.log"), key=lambda p: p.stat().st_mtime)
            path = logs[-1] if logs else None
        else:
            path = LOG_DIR / f"{args.source}.log"
        if path is None or not path.exists():
            raise ToolError(f"no {args.source} log found")
        try:
            pattern = re.compile(args.pattern, re.IGNORECASE)
        except re.error as exc:
            raise ToolError(f"bad pattern: {exc}") from exc
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]
        keep: set[int] = set()
        for i, line in enumerate(lines):
            if pattern.search(line[:500]):
                keep |= set(range(max(0, i - 2), min(len(lines), i + 4)))
        chosen = [lines[i][:400] for i in sorted(keep)][-150:]
        return "\n".join(chosen) or "no line matches. Last lines:\n" + "\n".join(lines[-10:])

    def get_component_health(self, _: NoInput) -> str:
        return as_json(
            self._rows(
                "select component, last_beat_at, details, "
                "round(extract(epoch from now() - last_beat_at))::int as seconds_since_beat "
                "from ops.component_heartbeats order by component"
            )
        )


# ---------- helpers ----------


def _differs(a: dict[str, float], b: dict[str, float]) -> bool:
    return any(abs(a.get(t, 0) - b.get(t, 0)) > 0.1 for t in a.keys() | b.keys())


def safe_path(workspace: Path, relative: str) -> Path:
    """Resolve a path and make sure it is inside dbt/ or config/, also after following '..'."""
    root = workspace.resolve()
    path = (root / relative).resolve()
    if not any(path.is_relative_to(root / folder) for folder in READABLE_DIRS):
        raise ToolError("only files under dbt/ and config/ can be read")
    return path


def as_json(value: Any) -> str:
    return json.dumps(value, default=str, indent=1, ensure_ascii=False)


def table_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "(no rows)"
    lines = [" | ".join(rows[0])]
    lines += [" | ".join(str(value)[:200] for value in row.values()) for row in rows]
    return "\n".join(lines)
