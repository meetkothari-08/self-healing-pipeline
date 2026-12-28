import base64
import json
from uuid import uuid4

import httpx
import pytest

from healer.agent.graph import decide_action
from healer.agent.patching import BadPatch, patched_worktree
from healer.agent.pr import _open_github_pr
from healer.agent.sandbox import compare_with_raw
from healer.agent.schemas import Diagnosis, PatchProposal
from healer.agent.sql_guard import UnsafeQuery, guard_query
from healer.agent.tools import ToolError, safe_path
from healer.agent.trace import Budget, BudgetExceeded
from healer.llm.client import Usage
from healer.llm.pricing import cost_usd
from healer.settings import Env, load_config
from healer.transform.workspace import deploy, git, init_workspace

CONFIG = load_config("eval")
STAGING = "dbt/models/staging/stg_recentchange.sql"


@pytest.mark.parametrize(
    "sql",
    [
        "select 1",
        "with a as (select wiki from raw.recentchange) select count(*) from a",
        "select payload->>'user' from raw.recentchange union all select 'x'",
        "select date_trunc('hour', ingested_at), count(*) from raw.recentchange group by 1",
    ],
)
def test_guard_allows_reading(sql):
    assert guard_query(sql).endswith("limit 200")


@pytest.mark.parametrize(
    "sql",
    [
        "delete from raw.recentchange",
        "select 1; drop table raw.recentchange",
        "with x as (delete from raw.recentchange returning *) select * from x",
        "select * into copy_table from raw.recentchange",
        "select * from raw.recentchange for update",
        "copy raw.recentchange to stdout",
        "set role pipeline_writer",
        "select pg_sleep(60)",
        "select pg_catalog.pg_read_file('/etc/passwd')",
        "select * from dblink('x', 'y') as t(a int)",
        "select set_config('statement_timeout', '0', false)",
        "select guard.hash_user('x')",
        "not sql at all (",
        "",
    ],
)
def test_guard_blocks_everything_else(sql):
    with pytest.raises(UnsafeQuery):
        guard_query(sql)


def make_diagnosis(cause="schema_drift", confidence=0.9):
    evidence = {"tool": "t", "args_summary": "a", "finding": "f"}
    return Diagnosis(
        root_cause=cause,
        affected_objects=["x"],
        summary="s",
        evidence=[evidence, evidence],
        blast_radius=[],
        started_at_estimate=None,
        confidence=confidence,
        recommended_action="escalate",
        runbook_steps=None,
    )


@pytest.mark.parametrize(
    ("cause", "confidence", "action"),
    [
        ("schema_drift", 0.9, "code_fix"),
        ("code_regression", 0.9, "code_fix"),
        ("volume_drop", 0.9, "runbook"),
        ("null_spike", 0.9, "runbook"),
        ("schema_drift", 0.4, "escalate"),
        ("unknown", 0.9, "escalate"),
    ],
)
def test_action_is_decided_by_rules(cause, confidence, action):
    assert decide_action(make_diagnosis(cause, confidence), 0.5) == action


def test_files_outside_dbt_and_config_cannot_be_read(tmp_path):
    (tmp_path / "dbt").mkdir()
    safe_path(tmp_path, "dbt/models")
    for path in ["../secret", "dbt/../../secret", ".env", "/etc/passwd", ".git/config"]:
        with pytest.raises(ToolError):
            safe_path(tmp_path, path)


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    path = tmp_path_factory.mktemp("ws")
    init_workspace(path)
    return path


def test_agent_cannot_see_the_benchmark_plan(workspace):
    assert (workspace / "config" / "settings.yaml").exists()
    assert not (workspace / "config" / "campaigns").exists()


def test_deploy_adds_changes_and_removes_deleted_files(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    for name in ["dbt/a.sql", "dbt/old.sql", "config/settings.yaml"]:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("select 1")
    assert init_workspace(target, source)
    assert not deploy(target, source)
    (source / "dbt/a.sql").write_text("select 2")
    (source / "dbt/old.sql").unlink()
    assert deploy(target, source)
    assert (target / "dbt/a.sql").read_text() == "select 2"
    assert not (target / "dbt/old.sql").exists()


def proposal(path, old, new):
    edit = {"path": path, "old_text": old, "new_text": new}
    return PatchProposal(edits=[edit], explanation="e", rollback="r")


def test_good_patch_becomes_a_diff_and_leaves_the_workspace_alone(workspace):
    fix = proposal(STAGING, "payload->>'user' as", "coalesce(payload->>'user', '') as")
    with patched_worktree(workspace, fix) as (tree, diff):
        assert "coalesce" in (tree / STAGING).read_text()
        assert "+    coalesce(payload->>'user', '') as user_name," in diff
    assert "coalesce(payload->>'user'" not in (workspace / STAGING).read_text()
    assert len(git(workspace, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [
        ("dbt/models/schema.yml", "unique", "not_null"),  # weakens a test
        ("dbt/tests/assert_no_join_fanout.sql", "mart", "x"),
        ("config/settings.yaml", "0.02", "0.9"),
        ("dbt/models/../tests/x.sql", "a", "b"),
        (STAGING, "text that is not there", "x"),
        (STAGING, "payload", "x"),  # not unique
        (STAGING, "where true", "where true"),  # changes nothing
        (STAGING, "where true", "where raw_id not in (1, 2)"),
        (STAGING, "where true", "where ingested_at > '2026-01-01'"),
        (STAGING, "-- One row per raw row", "{{ config(enabled=false) }}\n-- One row per raw row"),
    ],
)
def test_cheating_or_broken_patches_are_refused(workspace, path, old, new):
    with pytest.raises(BadPatch), patched_worktree(workspace, proposal(path, old, new)):
        pass


def test_sandbox_comparison_catches_fixes_that_only_look_right():
    raw = {"events": 1000, "bot_pct": 35.0}
    good = {
        "events": 1000, "mart_events": 1000, "bot_pct": 35.0, "null_rates": {"title": 0.0},
    }  # fmt: skip
    assert compare_with_raw(raw, good, CONFIG) == []
    for change in [
        {"events": 700, "mart_events": 700},  # bad rows were filtered out
        {"mart_events": 500},
        {"null_rates": {"title": 1.0}},  # the renamed field is still missing
        {"bot_pct": 65.0},  # the bot filter is still inverted
    ]:
        assert len(compare_with_raw(raw, good | change, CONFIG)) == 1


def test_cost_uses_cache_prices():
    usage = Usage(input=1_000_000, output=1_000_000, cache_read=1_000_000, cache_write=1_000_000)
    assert cost_usd(usage, "claude-opus-5-6", CONFIG.agent) == pytest.approx(4 + 20 + 0.4 + 5)
    with pytest.raises(KeyError):
        cost_usd(usage, "unpriced", CONFIG.agent)


def test_budget_stops_the_run():
    budget = Budget(CONFIG.agent)
    budget.check()
    budget.cost_usd = 0.25
    with pytest.raises(BudgetExceeded, match="cost"):
        budget.check()


def test_github_pr_is_opened_but_never_merged():
    calls = []

    def github(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/repos/me/repo")
        calls.append((request.method, path))
        body = json.loads(request.content) if request.content else {}
        if path == "":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "abc"}})
        if request.method == "GET":
            content = base64.b64encode(b"select old").decode()
            return httpx.Response(200, json={"content": content, "sha": "f1"})
        if request.method == "PUT":
            assert base64.b64decode(body["content"]) == b"select new"
            assert body["branch"].startswith("agent/")
        return httpx.Response(201, json={"number": 5, "html_url": "https://github.com/me/repo/5"})

    env = Env(_env_file=None, github_repo="me/repo")
    fix = proposal("dbt/models/a.sql", "old", "new")
    transport = httpx.MockTransport(github)
    url = _open_github_pr(env, f"agent/inc-{uuid4()}", "title", "body", fix, transport)
    assert url == "https://github.com/me/repo/5"
    assert calls[-2:] == [("POST", "/pulls"), ("POST", "/issues/5/labels")]
    assert not any("merge" in path for _, path in calls)
