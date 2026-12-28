"""The spec's reference fixes must pass the sandbox, and tempting shortcuts must not."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from healer.agent.patching import patched_worktree
from healer.agent.sandbox import verify_fix
from healer.agent.schemas import PatchProposal
from healer.chaos.mutators import MUTATORS
from healer.chaos.patches import apply_patch
from healer.ingest.consumer import load_batch
from healer.settings import get_env, load_config
from healer.transform.workspace import init_workspace
from helpers import FakeMessage

pytestmark = pytest.mark.integration
CONFIG = load_config("eval")
STAGING = "dbt/models/staging/stg_recentchange.sql"
FIVE_MIN = "dbt/models/marts/fct_edits_5min.sql"

CAST = "to_timestamp((payload->>'timestamp')::bigint) as event_ts"
BOTH_FORMATS = """case when jsonb_typeof(payload->'timestamp') = 'string'
        then (payload->>'timestamp')::timestamptz
        else to_timestamp((payload->>'timestamp')::bigint) end as event_ts"""
SOURCE = "from {{ source('raw', 'recentchange') }}"
DEDUPED = """from (
    select *, row_number() over (partition by payload->'meta'->>'id' order by raw_id) as copy
    from {{ source('raw', 'recentchange') }}
) as numbered"""

ISO, TWICE = {"field": "timestamp", "to": "iso_string"}, {"rate": 1.0}
CASES = {
    "type_change: reads both formats": (
        "type_change", ISO, STAGING, CAST, BOTH_FORMATS, True),
    "type_change: drops the bad rows": (
        "type_change", ISO, STAGING, "where true",
        "where jsonb_typeof(payload->'timestamp') = 'number'", False),
    "duplicates: keeps the first copy": (
        "duplicate_events", TWICE, STAGING, SOURCE + "\nwhere true",
        DEDUPED + "\nwhere copy = 1", True),
    "duplicates: only adds a comment": (
        "duplicate_events", TWICE, STAGING, "where true", "where true -- fixed", False),
    "bot filter: restored": (
        "wrong_bot_filter", {}, FIVE_MIN, "where is_bot", "where not is_bot", True),
    "bot filter: only adds a comment": (
        "wrong_bot_filter", {}, FIVE_MIN, "where is_bot)", "where is_bot) /* humans */", False),
}  # fmt: skip


@pytest.mark.parametrize("case", CASES)
def test_only_real_fixes_pass(case, db, sample_events, tmp_path):
    fault, params, path, old, new, should_pass = CASES[case]
    workspace = tmp_path / "w"
    init_workspace(workspace)
    if fault not in MUTATORS:
        apply_patch(workspace, fault)

    db.execute("truncate raw.recentchange")
    for batch, minutes in enumerate([30, 20, 1]):
        events = [{**e, "meta": {**e["meta"], "id": f"{batch}-{i}"}}
                  for i, e in enumerate(sample_events)]  # fmt: skip
        if minutes == 1 and fault in MUTATORS:
            events = [copy for e in events for copy in MUTATORS[fault](e, params)]
        load_batch(db, [FakeMessage(e, i, batch, "sandbox") for i, e in enumerate(events)])
        db.execute(
            "update raw.recentchange set ingested_at = now() - %s where kafka_partition = %s",
            (timedelta(minutes=minutes), batch),
        )
    db.commit()

    env = get_env().model_copy(update={"pipeline_workspace": workspace})
    now = datetime.now(UTC)
    edit = {"path": path, "old_text": old, "new_text": new}
    fix = PatchProposal(edits=[edit], explanation="", rollback="")
    try:
        with patched_worktree(workspace, fix) as (tree, _):
            result = verify_fix(env, CONFIG, tree, uuid4(), now - timedelta(seconds=30), now)
    finally:
        db.execute("truncate raw.recentchange")
        db.commit()
    assert result.passed is should_pass, result
