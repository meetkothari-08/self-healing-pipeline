"""Scores each trial against the ground truth that was recorded before its fault."""

import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel

FIX_FILES = {
    "schema_drift": "stg_recentchange",
    "type_change": "stg_recentchange",
    "duplicate_events": "stg_recentchange",
}


class TrialScore(BaseModel):
    """None means "does not apply", e.g. a diagnosis score when no agent was running."""

    trial_id: UUID
    seq: int
    fault: str
    params: dict[str, Any]
    expected_root_cause: str | None
    run_id: UUID | None = None
    run_status: str | None = None
    diagnosed_as: str | None = None
    detected: bool | None = None
    detected_by: list[str] = []
    false_alarm: bool | None = None
    diagnosis_correct: bool | None = None
    diagnosis_precise: bool | None = None
    action_correct: bool | None = None
    fix_success: bool | None = None
    ttd_s: int | None = None
    ttdx_s: int | None = None
    ttf_s: int | None = None
    cost_usd: float | None = None
    notes: str = ""


def score_trial(
    trial: dict[str, Any],
    incidents: list[dict[str, Any]],
    run: dict[str, Any] | None,
    detection_timeout_s: float,
    agent_used: bool,
) -> TrialScore:
    score = TrialScore(
        trial_id=trial["trial_id"],
        seq=trial["seq"],
        fault=trial["fault"],
        params=trial["params"],
        expected_root_cause=trial["expected_root_cause"],
    )
    if run:
        score.run_id, score.run_status = run["run_id"], run["status"]
        score.diagnosed_as = (run["diagnosis"] or {}).get("root_cause")
        score.cost_usd = float(run["cost_usd"] or 0)

    if trial["fault"] == "none":
        score.false_alarm = bool(incidents)
        if incidents:
            score.notes = "false alarm from " + ", ".join(_names(incidents))
        return score

    deadline = trial["start_at"] + timedelta(seconds=detection_timeout_s)
    relevant = [
        i
        for i in incidents
        if i["check_name"] in trial["expected_checks"] and i["opened_at"] <= deadline
    ]
    score.detected = bool(relevant)
    score.detected_by = _names(relevant)
    first = min((i["opened_at"] for i in relevant), default=None)
    if first:
        score.ttd_s = _seconds(trial["start_at"], first)
    if agent_used:
        _score_agent(score, trial, run, first)
    score.notes = _explain(score, agent_used)
    return score


def _score_agent(
    score: TrialScore, trial: dict[str, Any], run: dict[str, Any] | None, first: datetime | None
) -> None:
    diagnosis = (run or {}).get("diagnosis") or {}
    score.diagnosis_correct = score.diagnosed_as == trial["expected_root_cause"]
    score.diagnosis_precise = score.diagnosis_correct and names_an_expected_object(
        diagnosis.get("affected_objects", []), trial["expected_objects"]
    )
    action = (run or {}).get("action")
    score.action_correct = score.diagnosis_correct and action == trial["expected_action"]
    if trial["expected_action"] == "code_fix":
        score.fix_success = bool(
            score.diagnosis_correct
            and run
            and run["pr_ref"]
            and (run["sandbox_result"] or {}).get("passed")
            and touches_only(run["patch"] or "", expected_file(trial))
        )
    if run and first:
        if run["diagnosed_at"]:
            score.ttdx_s = _seconds(first, run["diagnosed_at"])
        if run["fix_ready_at"]:
            score.ttf_s = _seconds(first, run["fix_ready_at"])


def names_an_expected_object(named: list[str], expected: list[str]) -> bool:
    """'raw.recentchange.payload.user' names 'user'; 'users_table' does not."""
    words = {word for item in named for word in re.split(r"[^A-Za-z0-9_]+", item)}
    return bool(words & set(expected))


def expected_file(trial: dict[str, Any]) -> str:
    return FIX_FILES.get(trial["fault"]) or trial["expected_objects"][0]


def touches_only(patch: str, model: str) -> bool:
    changed = re.findall(r"^\+\+\+ b/(.+)$", patch, re.MULTILINE)
    return bool(changed) and all(path.endswith(f"/{model}.sql") for path in changed)


def _explain(score: TrialScore, agent_used: bool) -> str:
    if not score.detected:
        return "not detected"
    if not agent_used:
        return ""
    if score.run_id is None:
        return "no agent run finished in time"
    if not score.diagnosis_correct:
        return f"diagnosed as {score.diagnosed_as}, run {score.run_status}"
    if score.fix_success is False:
        return f"right diagnosis, but no accepted fix (run {score.run_status})"
    return ""


def _names(incidents: list[dict[str, Any]]) -> list[str]:
    return sorted({i["check_name"] for i in incidents})


def _seconds(start: datetime, end: datetime) -> int:
    return round((end - start).total_seconds())


# ---------- database ----------


def load_trials(conn: psycopg.Connection, campaign_id: str) -> list[dict[str, Any]]:
    """Completed trials with their incidents and first agent run attached."""
    with conn.cursor(row_factory=dict_row) as cur:
        trials = cur.execute(
            "select * from chaos.injections where campaign_id = %s and status = 'reverted' "
            "order by seq",
            (campaign_id,),
        ).fetchall()
        for trial in trials:
            span = (trial["start_at"], trial["end_at"])
            trial["incidents"] = cur.execute(
                "select * from ops.incidents where opened_at between %s and %s order by id", span
            ).fetchall()
            trial["run"] = cur.execute(
                "select * from ops.agent_runs where started_at between %s and %s "
                "and finished_at is not null order by started_at limit 1",
                span,
            ).fetchone()
    conn.commit()
    return trials


def score_campaign(
    conn: psycopg.Connection, campaign: dict[str, Any], trials: list[dict[str, Any]]
) -> list[TrialScore]:
    scores = [
        score_trial(
            trial,
            trial["incidents"],
            trial["run"],
            campaign["detection_timeout_s"],
            campaign["use_agent"],
        )
        for trial in trials
    ]
    columns = [
        "trial_id", "run_id", "detected", "false_alarm", "diagnosis_correct", "diagnosis_precise",
        "action_correct", "fix_success", "ttd_s", "ttdx_s", "ttf_s", "cost_usd", "notes",
    ]  # fmt: skip
    names, values = ", ".join(columns), ", ".join(f"%({c})s" for c in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns[1:])
    with conn.transaction():
        for score in scores:
            conn.execute(
                f"insert into chaos.trial_scores ({names}) values ({values}) "
                f"on conflict (trial_id) do update set {updates}",
                score.model_dump(include=set(columns)),
            )
    return scores
