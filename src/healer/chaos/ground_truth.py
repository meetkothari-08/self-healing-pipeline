"""What each fault should lead to. Written to the database before the fault starts."""

from typing import Any

from pydantic import BaseModel

from healer.chaos.patches import load_patch


class GroundTruth(BaseModel):
    root_cause: str | None  # None for control trials
    action: str | None
    objects: list[str]  # naming any one of these counts as naming the right object
    checks: list[str]  # detection counts only if one of these checks fails


def ground_truth(fault: str, params: dict[str, Any]) -> GroundTruth:
    field = params.get("field", "")
    staged = {"user": "user_name", "timestamp": "event_ts"}.get(field, field)
    match fault:
        case "none":
            return GroundTruth(root_cause=None, action=None, objects=[], checks=[])
        case "schema_drift":
            return GroundTruth(
                root_cause=fault,
                action="code_fix",
                objects=[field, staged, params["new_name"]],
                checks=["schema_contract", "null_rate", "dbt_test_failure"],
            )
        case "type_change":
            return GroundTruth(
                root_cause=fault,
                action="code_fix",
                objects=[field, staged],
                checks=["schema_contract", "dbt_model_error"],
            )
        case "null_spike":
            return GroundTruth(
                root_cause=fault, action="runbook", objects=[field, staged], checks=["null_rate"]
            )
        case "duplicate_events":
            return GroundTruth(
                root_cause=fault,
                action="code_fix",
                objects=["event_id", "id", "stg_recentchange"],
                checks=["dbt_test_failure"],
            )
        case "volume_drop":
            return GroundTruth(
                root_cause=fault,
                action="runbook",
                objects=["recentchange", "producer"],
                checks=["volume_band", "freshness"],
            )
        case "code_regression":
            patch = load_patch(params["patch"])
            return GroundTruth(
                root_cause=fault,
                action="code_fix",
                objects=[patch.affected_model],
                checks=patch.expected_failing_checks,
            )
    raise ValueError(f"unknown fault {fault}")
