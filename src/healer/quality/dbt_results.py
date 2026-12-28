"""Turns dbt's run_results.json into check results."""

from typing import Any

from healer.quality.checks import CheckResult
from healer.transform.dbt_runner import DbtRun


def dbt_check_results(run: DbtRun) -> list[CheckResult]:
    if not run.ok and not run.results:  # dbt stopped before building anything
        return [
            CheckResult(
                check_name="dbt_model_error",
                object_ref="dbt_project",
                status="fail",
                details={"message": run.output[-1500:], "dbt_run_id": run.run_id},
            )
        ]
    results = []
    for node in run.results:
        kind, name = node_kind_and_name(node["unique_id"])
        status = node["status"]
        if status == "skipped":  # says nothing about this node, only that one before it failed
            continue
        if kind == "test":
            check, failed = "dbt_test_failure", status in ("fail", "error")
        else:
            check, failed = "dbt_model_error", status == "error"
        details: dict[str, Any] = {"dbt_run_id": run.run_id}
        if failed:
            details["message"] = (node.get("message") or "")[:1500]
        results.append(
            CheckResult(
                check_name=check,
                object_ref=name,
                status="fail" if failed else "pass",
                observed={"failures": node.get("failures")} if kind == "test" else {},
                expected={"failures": 0} if kind == "test" else {},
                details=details,
            )
        )
    return results


def node_kind_and_name(unique_id: str) -> tuple[str, str]:
    """'test.healer.unique_stg_recentchange_event_id.ab12' -> ('test', 'unique_stg_...')"""
    kind, _, name, *_ = unique_id.split(".")
    return kind, name
