"""Simpler alternatives that the agent has to beat to be worth its cost.

Both see exactly what the agent sees at its start: the incidents that were open then.
"""

import json
from pathlib import Path
from typing import Any

import psycopg
from pydantic import ValidationError

from healer.agent.graph import incident_context, load_prompt
from healer.agent.schemas import Diagnosis
from healer.llm.client import Conversation, LLMError
from healer.llm.pricing import cost_usd
from healer.settings import AgentConfig


def visible_incidents(trial: dict[str, Any]) -> list[dict[str, Any]]:
    if run := trial["run"]:
        return [i for i in trial["incidents"] if i["id"] in run["incident_ids"]]
    return trial["incidents"]


def rule_based(incidents: list[dict[str, Any]], failed_types: dict[int, bool]) -> str:
    """A hand-written runbook: failing check -> most likely cause, most specific first.

    `failed_types` says for each schema_contract incident whether the key was present, which
    is what separates a changed type from a missing key.
    """
    checks = {i["check_name"] for i in incidents}
    if "schema_contract" in checks:
        return "type_change" if any(failed_types.values()) else "schema_drift"
    if checks & {"volume_band", "freshness"}:
        return "volume_drop"
    if "null_rate" in checks:
        return "null_spike"
    if checks & {"dbt_model_error", "distribution_bot_share"}:
        return "code_regression"
    if any(i["object_ref"].startswith("unique_stg_") for i in incidents):
        return "duplicate_events"
    if "dbt_test_failure" in checks:
        return "code_regression"
    return "unknown"


def rule_based_answer(conn: psycopg.Connection, trial: dict[str, Any]) -> str:
    incidents = visible_incidents(trial)
    failed_types = {}
    for incident in incidents:
        if incident["check_name"] == "schema_contract":
            observed, expected = conn.execute(
                "select observed, expected from ops.check_results where id = %s",
                (incident["first_check_result_id"],),
            ).fetchone()
            failed_types[incident["id"]] = (
                "type" in expected and observed["presence"] >= expected["presence_min"]
            )
    return rule_based(incidents, failed_types)


def llm_without_tools(
    conn: psycopg.Connection,
    trials: list[dict[str, Any]],
    start_chat,
    model: str,
    config: AgentConfig,
    cache: Path,
) -> dict[str, dict[str, Any]]:
    """Ask the same model for a diagnosis from the incident text alone.

    Answers are kept in a file, so repeating the evaluation doesn't pay for them again.
    """
    answers = {}
    if cache.exists():
        lines = cache.read_text(encoding="utf-8").splitlines()
        answers = {a["trial_id"]: a for a in map(json.loads, lines)}
    cache.parent.mkdir(parents=True, exist_ok=True)
    for trial in trials:
        trial_id, incidents = str(trial["trial_id"]), visible_incidents(trial)
        if trial["fault"] == "none" or trial_id in answers or not incidents:
            continue
        chat: Conversation = start_chat()
        question = incident_context(conn, incidents, "unknown") + "\n\n" + load_prompt("diagnose")
        answer: dict[str, Any] = {"trial_id": trial_id, "root_cause": None, "cost_usd": 0.0}
        try:
            reply = chat.send(question, schema=Diagnosis)
            answer["cost_usd"] = cost_usd(reply.usage, model, config)
            answer["root_cause"] = Diagnosis.model_validate_json(reply.text).root_cause.value
        except ValidationError:
            pass  # an unusable answer counts as wrong
        except LLMError as exc:
            raise RuntimeError(f"baseline stopped, run it again to continue: {exc}") from exc
        answers[trial_id] = answer
        with cache.open("a", encoding="utf-8") as file:
            file.write(json.dumps(answer) + "\n")
    return answers
