from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from healer.evaluation.baselines import rule_based
from healer.evaluation.report import rate, write_report
from healer.evaluation.scoring import names_an_expected_object, score_trial

T0 = datetime(2026, 1, 1, tzinfo=UTC)
PATCH = "--- a/x\n+++ b/dbt/models/staging/stg_recentchange.sql\n+fix\n"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def trial(**changes):
    return {
        "trial_id": uuid4(), "seq": 0, "fault": "schema_drift", "params": {}, "start_at": T0,
        "expected_root_cause": "schema_drift", "expected_action": "code_fix",
        "expected_objects": ["user", "user_name"], "expected_checks": ["schema_contract"],
    } | changes  # fmt: skip


def incident(check="schema_contract", seconds=60, obj="x"):
    return {"id": 1, "check_name": check, "opened_at": at(seconds), "object_ref": obj}


def run(**changes):
    diagnosis = {
        "root_cause": "schema_drift",
        "affected_objects": ["raw.recentchange.payload.user"],
    }
    return {
        "run_id": uuid4(), "status": "done", "diagnosis": diagnosis, "action": "code_fix",
        "patch": PATCH, "sandbox_result": {"passed": True}, "pr_ref": "pr.md", "cost_usd": 0.01,
        "diagnosed_at": at(90), "fix_ready_at": at(120),
    } | changes  # fmt: skip


def score(t, incidents, r, agent=True):
    return score_trial(t, incidents, r, detection_timeout_s=600, agent_used=agent)


def test_perfect_trial():
    s = score(trial(), [incident()], run())
    assert s.detected and s.diagnosis_correct and s.diagnosis_precise and s.action_correct
    assert s.fix_success and s.notes == ""
    assert (s.ttd_s, s.ttdx_s, s.ttf_s) == (60, 30, 60)


def test_unrelated_or_late_incident_is_not_a_detection():
    assert score(trial(), [incident("type_mix")], None).detected is False
    assert score(trial(), [incident(seconds=601)], None).detected is False


def test_missing_agent_run_counts_as_wrong_not_as_missing():
    s = score(trial(), [incident()], None)
    assert s.diagnosis_correct is False and s.fix_success is False
    assert score(trial(), [incident()], None, agent=False).diagnosis_correct is None


@pytest.mark.parametrize(
    "change",
    [
        {"sandbox_result": {"passed": False}},
        {"pr_ref": None},
        {"patch": PATCH + "+++ b/dbt/models/schema.yml\n"},
        {"patch": None},
        {"diagnosis": {"root_cause": "null_spike", "affected_objects": []}},
    ],
)
def test_fix_is_not_accepted(change):
    assert score(trial(), [incident()], run(**change)).fix_success is False


def test_runbook_faults_have_no_fix_score():
    s = score(trial(expected_action="runbook"), [incident()], run(action="runbook"))
    assert s.action_correct and s.fix_success is None


def test_control_trial():
    control = trial(fault="none", expected_root_cause=None)
    assert score(control, [], None).false_alarm is False
    assert score(control, [incident()], None).false_alarm is True


def test_object_names_match_whole_words():
    assert names_an_expected_object(["raw.recentchange.payload.user"], ["user"])
    assert not names_an_expected_object(["users_table"], ["user"])


def test_rule_based_runbook():
    assert rule_based([incident()], {1: False}) == "schema_drift"
    assert rule_based([incident()], {1: True}) == "type_change"
    assert rule_based([incident("freshness")], {}) == "volume_drop"
    unique = incident("dbt_test_failure", obj="unique_stg_recentchange_event_id")
    assert rule_based([unique], {}) == "duplicate_events"
    assert rule_based([], {}) == "unknown"


def test_rate_shows_uncertainty_and_missing_data():
    assert rate([True] * 9 + [False]) == "9/10 (90%, 95% CI 60%-98%)"
    assert rate([None, None]) == "not measured"


def test_report_never_overwrites_the_owners_review(tmp_path):
    scores = [score(trial(), [incident()], run())]
    meta = {"planned": 1, "started_at": T0, "finished_at": None, "models": ["m"], "seed": 1}
    text = write_report("c", meta, scores, {"Rules": {}}, tmp_path).read_text()
    assert "| Root cause correct | 1/1 (100%" in text
    review = tmp_path / "c" / "fix_review.csv"
    review.write_text(review.read_text().replace("yes,,", "yes,no,wrong"))
    text = write_report("c", meta, scores, {}, tmp_path).read_text()
    assert "agrees with the automatic verdict on 0/1" in text
