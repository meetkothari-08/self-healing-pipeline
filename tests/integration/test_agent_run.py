"""A full agent run with a scripted LLM: real incidents, real tools, real sandbox, no API."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from healer.agent import runner as runner_module
from healer.agent.runner import AgentRunner
from healer.chaos.campaign import load_campaign
from healer.chaos.ground_truth import ground_truth
from healer.chaos.mutators import MUTATORS
from healer.evaluation.evaluate import evaluate
from healer.ingest.consumer import load_batch
from healer.llm.client import Reply, ScriptedConversation, ToolCall, Usage
from healer.quality.checks import run_checks
from healer.quality.contract import load_contract
from healer.quality.incidents import process_results
from healer.settings import get_env, load_config
from healer.transform.workspace import init_workspace
from helpers import FakeMessage

pytestmark = pytest.mark.integration
CONFIG = load_config("eval")
STAGING = "dbt/models/staging/stg_recentchange.sql"
USER_LINE = "payload->>'user' as user_name"
RENAME = {"field": "user", "new_name": "username"}


@pytest.fixture
def broken_pipeline(db, sample_events, tmp_path, monkeypatch):
    """45 minutes of good events, then two minutes in which `user` is called `username`."""
    monkeypatch.setattr(runner_module, "REPORTS", tmp_path / "reports")
    env = get_env().model_copy(update={"pipeline_workspace": tmp_path / "w"})
    init_workspace(env.pipeline_workspace)

    def reset():
        db.rollback()
        db.execute("truncate raw.recentchange, ops.incidents, ops.incident_events cascade")
        db.execute("truncate ops.agent_traces, ops.agent_runs")
        db.commit()

    reset()
    for batch, minutes in enumerate(range(45, 0, -2)):
        events = [{**e, "meta": {**e["meta"], "id": f"{batch}-{i}"}}
                  for i, e in enumerate(sample_events)]  # fmt: skip
        if minutes == 1:
            events = [MUTATORS["schema_drift"](e, RENAME)[0] for e in events]
        load_batch(db, [FakeMessage(e, i, batch, "agent-test") for i, e in enumerate(events)])
        db.execute(
            "update raw.recentchange set ingested_at = now() - %s where kafka_partition = %s",
            (timedelta(minutes=minutes), batch),
        )
    results = run_checks(db, CONFIG.checks, load_contract())
    process_results(db, results, CONFIG.checks, CONFIG.incidents)
    db.execute("update ops.incidents set opened_at = opened_at - interval '30 seconds'")
    db.commit()
    yield env
    reset()


def answer(value):
    return Reply(json.dumps(value), usage=Usage(input=1000, output=100))


def call(name, **args):
    return ToolCall(f"call-{name}", name, args)


INVESTIGATION = [
    Reply("", [call("query_db", sql="select count(*) as n from raw.recentchange"),
               call("query_db", sql="drop table raw.recentchange"),
               call("recent_changes")]),
    Reply("", [call("finish_investigation", notes="user was renamed")]),
]  # fmt: skip
EVIDENCE = {"tool": "get_schema_diff", "args_summary": "", "finding": "user is gone"}
DIAGNOSIS = answer(
    {
        "root_cause": "schema_drift",
        "affected_objects": ["raw.recentchange.payload.user"],
        "summary": "The source renamed user to username.",
        "evidence": [EVIDENCE, EVIDENCE],
        "blast_radius": ["int_edits_enriched"],
        "started_at_estimate": None,
        "confidence": 0.95,
        "recommended_action": "code_fix",
        "runbook_steps": None,
    }
)


def patch(new_line):
    edit = {"path": STAGING, "old_text": USER_LINE, "new_text": new_line}
    return answer({"edits": [edit], "explanation": "Read both names.", "rollback": "Revert."})


USELESS = patch(USER_LINE + " -- renamed upstream")
GOOD = patch("coalesce(payload->>'user', payload->>'username') as user_name")


def run_agent(env, replies):
    chat = ScriptedConversation(replies)
    runner = AgentRunner(env, CONFIG, start_chat=lambda tools: chat)
    runner.handle(runner.next_group())
    return chat


def fetch(db, query):
    row = db.execute(query).fetchone()
    db.commit()
    return row


def assert_scored_as_success(db, tmp_path, monkeypatch):
    """Pretend the fault came from a campaign, and evaluate that campaign."""
    root = Path.cwd()
    campaign = load_campaign(root / "config/campaigns/demo_pr.yaml")
    db.execute("truncate chaos.campaigns cascade")
    db.execute(
        "insert into chaos.campaigns (campaign_id, config, started_at, status) "
        "values ('demo_pr', %s, now(), 'finished')",
        (Jsonb(campaign.model_dump()),),
    )
    truth = ground_truth("schema_drift", RENAME)
    db.execute(
        """
        insert into chaos.injections (trial_id, campaign_id, seq, fault, params,
            expected_root_cause, expected_action, expected_objects, expected_checks,
            status, start_at, end_at)
        values (gen_random_uuid(), 'demo_pr', 0, 'schema_drift', %s, %s, %s, %s, %s, 'reverted',
                now() - interval '10 minutes', now())
        """,
        (Jsonb(RENAME), truth.root_cause, truth.action, truth.objects, truth.checks),
    )
    db.commit()
    monkeypatch.chdir(tmp_path)
    summary = evaluate(get_env(), CONFIG, "demo_pr", with_llm_baseline=False)
    text = summary.read_text(encoding="utf-8")
    monkeypatch.chdir(root)
    assert "| Fix accepted (code-fix faults) | 1/1" in text
    assert "| Rule-based runbook | 1/1" in text


def test_useless_fix_is_rejected_and_the_second_one_becomes_a_pr(
    broken_pipeline, db, tmp_path, monkeypatch
):
    chat = run_agent(broken_pipeline, [*INVESTIGATION, DIAGNOSIS, USELESS, GOOD])

    status, action, pr_ref, sandbox, cost = fetch(
        db, "select status, action, pr_ref, sandbox_result, cost_usd from ops.agent_runs"
    )
    assert (status, action) == ("done", "code_fix"), sandbox
    assert sandbox["passed"] and cost > 0
    pr = Path(pr_ref).read_text(encoding="utf-8")
    assert "Fix schema_drift in raw.recentchange.payload.user" in pr
    assert "+    coalesce(" in (Path(pr_ref).parent / "patch.diff").read_text()

    # The model was told that its own DROP was refused and why the first fix failed.
    tool_results = chat.received[1][1]
    assert [r.is_error for r in tool_results] == [False, True, False]
    assert "The fix failed" in chat.received[4][0]

    # Nothing is left behind, and every step is on record.
    assert fetch(db, "select count(*) from pg_namespace where nspname like 'sandbox_inc%'") == (0,)
    assert fetch(db, "select count(*) from ops.agent_traces") == (10,)
    assert_scored_as_success(db, tmp_path, monkeypatch)
    waiting = fetch(db, "select count(*) from ops.incidents where agent_status <> 'done'")
    assert waiting == (0,)


def test_budget_ends_the_run_with_a_partial_report(broken_pipeline, db):
    expensive = Reply(DIAGNOSIS.text, usage=Usage(input=60_000))
    run_agent(broken_pipeline, [*INVESTIGATION, expensive])
    status, diagnosis, pr_ref, report = fetch(
        db, "select status, diagnosis, pr_ref, report_path from ops.agent_runs"
    )
    assert status == "budget_exceeded" and pr_ref is None
    assert diagnosis["root_cause"] == "schema_drift"  # what was known is kept
    assert "budget_exceeded" in Path(report).read_text(encoding="utf-8")
